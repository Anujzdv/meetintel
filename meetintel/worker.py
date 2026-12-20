"""Durable SQL job runner with optional Redis/RQ wakeups and lease recovery."""

import logging
import random
import threading
import time
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from sqlalchemy import and_, delete, exists, or_, select, update

from meetintel.config import Settings
from meetintel.db import Database, uid
from meetintel.knowledge import annotations, due_date, split_transcript
from meetintel.logging import configure_logging
from meetintel.models import (
    ActionHistory,
    ActionItem,
    Decision,
    DecisionRevision,
    IndexEvent,
    Job,
    Meeting,
    Segment,
    TranscriptVersion,
)
from meetintel.retrieval import ChromaIndex, Document, Encoder

log = logging.getLogger(__name__)


def retry_delay(error, attempts):
    delay = min(300, 2**attempts + random.uniform(0, 2))
    response = getattr(error, "response", None)
    if response is not None and response.status_code == 429:
        try:
            delay = max(delay, min(300, float(response.headers.get("Retry-After", "0"))))
        except (TypeError, ValueError):
            pass
    return delay


def permanent_error(error):
    response = getattr(error, "response", None)
    status = response.status_code if response is not None else 0
    return isinstance(error, (ValueError, UnicodeError)) or (400 <= status < 500 and status not in {408, 429})


def save_annotations(s, meeting, records):
    for record in records:
        if record["kind"] == "decision":
            decision = Decision(workspace_id=meeting.workspace_id, topic=record["topic"])
            s.add(decision)
            s.flush()
            s.add(
                DecisionRevision(
                    decision_id=decision.id,
                    segment_id=record["segment_id"],
                    statement=record["quote"],
                    occurred_on=meeting.meeting_date,
                )
            )
        elif record["kind"] == "action":
            action = ActionItem(
                workspace_id=meeting.workspace_id,
                segment_id=record["segment_id"],
                description=record["quote"],
                owner=record["owner"],
                due_date=due_date(record["quote"], meeting.meeting_date),
            )
            s.add(action)
            s.flush()
            s.add(
                ActionHistory(
                    action_id=action.id,
                    status="open",
                    due_date=action.due_date,
                    evidence_id=record["segment_id"],
                )
            )


def notify(settings, job_id):
    if settings.redis_url:
        try:
            from redis import Redis
            from rq import Queue

            Queue(
                "meetintel",
                connection=Redis.from_url(settings.redis_url, socket_connect_timeout=2, socket_timeout=2),
            ).enqueue("meetintel.worker.process_job", job_id, job_timeout=7200, result_ttl=0)
        except Exception:
            log.warning("Queue notification failed; SQL recovery will pick up the job")


