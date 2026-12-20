import datetime as dt
import hashlib
import hmac
import logging
import time
from contextlib import asynccontextmanager, nullcontext
from functools import lru_cache
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from starlette.exceptions import HTTPException as StarletteHTTPException

from meetintel import schemas
from meetintel.agent import QueryAgent, VerificationError
from meetintel.config import Settings
from meetintel.db import Database, uid
from meetintel.knowledge import split_transcript, visible_documents
from meetintel.logging import configure_logging
from meetintel.models import (
    ActionHistory,
    ActionItem,
    AuditEvent,
    Conversation,
    Decision,
    DecisionRevision,
    IndexEvent,
    Job,
    Meeting,
    Membership,
    Message,
    Segment,
    TranscriptVersion,
    User,
    Workspace,
)
from meetintel.retrieval import CachedSearch, ChromaIndex, Encoder, Search
from meetintel.review import suggestions
from meetintel.security import RateLimiter, issue_token, membership, passwords, token_user
from meetintel.telemetry import configure as configure_telemetry
from meetintel.worker import notify

log = logging.getLogger(__name__)
bearer = HTTPBearer(auto_error=False)
EDIT = ("editor", "admin")
ADMIN = ("admin",)
EXTENSIONS = {".txt", ".wav", ".mp3", ".m4a", ".mp4", ".mov", ".webm", ".ogg", ".flac"}


class BodyLimit:
    def __init__(self, app, limit):
        self.app, self.limit = app, limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = dict(scope["headers"])
        try:
            length = int(headers.get(b"content-length", b"0"))
        except ValueError:
            return await JSONResponse({"detail": "Invalid content length"}, 400)(scope, receive, send)
        if length > self.limit:
            return await JSONResponse({"detail": "Request too large"}, 413)(scope, receive, send)
        total = 0

        async def limited():
            nonlocal total
            message = await receive()
            total += len(message.get("body", b""))
            if total > self.limit:
                raise StarletteHTTPException(413, "Request too large")
            return message

        return await self.app(scope, limited, send)


def valid_header(ext, header):
    if ext == ".txt":
        return b"\x00" not in header
    if ext == ".wav":
        return header[:4] == b"RIFF" and header[8:12] == b"WAVE"
    if ext in {".mp4", ".m4a", ".mov"}:
        return header[4:8] == b"ftyp" or (ext == ".mov" and header[4:8] in {b"moov", b"mdat"})
    if ext == ".webm":
        return header.startswith(b"\x1a\x45\xdf\xa3")
    if ext == ".ogg":
        return header.startswith(b"OggS")
    if ext == ".flac":
        return header.startswith(b"fLaC")
    return header.startswith(b"ID3") or (len(header) > 1 and header[0] == 255 and header[1] & 0xE0 == 0xE0)


def audit(s, workspace, actor, event, object_id=""):
    s.add(AuditEvent(workspace_id=workspace, actor_id=actor, event=event, object_id=object_id))


def meeting_view(m):
    return {
        "id": m.id,
        "title": m.title,
        "date": m.meeting_date,
        "status": m.status,
        "version_id": m.current_version,
        "revision": m.revision,
    }


def scoped_meeting(s, workspace, meeting_id):
    meeting = s.scalar(select(Meeting).where(Meeting.id == meeting_id, Meeting.workspace_id == workspace))
    if not meeting:
        raise HTTPException(404, "Meeting not found")
    return meeting