class Processor:
    def __init__(self, db, settings, encoder=None, transcribe=None):
        self.db, self.settings = db, settings
        self.encoder = encoder or Encoder(settings.embedding_model)
        self.transcribe = transcribe or self.read_source

    def read_source(self, meeting):
        path = Path(meeting.source_path).resolve()
        root = self.settings.data_dir.resolve()
        if not path.is_relative_to(root):
            raise ValueError("Invalid stored path")
        if path.suffix == ".txt":
            return path.read_text(encoding="utf-8")
        from core.transcriber import transcribe_all
        from utils.audio_processor import process_input

        with TemporaryDirectory(prefix="meetintel-audio-") as tmp:
            return transcribe_all(process_input(str(path), Path(tmp)), meeting.language)

    def claim(self, job_id):
        now, token = time.time(), uid()
        with self.db.session() as s:
            result = s.execute(
                update(Job)
                .where(
                    Job.id == job_id,
                    Job.attempts < self.settings.max_attempts,
                    or_(
                        and_(Job.state == "queued", Job.available_at <= now),
                        and_(Job.state == "running", Job.lease_until < now),
                    ),
                )
                .values(
                    state="running",
                    lease_token=token,
                    lease_until=now + self.settings.lease_seconds,
                    attempts=Job.attempts + 1,
                )
            )
            return token if result.rowcount else None

    def owned(self, s, job_id, token):
        return s.scalar(
            select(Job)
            .where(
                Job.id == job_id,
                Job.state == "running",
                Job.lease_token == token,
                Job.lease_until >= time.time(),
            )
            .with_for_update()
        )

    def heartbeat(self, job_id, token, stop):
        while not stop.wait(max(1, self.settings.lease_seconds / 3)):
            try:
                with self.db.session() as s:
                    s.execute(
                        update(Job)
                        .where(Job.id == job_id, Job.lease_token == token, Job.state == "running")
                        .values(lease_until=time.time() + self.settings.lease_seconds)
                    )
            except Exception:
                log.warning("Job heartbeat failed")

    def run(self, job_id):
        token = self.claim(job_id)
        if not token:
            return False
        stop = threading.Event()
        thread = threading.Thread(target=self.heartbeat, args=(job_id, token, stop), daemon=True)
        thread.start()
        try:
            with self.db.session() as s:
                job = self.owned(s, job_id, token)
                meeting = s.get(Meeting, job.meeting_id)
                kind = job.kind
            if kind == "ingest":
                self.ingest(job_id, token, meeting)
            elif kind == "index":
                self.index(job_id, token, meeting)
            elif kind == "delete":
                self.delete(job_id, token, meeting)
            else:
                raise ValueError("Unknown job type")
        except Exception as error:
            log.warning("Job failed: %s", type(error).__name__)
            with self.db.session() as s:
                job = self.owned(s, job_id, token)
                if job:
                    permanent = permanent_error(error) or job.attempts >= self.settings.max_attempts
                    job.state = "failed" if permanent else "queued"
                    job.error_code = type(error).__name__[:80]
                    job.available_at = time.time() + retry_delay(error, job.attempts)
                    job.lease_token = job.lease_until = None
                    if permanent:
                        meeting = s.get(Meeting, job.meeting_id)
                        if meeting.status != "DELETING" and not meeting.current_version:
                            meeting.status = "FAILED"
        finally:
            stop.set()
            thread.join(timeout=2)
        return True

    def ingest(self, job_id, token, meeting):
        with self.db.session() as s:
            job = self.owned(s, job_id, token)
            if not job or meeting.status == "DELETING":
                return
            s.get(Meeting, meeting.id).status = "PROCESSING"
            job.progress = "transcribing"
        parts = split_transcript(self.transcribe(meeting))
        if not parts:
            raise ValueError("No transcript")
        # Reserve stable IDs before extracting; no partial version is published.
        segments = [Segment(id=uid(), position=i, text=t) for i, t in enumerate(parts)]
        with self.db.session() as s:
            job = self.owned(s, job_id, token)
            current = s.get(Meeting, meeting.id)
            if not job or current.status == "DELETING":
                return
            version = TranscriptVersion(
                meeting_id=meeting.id, number=1, embedding_model=self.settings.embedding_model
            )
            s.add(version)
            s.flush()
            for segment in segments:
                segment.version_id = version.id
                s.add(segment)
            s.flush()
            index_job = Job(workspace_id=meeting.workspace_id, meeting_id=meeting.id, kind="index")
            s.add(index_job)
            s.flush()
            s.add(IndexEvent(version_id=version.id, job_id=index_job.id))
            current.status = "INDEXING"
            job.state, job.progress = "done", "transcribed"
            job.lease_token = job.lease_until = None
            index_id = index_job.id
        notify(self.settings, index_id)

    def index(self, job_id, token, meeting):
        with self.db.session() as s:
            event = s.scalar(select(IndexEvent).where(IndexEvent.job_id == job_id))
            if not event:
                raise ValueError("Missing indexing event")
            version_id = event.version_id
            version = s.get(TranscriptVersion, version_id)
            if version.embedding_model != self.settings.embedding_model:
                raise ValueError("Embedding model differs from transcript version")
            already_indexed = version.indexed
            rows = list(
                s.scalars(select(Segment).where(Segment.version_id == version_id).order_by(Segment.position))
            )
        key = self.settings.mistral_key if self.settings.extract_with_model else ""
        records = annotations(rows, meeting.title, key) if not already_indexed else []
        vectors = self.encoder.encode([row.text for row in rows])
        docs = [
            Document(row.id, meeting.id, version_id, row.position, row.text, vec, meeting.meeting_date)
            for row, vec in zip(rows, vectors, strict=True)
        ]
        if self.settings.chroma_host:
            with closing(
                ChromaIndex(self.settings.chroma_host, self.settings.chroma_port, version.embedding_model)
            ) as index:
                index.upsert(meeting.workspace_id, docs)
        with self.db.session() as s:
            job = self.owned(s, job_id, token)
            current = s.get(Meeting, meeting.id)
            if not job or not current or current.status == "DELETING":
                return
            for doc in docs:
                s.get(Segment, doc.id).embedding = doc.embedding
            if not already_indexed:
                save_annotations(s, meeting, records)
            s.get(TranscriptVersion, version_id).indexed = True
            s.scalar(select(IndexEvent).where(IndexEvent.job_id == job_id)).delivered = True
            current.current_version, current.status = version_id, "READY"
            current.revision += 1
            job.state, job.progress = "done", "ready"
            job.lease_token = job.lease_until = None

    def delete(self, job_id, token, meeting):
        with self.db.session() as s:
            versions = list(
                s.execute(
                    select(TranscriptVersion.id, TranscriptVersion.embedding_model).where(
                        TranscriptVersion.meeting_id == meeting.id
                    )
                )
            )
        if self.settings.chroma_host:
            for version, model_id in versions:
                with closing(
                    ChromaIndex(self.settings.chroma_host, self.settings.chroma_port, model_id)
                ) as index:
                    index.delete(meeting.workspace_id, version)
        with self.db.session() as s:
            if not self.owned(s, job_id, token):
                return
            current = s.get(Meeting, meeting.id)
            if current:
                decision_ids = list(
                    s.scalars(
                        select(DecisionRevision.decision_id)
                        .join(Segment, DecisionRevision.segment_id == Segment.id)
                        .join(TranscriptVersion, Segment.version_id == TranscriptVersion.id)
                        .where(TranscriptVersion.meeting_id == meeting.id)
                    )
                )
                path = Path(current.source_path).resolve()
                if not path.is_relative_to(self.settings.data_dir.resolve()):
                    raise ValueError("Invalid stored path")
                # Keep the job and source record available for retry if unlink fails.
                path.unlink(missing_ok=True)
                s.delete(current)
                s.flush()
                # Linked decisions may still have revisions from other meetings.
                if decision_ids:
                    s.execute(
                        delete(Decision).where(
                            Decision.workspace_id == meeting.workspace_id,
                            Decision.id.in_(decision_ids),
                            ~exists().where(DecisionRevision.decision_id == Decision.id),
                        )
                    )

    def sweep(self):
        now = time.time()
        with self.db.session() as s:
            expired = list(
                s.scalars(
                    select(Job).where(
                        Job.state == "running",
                        Job.lease_until < now,
                        Job.attempts >= self.settings.max_attempts,
                    )
                )
            )
            for job in expired:
                job.state, job.error_code = "failed", "LeaseExpired"
                job.lease_token = job.lease_until = None
                meeting = s.get(Meeting, job.meeting_id)
                if meeting.status != "DELETING" and not meeting.current_version:
                    meeting.status = "FAILED"
            ids = list(
                s.scalars(
                    select(Job.id)
                    .where(
                        or_(
                            and_(Job.state == "queued", Job.available_at <= now),
                            and_(Job.state == "running", Job.lease_until < now),
                        )
                    )
                    .order_by(Job.available_at)
                    .limit(20)
                )
            )
        for job_id in ids:
            self.run(job_id)
        return len(ids)


def process_job(job_id):
    settings = Settings()
    return Processor(Database(settings.database_url), settings).run(job_id)


def main():
    configure_logging()
    settings = Settings()
    db = Database(settings.database_url)
    processor = Processor(db, settings)
    while True:
        if settings.redis_url:
            try:
                from redis import Redis
                from rq import Queue, SimpleWorker

                conn = Redis.from_url(settings.redis_url, socket_connect_timeout=2, socket_timeout=2)
                SimpleWorker([Queue("meetintel", connection=conn)], connection=conn).work(
                    burst=True, max_jobs=1, logging_level="WARNING"
                )
            except Exception:
                log.warning("Redis unavailable; using SQL recovery")
        if not processor.sweep():
            time.sleep(2)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log.info("worker.stopped")