def create_app(settings=None, db=None, encoder=None):
    settings = settings or Settings()
    db = db or Database(settings.database_url)
    encoder = encoder or Encoder(settings.embedding_model)
    limiter = RateLimiter(settings.redis_url)
    registry = CollectorRegistry()
    requests_total = Counter(
        "meetintel_requests_total", "HTTP requests", ["method", "status"], registry=registry
    )
    latency = Histogram("meetintel_request_seconds", "HTTP request latency", ["method"], registry=registry)
    auth_failures = Counter("meetintel_auth_failures_total", "Rejected authentication", registry=registry)
    query_latency = Histogram("meetintel_query_seconds", "Query execution latency", registry=registry)
    retrieval_latency = Histogram("meetintel_retrieval_seconds", "Retrieval latency", registry=registry)
    rerank_latency = Histogram("meetintel_rerank_seconds", "Reranking latency", registry=registry)
    provider_latency = Histogram(
        "meetintel_provider_seconds", "Generation provider latency", registry=registry
    )
    query_failures = Counter("meetintel_query_failures_total", "Failed queries", registry=registry)
    verification_failures = Counter(
        "meetintel_verification_failures_total", "Rejected claims", registry=registry
    )
    corrections = Counter("meetintel_corrections_total", "Corrective searches", registry=registry)
    cache_hits = Counter("meetintel_cache_requests_total", "Cache requests", ["result"], registry=registry)
    tool_calls = Counter("meetintel_tool_calls_total", "Retrieval tool calls", registry=registry)
    model_tokens = Counter(
        "meetintel_model_tokens_total", "Provider token usage", ["direction"], registry=registry
    )
    model_cost = Counter(
        "meetintel_estimated_model_usd_total", "Configured estimated model cost", registry=registry
    )
    job_states = Gauge("meetintel_jobs", "Current SQL job count", ["state"], registry=registry)
    tracer = None

    @lru_cache(maxsize=1)
    def vector_index():
        return (
            ChromaIndex(settings.chroma_host, settings.chroma_port, settings.embedding_model)
            if settings.chroma_host
            else None
        )

    @asynccontextmanager
    async def lifespan(_):
        nonlocal tracer
        settings.validate_api()
        configure_logging()
        provider, tracer = configure_telemetry(settings.otel_endpoint)
        try:
            yield
        finally:
            if provider is not None:
                provider.shutdown()
            if vector_index.cache_info().currsize:
                index = vector_index()
                if index is not None:
                    index.close()
                vector_index.cache_clear()

    app = FastAPI(title="MeetIntel", version="1.0", lifespan=lifespan)
    app.state.db, app.state.settings = db, settings
    app.add_middleware(BodyLimit, limit=settings.max_upload + 1024 * 1024)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @app.middleware("http")
    async def observe(request, call_next):
        request_id, start = uid(), time.perf_counter()
        span = (
            tracer.start_as_current_span(
                "http.request",
                attributes={"http.request.method": request.method},
                record_exception=False,
                set_status_on_exception=False,
            )
            if tracer
            else nullcontext(None)
        )
        with span as current:
            response = await call_next(request)
            if current:
                current.set_attribute("http.response.status_code", response.status_code)
        response.headers["X-Request-ID"] = request_id
        elapsed = time.perf_counter() - start
        requests_total.labels(request.method, str(response.status_code)).inc()
        latency.labels(request.method).observe(elapsed)
        log.info(
            "http.request",
            extra={
                "request_id": request_id,
                "method": request.method,
                "status": response.status_code,
                "duration_ms": round(elapsed * 1000, 1),
            },
        )
        return response

    def user(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
        if not credentials or credentials.scheme.lower() != "bearer":
            auth_failures.inc()
            raise HTTPException(401, "Authentication required")
        try:
            user_id = token_user(credentials.credentials, settings)
            with db.session() as s:
                account = s.get(User, user_id)
                if not account or not account.active:
                    raise HTTPException(401, "Account unavailable")
            return user_id
        except HTTPException:
            auth_failures.inc()
            raise

    def check_ip(request, action, limit=20):
        limiter.check(f"{action}:{request.client.host if request.client else 'unknown'}", limit, 60)

    @app.get("/health/live")
    def live():
        return {"status": "live"}

    @app.get("/health/ready")
    def ready():
        try:
            with db.session() as s:
                s.execute(select(1))
                s.execute(select(Workspace.id).limit(1))
            if settings.redis_url:
                from redis import Redis

                with Redis.from_url(settings.redis_url, socket_timeout=2, socket_connect_timeout=2) as redis:
                    redis.ping()
            if settings.chroma_host:
                vector_index().heartbeat()
        except Exception as error:
            raise HTTPException(503, "A configured dependency is unavailable") from error
        return {"status": "ready"}

    @app.post("/auth/register", status_code=201)
    def register(data: schemas.Register, request: Request):
        check_ip(request, "register", 10)
        email = data.email.lower()
        password_hash = passwords.hash(data.password)
        try:
            with db.session() as s:
                account = User(email=email, password_hash=password_hash)
                workspace = Workspace(name=data.workspace)
                s.add_all([account, workspace])
                s.flush()
                s.add(Membership(user_id=account.id, workspace_id=workspace.id, role="admin"))
                audit(s, workspace.id, account.id, "workspace.created", workspace.id)
                result = {"user_id": account.id, "workspace_id": workspace.id}
        except IntegrityError as error:
            raise HTTPException(409, "Registration could not be completed") from error
        return {**result, "access_token": issue_token(result["user_id"], settings), "token_type": "bearer"}

    @app.post("/auth/token")
    def login(data: schemas.Login, request: Request):
        check_ip(request, "login", 15)
        limiter.check("login-email:" + data.email.lower(), 10, 60)
        with db.session() as s:
            account = s.scalar(select(User).where(User.email == data.email.lower()))
            if (
                not account
                or not account.active
                or not passwords.verify(data.password, account.password_hash)
            ):
                auth_failures.inc()
                raise HTTPException(401, "Invalid credentials")
            user_id = account.id
        return {"access_token": issue_token(user_id, settings), "token_type": "bearer"}

    @app.get("/workspaces")
    def workspaces(user_id=Depends(user)):
        with db.session() as s:
            rows = s.execute(
                select(Workspace, Membership.role)
                .join(Membership)
                .where(Membership.user_id == user_id)
                .order_by(Workspace.created_at)
            )
            return [{"id": w.id, "name": w.name, "role": role} for w, role in rows]

    @app.post("/workspaces", status_code=201)
    def new_workspace(data: schemas.WorkspaceInput, user_id=Depends(user)):
        with db.session() as s:
            w = Workspace(name=data.name)
            s.add(w)
            s.flush()
            s.add(Membership(user_id=user_id, workspace_id=w.id, role="admin"))
            audit(s, w.id, user_id, "workspace.created", w.id)
            return {"id": w.id, "name": w.name}

    @app.get("/workspaces/{workspace}/members")
    def members(workspace: str, user_id=Depends(user)):
        with db.session() as s:
            membership(s, user_id, workspace)
            return [
                {"user_id": u.id, "email": u.email, "role": role}
                for u, role in s.execute(
                    select(User, Membership.role).join(Membership).where(Membership.workspace_id == workspace)
                )
            ]

    @app.put("/workspaces/{workspace}/members")
    def add_member(workspace: str, data: schemas.MemberInput, user_id=Depends(user)):
        with db.session() as s:
            membership(s, user_id, workspace, ADMIN)
            s.execute(select(Workspace).where(Workspace.id == workspace).with_for_update())
            account = s.scalar(select(User).where(User.email == data.email.lower(), User.active.is_(True)))
            if not account:
                raise HTTPException(404, "Registered user not found")
            member = s.get(Membership, (workspace, account.id))
            if member and member.role == "admin" and data.role != "admin":
                admins = s.scalar(
                    select(func.count())
                    .select_from(Membership)
                    .where(Membership.workspace_id == workspace, Membership.role == "admin")
                )
                if admins <= 1:
                    raise HTTPException(409, "Workspace needs an administrator")
            if member:
                member.role = data.role
            else:
                s.add(Membership(workspace_id=workspace, user_id=account.id, role=data.role))
            audit(s, workspace, user_id, "membership.updated", account.id)
            return {"user_id": account.id, "role": data.role}

    @app.delete("/workspaces/{workspace}/members/{member_id}")
    def remove_member(workspace: str, member_id: str, user_id=Depends(user)):
        with db.session() as s:
            membership(s, user_id, workspace, ADMIN)
            s.execute(select(Workspace).where(Workspace.id == workspace).with_for_update())
            member = s.get(Membership, (workspace, member_id))
            if not member:
                raise HTTPException(404, "Member not found")
            if (
                member.role == "admin"
                and s.scalar(
                    select(func.count())
                    .select_from(Membership)
                    .where(Membership.workspace_id == workspace, Membership.role == "admin")
                )
                <= 1
            ):
                raise HTTPException(409, "Workspace needs an administrator")
            s.delete(member)
            audit(s, workspace, user_id, "membership.removed", member_id)
        return {"removed": True}

    @app.post("/workspaces/{workspace}/meetings", status_code=201)
    def upload(
        workspace: str,
        file: UploadFile = File(...),
        title: str = Form(..., min_length=1, max_length=200),
        meeting_date: dt.date = Form(...),
        language: str = Form("english"),
        user_id=Depends(user),
    ):
        limiter.check(f"upload:{user_id}", 10, 60)
        ext = Path(file.filename or "").suffix.lower()
        if ext not in EXTENSIONS or language not in {"english", "hinglish"}:
            raise HTTPException(400, "Unsupported format or language")
        with db.session() as s:
            membership(s, user_id, workspace, EDIT)
        folder = settings.data_dir.resolve() / "uploads" / workspace
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / (uid() + ext)
        digest, size, header = hashlib.sha256(), 0, b""
        try:
            with path.open("xb") as out:
                while block := file.file.read(1024 * 1024):
                    if not header:
                        header = block[:32]
                    size += len(block)
                    if size > settings.max_upload:
                        raise HTTPException(413, "File too large")
                    digest.update(block)
                    out.write(block)
            if not size or not valid_header(ext, header):
                raise HTTPException(400, "File content does not match its format")
            if ext == ".txt":
                try:
                    path.read_text(encoding="utf-8")
                except UnicodeError as error:
                    raise HTTPException(400, "Text must be UTF-8") from error
            content_hash = digest.hexdigest()
            with db.session() as s:
                membership(s, user_id, workspace, EDIT)
                s.execute(select(Workspace).where(Workspace.id == workspace).with_for_update())
                existing = s.scalar(
                    select(Meeting).where(
                        Meeting.workspace_id == workspace, Meeting.content_hash == content_hash
                    )
                )
                if existing:
                    path.unlink(missing_ok=True)
                    job_id = s.scalar(
                        select(Job.id)
                        .where(Job.meeting_id == existing.id)
                        .order_by(Job.available_at.desc())
                        .limit(1)
                    )
                    return {"meeting": meeting_view(existing), "job_id": job_id, "duplicate": True}
                pending = s.scalar(
                    select(func.count())
                    .select_from(Meeting)
                    .where(
                        Meeting.workspace_id == workspace,
                        Meeting.status.in_(["QUEUED", "PROCESSING", "INDEXING"]),
                    )
                )
                if pending >= settings.max_pending:
                    raise HTTPException(429, "Workspace ingestion queue is full")
                meeting = Meeting(
                    workspace_id=workspace,
                    title=title.strip(),
                    meeting_date=meeting_date.isoformat(),
                    content_hash=content_hash,
                    source_path=str(path),
                    language=language,
                    status="QUEUED",
                )
                s.add(meeting)
                s.flush()
                job = Job(workspace_id=workspace, meeting_id=meeting.id)
                s.add(job)
                s.flush()
                audit(s, workspace, user_id, "meeting.queued", meeting.id)
                result = {"meeting": meeting_view(meeting), "job_id": job.id, "duplicate": False}
            notify(settings, result["job_id"])
            return result
        except IntegrityError as error:
            path.unlink(missing_ok=True)
            raise HTTPException(409, "Concurrent duplicate upload; retry") from error
        except Exception:
            path.unlink(missing_ok=True)
            raise
        finally:
            file.file.close()

    @app.get("/workspaces/{workspace}/meetings")
    def list_meetings(workspace: str, offset: int = 0, limit: int = 30, user_id=Depends(user)):
        if offset < 0 or not 1 <= limit <= 100:
            raise HTTPException(400, "Invalid pagination")
        with db.session() as s:
            membership(s, user_id, workspace)
            rows = s.scalars(
                select(Meeting)
                .where(Meeting.workspace_id == workspace, Meeting.status != "DELETING")
                .order_by(Meeting.meeting_date.desc(), Meeting.id)
                .offset(offset)
                .limit(limit)
            )
            return [meeting_view(m) for m in rows]

    @app.get("/workspaces/{workspace}/meetings/{meeting_id}")
    def get_meeting(workspace: str, meeting_id: str, user_id=Depends(user)):
        with db.session() as s:
            membership(s, user_id, workspace)
            m = scoped_meeting(s, workspace, meeting_id)
            docs = visible_documents(s, workspace, [m.id]) if m.status == "READY" else []
            return {
                **meeting_view(m),
                "segments": [{"id": d.id, "text": d.text, "position": d.position} for d in docs],
            }

    def prepare_version(s, workspace, meeting_id, revision, user_id):
        membership(s, user_id, workspace, EDIT)
        m = scoped_meeting(s, workspace, meeting_id)
        if m.status != "READY" or not m.current_version:
            raise HTTPException(409, "Meeting is not ready")
        changed = s.execute(
            update(Meeting)
            .where(Meeting.id == m.id, Meeting.revision == revision, Meeting.status == "READY")
            .values(revision=Meeting.revision + 1)
        )
        if not changed.rowcount:
            raise HTTPException(409, "Meeting changed; refresh and retry")
        if s.scalar(
            select(Job.id)
            .where(Job.meeting_id == m.id, Job.kind == "index", Job.state.in_(["queued", "running"]))
            .limit(1)
        ):
            raise HTTPException(409, "An index job is already pending")
        return m

    @app.get("/workspaces/{workspace}/meetings/{meeting_id}/versions")
    def meeting_versions(workspace: str, meeting_id: str, user_id=Depends(user)):
        with db.session() as s:
            membership(s, user_id, workspace)
            m = scoped_meeting(s, workspace, meeting_id)
            if m.status == "DELETING":
                raise HTTPException(404, "Meeting not found")
            versions = s.scalars(
                select(TranscriptVersion)
                .where(TranscriptVersion.meeting_id == m.id, TranscriptVersion.indexed.is_(True))
                .order_by(TranscriptVersion.number)
            )
            return [
                {
                    "id": v.id,
                    "number": v.number,
                    "embedding_model": v.embedding_model,
                    "current": v.id == m.current_version,
                    "segments": [
                        {"id": seg.id, "text": seg.text}
                        for seg in s.scalars(
                            select(Segment).where(Segment.version_id == v.id).order_by(Segment.position)
                        )
                    ],
                }
                for v in versions
            ]

    @app.post("/workspaces/{workspace}/meetings/{meeting_id}/versions", status_code=202)
    def revise_transcript(
        workspace: str, meeting_id: str, data: schemas.TranscriptUpdate, user_id=Depends(user)
    ):
        try:
            parts = split_transcript(data.text)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        if not parts:
            raise HTTPException(400, "Transcript is empty")
        with db.session() as s:
            m = prepare_version(s, workspace, meeting_id, data.revision, user_id)
            number = (
                s.scalar(
                    select(func.max(TranscriptVersion.number)).where(TranscriptVersion.meeting_id == m.id)
                )
                or 0
            )
            v = TranscriptVersion(
                meeting_id=m.id, number=number + 1, embedding_model=settings.embedding_model
            )
            s.add(v)
            s.flush()
            s.add_all([Segment(version_id=v.id, position=i, text=text) for i, text in enumerate(parts)])
            job = Job(workspace_id=workspace, meeting_id=m.id, kind="index")
            s.add(job)
            s.flush()
            s.add(IndexEvent(version_id=v.id, job_id=job.id))
            audit(s, workspace, user_id, "transcript.revised", v.id)
            result = {"version_id": v.id, "job_id": job.id}
        notify(settings, result["job_id"])
        return result

    @app.post("/workspaces/{workspace}/meetings/{meeting_id}/reindex", status_code=202)
    def reindex(workspace: str, meeting_id: str, data: schemas.Reindex, user_id=Depends(user)):
        with db.session() as s:
            m = prepare_version(s, workspace, meeting_id, data.revision, user_id)
            v = s.get(TranscriptVersion, m.current_version)
            if v.embedding_model != settings.embedding_model:
                raise HTTPException(409, "Create a new transcript version to change embedding models")
            job = Job(workspace_id=workspace, meeting_id=m.id, kind="index")
            s.add(job)
            s.flush()
            event = s.scalar(select(IndexEvent).where(IndexEvent.version_id == v.id))
            if not event:
                raise HTTPException(409, "Index event is missing")
            event.job_id, event.delivered = job.id, False
            audit(s, workspace, user_id, "index.queued", v.id)
            job_id = job.id
        notify(settings, job_id)
        return {"job_id": job_id}

    @app.get("/workspaces/{workspace}/jobs/{job_id}")
    def job_status(workspace: str, job_id: str, user_id=Depends(user)):
        with db.session() as s:
            membership(s, user_id, workspace)
            job = s.scalar(select(Job).where(Job.id == job_id, Job.workspace_id == workspace))
            if not job:
                raise HTTPException(404, "Job not found")
            latest = s.scalar(
                select(Job).where(Job.meeting_id == job.meeting_id).order_by(Job.available_at.desc()).limit(1)
            )
            return {
                "id": job.id,
                "meeting_id": job.meeting_id,
                "state": job.state,
                "progress": job.progress,
                "attempts": job.attempts,
                "error": job.error_code,
                "next_job_id": latest.id if latest and latest.id != job.id else None,
                "meeting_status": s.get(Meeting, job.meeting_id).status,
            }

    @app.post("/workspaces/{workspace}/jobs/{job_id}/cancel")
    def cancel_job(workspace: str, job_id: str, user_id=Depends(user)):
        with db.session() as s:
            membership(s, user_id, workspace, EDIT)
            job = s.scalar(
                select(Job).where(Job.id == job_id, Job.workspace_id == workspace).with_for_update()
            )
            if not job:
                raise HTTPException(404, "Job not found")
            if job.kind == "delete" or job.state not in {"queued", "running"}:
                raise HTTPException(409, "Job cannot be cancelled")
            job.state, job.lease_token, job.lease_until = "cancelled", None, None
            meeting = s.get(Meeting, job.meeting_id)
            meeting.status = "READY" if meeting.current_version else "CANCELLED"
            audit(s, workspace, user_id, "job.cancelled", job.id)
        return {"cancelled": True}

    @app.post("/workspaces/{workspace}/jobs/{job_id}/retry")
    def retry_job(workspace: str, job_id: str, user_id=Depends(user)):
        with db.session() as s:
            membership(s, user_id, workspace, EDIT)
            job = s.scalar(
                select(Job).where(Job.id == job_id, Job.workspace_id == workspace).with_for_update()
            )
            if not job:
                raise HTTPException(404, "Job not found")
            m = scoped_meeting(s, workspace, job.meeting_id)
            if job.state not in {"failed", "cancelled"} or m.status == "DELETING":
                raise HTTPException(409, "Job cannot be retried")
            job.state, job.attempts, job.error_code = "queued", 0, None
            job.available_at, job.lease_token, job.lease_until = time.time(), None, None
            m.status = "READY" if m.current_version else ("INDEXING" if job.kind == "index" else "QUEUED")
            audit(s, workspace, user_id, "job.retried", job.id)
        notify(settings, job_id)
        return {"queued": True}

    @app.delete("/workspaces/{workspace}/meetings/{meeting_id}", status_code=202)
    def delete_meeting(workspace: str, meeting_id: str, user_id=Depends(user)):
        with db.session() as s:
            membership(s, user_id, workspace, EDIT)
            m = scoped_meeting(s, workspace, meeting_id)
            if m.status == "DELETING":
                raise HTTPException(409, "Deletion already queued")
            m.status, m.current_version = "DELETING", None
            m.revision += 1
            s.execute(
                update(Job)
                .where(Job.meeting_id == m.id, Job.state.in_(["queued", "running"]))
                .values(state="cancelled", lease_token=None, lease_until=None)
            )
            # Stored answers can contain quotes from this meeting. Invalidate workspace chat history.
            s.execute(delete(Conversation).where(Conversation.workspace_id == workspace))
            job = Job(workspace_id=workspace, meeting_id=m.id, kind="delete")
            s.add(job)
            s.flush()
            audit(s, workspace, user_id, "meeting.deleting", m.id)
            job_id = job.id
        notify(settings, job_id)
        Search.clear_indexes()
        return {"job_id": job_id}

    @app.get("/workspaces/{workspace}/segments/{segment_id}")
    def source_segment(workspace: str, segment_id: str, user_id=Depends(user)):
        with db.session() as s:
            membership(s, user_id, workspace)
            row = s.execute(
                select(Segment, TranscriptVersion, Meeting)
                .join(TranscriptVersion, Segment.version_id == TranscriptVersion.id)
                .join(Meeting, TranscriptVersion.meeting_id == Meeting.id)
                .where(
                    Segment.id == segment_id,
                    Meeting.workspace_id == workspace,
                    Meeting.status == "READY",
                    TranscriptVersion.indexed.is_(True),
                )
            ).first()
            if not row:
                raise HTTPException(404, "Source not found")
            segment, version, meeting = row
            return {
                "id": segment.id,
                "text": segment.text,
                "position": segment.position,
                "meeting_id": meeting.id,
                "meeting_title": meeting.title,
                "date": meeting.meeting_date,
                "version": version.number,
            }

    @app.get("/workspaces/{workspace}/intelligence")
    def intelligence(workspace: str, user_id=Depends(user)):
        with db.session() as s:
            membership(s, user_id, workspace)
            docs = {d.id: d for d in visible_documents(s, workspace, history=True)}
            decisions = []
            for rev, decision in s.execute(
                select(DecisionRevision, Decision)
                .join(Decision)
                .where(Decision.workspace_id == workspace)
                .order_by(DecisionRevision.occurred_on)
            ):
                if rev.segment_id in docs:
                    decisions.append(
                        {
                            "id": rev.id,
                            "decision_id": decision.id,
                            "topic": decision.topic,
                            "statement": rev.statement,
                            "date": rev.occurred_on,
                            "segment_id": rev.segment_id,
                            "meeting_id": docs[rev.segment_id].meeting,
                            "supersedes_id": rev.supersedes_id,
                        }
                    )
            actions = [
                {
                    "id": a.id,
                    "description": a.description,
                    "owner": a.owner,
                    "due_date": a.due_date,
                    "status": a.status,
                    "revision": a.revision,
                    "segment_id": a.segment_id,
                    "meeting_id": docs[a.segment_id].meeting,
                }
                for a in s.scalars(select(ActionItem).where(ActionItem.workspace_id == workspace))
                if a.segment_id in docs
            ]
            review = suggestions(decisions, actions, docs)
            blockers = [
                {"segment_id": d.id, "meeting_id": d.meeting, "text": d.text, "date": d.date}
                for d in docs.values()
                if "block" in d.text.casefold()
            ]
            return {
                "decisions": decisions,
                "actions": actions,
                "review_candidates": review["decision_pairs"][:100],
                "contradiction_candidates": review["contradiction_candidates"][:100],
                "deadline_candidates": review["deadline_pairs"][:100],
                "recurring_blockers": review["recurring_blockers"][:100],
                "blockers": blockers,
            }

    @app.post("/workspaces/{workspace}/decisions", status_code=201)
    def add_decision(workspace: str, data: schemas.Revision, user_id=Depends(user)):
        with db.session() as s:
            membership(s, user_id, workspace, EDIT)
            docs = {d.id: d for d in visible_documents(s, workspace, history=True)}
            if data.segment_id not in docs:
                raise HTTPException(404, "Evidence not found")
            doc = docs[data.segment_id]
            previous = s.get(DecisionRevision, data.supersedes_id) if data.supersedes_id else None
            if data.supersedes_id:
                parent = s.get(Decision, previous.decision_id) if previous else None
                if not parent or parent.workspace_id != workspace or previous.segment_id not in docs:
                    raise HTTPException(404, "Decision not found")
                if previous.occurred_on > doc.date or s.scalar(
                    select(DecisionRevision.id).where(DecisionRevision.supersedes_id == previous.id)
                ):
                    raise HTTPException(409, "Revision must follow the latest decision")
                decision = parent
            else:
                existing = s.scalar(
                    select(DecisionRevision)
                    .join(Decision)
                    .where(Decision.workspace_id == workspace, DecisionRevision.segment_id == doc.id)
                )
                if existing:
                    return {"id": existing.id, "decision_id": existing.decision_id}
                decision = Decision(workspace_id=workspace, topic=data.topic)
                s.add(decision)
                s.flush()
            rev = s.scalar(
                select(DecisionRevision)
                .join(Decision)
                .where(Decision.workspace_id == workspace, DecisionRevision.segment_id == doc.id)
            )
            if rev and data.supersedes_id:
                if rev.id == data.supersedes_id:
                    raise HTTPException(409, "A revision cannot supersede itself")
                old_decision = rev.decision_id
                rev.decision_id, rev.supersedes_id = decision.id, data.supersedes_id
                s.flush()
                if old_decision != decision.id and not s.scalar(
                    select(DecisionRevision.id).where(DecisionRevision.decision_id == old_decision).limit(1)
                ):
                    s.execute(delete(Decision).where(Decision.id == old_decision))
            elif not rev:
                rev = DecisionRevision(
                    decision_id=decision.id,
                    segment_id=doc.id,
                    statement=doc.text,
                    occurred_on=doc.date,
                    supersedes_id=data.supersedes_id,
                )
                s.add(rev)
            s.flush()
            audit(s, workspace, user_id, "decision.revised", rev.id)
            return {"id": rev.id, "decision_id": decision.id}

    @app.patch("/workspaces/{workspace}/actions/{action_id}")
    def update_action(workspace: str, action_id: str, data: schemas.ActionUpdate, user_id=Depends(user)):
        with db.session() as s:
            membership(s, user_id, workspace, EDIT)
            action = s.scalar(
                select(ActionItem).where(ActionItem.id == action_id, ActionItem.workspace_id == workspace)
            )
            docs = {d.id for d in visible_documents(s, workspace, history=True)}
            if not action or action.segment_id not in docs:
                raise HTTPException(404, "Action not found")
            if data.evidence_id and data.evidence_id not in docs:
                raise HTTPException(404, "Evidence not found")
            due = (
                (data.due_date.isoformat() if data.due_date else None)
                if "due_date" in data.model_fields_set
                else action.due_date
            )
            result = s.execute(
                update(ActionItem)
                .where(ActionItem.id == action_id, ActionItem.revision == data.revision)
                .values(status=data.status, due_date=due, revision=ActionItem.revision + 1)
            )
            if not result.rowcount:
                raise HTTPException(409, "Action changed; refresh and retry")
            s.add(
                ActionHistory(
                    action_id=action_id,
                    status=data.status,
                    due_date=due,
                    actor_id=user_id,
                    evidence_id=data.evidence_id,
                )
            )
            audit(s, workspace, user_id, "action.updated", action_id)
            return {"revision": data.revision + 1, "status": data.status, "due_date": due}

    @app.get("/workspaces/{workspace}/actions/{action_id}/history")
    def action_history(workspace: str, action_id: str, user_id=Depends(user)):
        with db.session() as s:
            membership(s, user_id, workspace)
            action = s.scalar(
                select(ActionItem).where(ActionItem.id == action_id, ActionItem.workspace_id == workspace)
            )
            if not action or action.segment_id not in {d.id for d in visible_documents(s, workspace)}:
                raise HTTPException(404, "Action not found")
            return [
                {
                    "status": h.status,
                    "due_date": h.due_date,
                    "actor_id": h.actor_id,
                    "evidence_id": h.evidence_id,
                    "created_at": h.created_at,
                }
                for h in s.scalars(
                    select(ActionHistory)
                    .where(ActionHistory.action_id == action_id)
                    .order_by(ActionHistory.created_at)
                )
            ]

    @app.post("/workspaces/{workspace}/query")
    def query(workspace: str, data: schemas.Query, user_id=Depends(user)):
        limiter.check(f"query:{workspace}:{user_id}", 30, 60)
        if data.use_model and not settings.mistral_key:
            raise HTTPException(503, "Generation provider is not configured")
        with db.session() as s:
            membership(s, user_id, workspace)
            if data.meeting_ids is not None:
                for meeting_id in set(data.meeting_ids):
                    if scoped_meeting(s, workspace, meeting_id).status != "READY":
                        raise HTTPException(409, "Meeting is not ready")
            incompatible = (
                select(TranscriptVersion.id)
                .join(Meeting, Meeting.current_version == TranscriptVersion.id)
                .where(
                    Meeting.workspace_id == workspace,
                    Meeting.status == "READY",
                    TranscriptVersion.embedding_model != settings.embedding_model,
                )
            )
            if data.meeting_ids is not None:
                incompatible = incompatible.where(Meeting.id.in_(data.meeting_ids))
            if s.scalar(incompatible.limit(1)):
                raise HTTPException(409, "A meeting needs reindexing with the configured embedding model")
            docs = visible_documents(s, workspace, data.meeting_ids)
            history = ""
            if data.conversation_id:
                convo = s.scalar(
                    select(Conversation).where(
                        Conversation.id == data.conversation_id,
                        Conversation.workspace_id == workspace,
                        Conversation.user_id == user_id,
                    )
                )
                if not convo:
                    raise HTTPException(404, "Conversation not found")
                history = (
                    s.scalar(
                        select(Message.content)
                        .where(Message.conversation_id == convo.id, Message.role == "user")
                        .order_by(Message.created_at.desc())
                        .limit(1)
                    )
                    or ""
                )
        index_degraded = False
        try:
            index = vector_index()
        except Exception:
            index = None
            index_degraded = True
        search = Search(encoder, settings.reranker_model, index)
        if settings.redis_url:
            search = CachedSearch(search, settings.redis_url, user_id)
        start = time.perf_counter()
        try:
            result = QueryAgent(search, settings.mistral_key).run(
                data.question, docs, workspace, history, data.use_model
            )
        except (httpx.HTTPError, ValueError, KeyError, TypeError, RuntimeError) as error:
            query_failures.inc()
            if isinstance(error, VerificationError):
                verification_failures.inc()
            log.warning("Query failed: %s", type(error).__name__)
            raise HTTPException(503, "Query processing failed; retry or use extractive mode") from error
        finally:
            query_latency.observe(time.perf_counter() - start)
        if index_degraded:
            result["trace"].insert(0, {"stage": "index", "degraded": True})
        tool_calls.inc(result["tool_calls"])
        for stage in result["trace"]:
            if stage["stage"] in {"retrieve", "correct"}:
                retrieval_latency.observe(stage.get("dense_ms", 0) / 1000)
                if stage.get("rerank_ms", 0):
                    rerank_latency.observe(stage["rerank_ms"] / 1000)
                if "cache_hit" in stage:
                    cache_hits.labels("hit" if stage["cache_hit"] else "miss").inc()
            if stage["stage"] == "correct":
                corrections.inc()
            if stage["stage"] == "verify" and stage.get("provider_ms", 0):
                provider_latency.observe(stage["provider_ms"] / 1000)
        usage = result["usage"]
        for direction, key, cost in (
            ("input", "prompt_tokens", settings.input_cost_per_million),
            ("output", "completion_tokens", settings.output_cost_per_million),
        ):
            count = usage.get(key, 0)
            if isinstance(count, (int, float)) and count > 0:
                model_tokens.labels(direction).inc(count)
                if cost:
                    model_cost.inc(count * cost / 1_000_000)
        with db.session() as s:
            membership(s, user_id, workspace)
            current = {d.id for d in visible_documents(s, workspace, data.meeting_ids)}
            if not {d.id for d in docs} <= current:
                raise HTTPException(409, "Meeting evidence changed; retry the query")
            if data.conversation_id:
                convo = s.scalar(
                    select(Conversation).where(
                        Conversation.id == data.conversation_id,
                        Conversation.workspace_id == workspace,
                        Conversation.user_id == user_id,
                    )
                )
                if not convo:
                    raise HTTPException(404, "Conversation not found")
            else:
                convo = Conversation(workspace_id=workspace, user_id=user_id)
                s.add(convo)
                s.flush()
            s.add_all(
                [
                    Message(conversation_id=convo.id, role="user", content=data.question),
                    Message(
                        conversation_id=convo.id,
                        role="assistant",
                        content=result["answer"],
                        citations=result["citations"],
                    ),
                ]
            )
            audit(s, workspace, user_id, "query.completed", convo.id)
            conversation_id = convo.id
        return {
            "conversation_id": conversation_id,
            **{
                k: result[k]
                for k in (
                    "answer",
                    "citations",
                    "trace",
                    "mode",
                    "tool_calls",
                    "model_calls",
                    "context_tokens",
                    "full_tokens",
                    "usage",
                )
            },
            "generation": "provider" if data.use_model else "extractive",
        }

    @app.get("/workspaces/{workspace}/conversations/{conversation_id}")
    def conversation(workspace: str, conversation_id: str, user_id=Depends(user)):
        with db.session() as s:
            membership(s, user_id, workspace)
            convo = s.scalar(
                select(Conversation).where(
                    Conversation.id == conversation_id,
                    Conversation.workspace_id == workspace,
                    Conversation.user_id == user_id,
                )
            )
            if not convo:
                raise HTTPException(404, "Conversation not found")
            return [
                {"role": m.role, "content": m.content, "citations": m.citations}
                for m in s.scalars(
                    select(Message)
                    .where(Message.conversation_id == convo.id)
                    .order_by(Message.created_at, Message.id)
                )
            ]

    @app.get("/workspaces/{workspace}/audit")
    def audit_log(workspace: str, user_id=Depends(user)):
        with db.session() as s:
            membership(s, user_id, workspace, ADMIN)
            return [
                {
                    "event": a.event,
                    "object_id": a.object_id,
                    "actor_id": a.actor_id,
                    "created_at": a.created_at,
                }
                for a in s.scalars(
                    select(AuditEvent)
                    .where(AuditEvent.workspace_id == workspace)
                    .order_by(AuditEvent.created_at.desc())
                    .limit(100)
                )
            ]

    @app.get("/metrics", response_class=PlainTextResponse)
    def metrics(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
        if not settings.metrics_token:
            raise HTTPException(404, "Metrics are disabled")
        if (
            not credentials
            or credentials.scheme.lower() != "bearer"
            or not hmac.compare_digest(credentials.credentials, settings.metrics_token)
        ):
            raise HTTPException(401, "Metrics token required")
        with db.session() as s:
            counts = dict(s.execute(select(Job.state, func.count()).group_by(Job.state)).all())
        for state in ("queued", "running", "done", "failed", "cancelled"):
            job_states.labels(state).set(counts.get(state, 0))
        return PlainTextResponse(generate_latest(registry), media_type="text/plain; version=0.0.4")

    return app


app = create_app()
