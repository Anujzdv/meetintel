import time
from pathlib import Path

from sqlalchemy import select

from meetintel.db import uid
from meetintel.models import Decision, Job, Meeting


def test_upload_lifecycle_and_atomic_visibility(env):
    w, h, _ = env.register("owner")
    result = env.upload(w, h).json()
    meeting, job = result["meeting"]["id"], result["job_id"]
    base = f"/workspaces/{w}"
    assert env.client.get(base + f"/meetings/{meeting}", headers=h).json()["status"] == "QUEUED"
    assert env.worker.run(job)
    assert env.client.get(base + f"/meetings/{meeting}", headers=h).json()["segments"] == []
    assert env.client.get(base + "/intelligence", headers=h).json()["decisions"] == []
    assert env.worker.sweep() == 1
    record = env.client.get(base + f"/meetings/{meeting}", headers=h).json()
    assert record["status"] == "READY" and len(record["segments"]) == 2
    assert not env.worker.run(job)


def test_duplicate_is_scoped_to_workspace(env):
    w, h, _ = env.register("owner")
    first = env.upload(w, h).json()
    second = env.upload(w, h).json()
    assert second["duplicate"] and second["meeting"]["id"] == first["meeting"]["id"]
    other_w, other, _ = env.register("other")
    third = env.upload(other_w, other).json()
    assert not third["duplicate"] and third["meeting"]["id"] != first["meeting"]["id"]


def test_cancel_revokes_worker_lease(env):
    w, h, _ = env.register("owner")
    job = env.upload(w, h).json()["job_id"]
    token = env.worker.claim(job)
    assert token
    assert env.client.post(f"/workspaces/{w}/jobs/{job}/cancel", headers=h).status_code == 200
    with env.db.session() as s:
        assert env.worker.owned(s, job, token) is None
    assert not env.worker.run(job)


def test_retry_cancelled_job(env):
    w, h, _ = env.register("owner")
    job = env.upload(w, h).json()["job_id"]
    env.client.post(f"/workspaces/{w}/jobs/{job}/cancel", headers=h)
    assert env.client.post(f"/workspaces/{w}/jobs/{job}/retry", headers=h).status_code == 200
    assert env.worker.run(job)
    env.worker.sweep()
    assert env.client.get(f"/workspaces/{w}/jobs/{job}", headers=h).json()["state"] == "done"


def test_interrupted_worker_lease_is_reclaimed(env):
    w, h, _ = env.register("owner")
    job = env.upload(w, h).json()["job_id"]
    old = env.worker.claim(job)
    with env.db.session() as s:
        s.get(Job, job).lease_until = time.time() - 1
    new = env.worker.claim(job)
    assert new and new != old
    with env.db.session() as s:
        assert env.worker.owned(s, job, old) is None
        assert env.worker.owned(s, job, new).attempts == 2


def test_retries_stop_and_preserve_error_without_secret(env):
    w, h, _ = env.register("owner")
    job = env.upload(w, h).json()["job_id"]

    def fail(_):
        raise RuntimeError("secret provider message")

    env.worker.transcribe = fail
    for _ in range(env.settings.max_attempts):
        with env.db.session() as s:
            s.get(Job, job).available_at = 0
        env.worker.run(job)
    status = env.client.get(f"/workspaces/{w}/jobs/{job}", headers=h).json()
    assert status["state"] == "failed" and status["error"] == "RuntimeError"
    assert "secret" not in str(status)


def test_invalid_transcript_fails_without_retry(env):
    w, h, _ = env.register("owner")
    job = env.upload(w, h).json()["job_id"]
    env.worker.transcribe = lambda _: "  "
    env.worker.run(job)
    result = env.client.get(f"/workspaces/{w}/jobs/{job}", headers=h).json()
    assert result["state"] == "failed" and result["attempts"] == 1


def test_index_failure_never_publishes_partial_evidence(env):
    w, h, _ = env.register("owner")
    result = env.upload(w, h).json()
    env.worker.run(result["job_id"])

    class BrokenEncoder:
        def encode(self, _):
            raise RuntimeError("unavailable")

    env.worker.encoder = BrokenEncoder()
    env.worker.sweep()
    data = env.client.get(f"/workspaces/{w}/meetings/{result['meeting']['id']}", headers=h).json()
    assert data["status"] == "INDEXING" and not data["segments"]


def test_query_citations_resolve_to_original_segment(env):
    w, h, _ = env.register("owner")
    meeting = env.publish(w, h)
    result = env.client.post(f"/workspaces/{w}/query", headers=h, json={"question": "Who will ship?"}).json()
    segments = {
        s["id"]: s["text"]
        for s in env.client.get(f"/workspaces/{w}/meetings/{meeting}", headers=h).json()["segments"]
    }
    assert result["citations"] and result["model_calls"] == 0
    assert all(c["quote"] in segments[c["segment_id"]] for c in result["citations"])


def test_query_filters_meetings_and_persists_followup(env):
    w, h, _ = env.register("owner")
    a = env.publish(w, h)
    b = env.publish(w, h, content=b"Decision: Use PostgreSQL for analytics.")
    path = f"/workspaces/{w}"
    first = env.client.post(
        path + "/query", headers=h, json={"question": "Who will ship?", "meeting_ids": [a]}
    ).json()
    second = env.client.post(
        path + "/query",
        headers=h,
        json={"question": "When?", "conversation_id": first["conversation_id"], "meeting_ids": [a]},
    ).json()
    assert all(c["meeting_id"] == a for c in second["citations"])
    assert b not in {c["meeting_id"] for c in first["citations"]}
    assert len(env.client.get(path + "/conversations/" + first["conversation_id"], headers=h).json()) == 4


def test_unconfigured_model_is_explicit_error(env):
    w, h, _ = env.register("owner")
    assert (
        env.client.post(
            f"/workspaces/{w}/query", headers=h, json={"question": "What happened?", "use_model": True}
        ).status_code
        == 503
    )


def test_action_history_tracks_manual_status_and_deadline(env):
    w, h, _ = env.register("owner")
    env.publish(w, h)
    base = f"/workspaces/{w}"
    action = env.client.get(base + "/intelligence", headers=h).json()["actions"][0]
    response = env.client.patch(
        base + "/actions/" + action["id"],
        headers=h,
        json={"revision": action["revision"], "status": "in_progress", "due_date": "2026-12-22"},
    )
    assert response.status_code == 200
    assert (
        env.client.patch(
            base + "/actions/" + action["id"],
            headers=h,
            json={"revision": action["revision"], "status": "done"},
        ).status_code
        == 409
    )
    history = env.client.get(base + "/actions/" + action["id"] + "/history", headers=h).json()
    assert [x["status"] for x in history] == ["open", "in_progress"]
    assert history[-1]["due_date"] == "2026-12-22"


def test_link_decision_revisions_across_meetings(env):
    w, h, _ = env.register("owner")
    first = env.publish(w, h)
    second = env.publish(w, h, content=b"Decision revision: Use PostgreSQL instead.")
    base = f"/workspaces/{w}"
    info = env.client.get(base + "/intelligence", headers=h).json()["decisions"]
    old = next(d for d in info if d["meeting_id"] == first)
    new = next(d for d in info if d["meeting_id"] == second)
    response = env.client.post(
        base + "/decisions",
        headers=h,
        json={"topic": "Storage", "segment_id": new["segment_id"], "supersedes_id": old["id"]},
    )
    assert response.status_code == 201
    revisions = env.client.get(base + "/intelligence", headers=h).json()["decisions"]
    assert next(d for d in revisions if d["id"] == new["id"])["supersedes_id"] == old["id"]


def test_deletion_hides_evidence_and_cleans_source_and_conversations(env):
    w, h, _ = env.register("owner")
    meeting = env.publish(w, h)
    base = f"/workspaces/{w}"
    conversation = env.client.post(base + "/query", headers=h, json={"question": "Who will ship?"}).json()[
        "conversation_id"
    ]
    with env.db.session() as s:
        path = Path(s.get(Meeting, meeting).source_path)
    result = env.client.delete(base + f"/meetings/{meeting}", headers=h)
    assert result.status_code == 202
    assert env.client.get(base + "/intelligence", headers=h).json()["actions"] == []
    assert env.client.get(base + "/conversations/" + conversation, headers=h).status_code == 404
    env.worker.run(result.json()["job_id"])
    assert not path.exists()
    assert env.client.get(base + f"/meetings/{meeting}", headers=h).status_code == 404
    with env.db.session() as s:
        assert list(s.scalars(select(Decision).where(Decision.workspace_id == w))) == []


def test_deleting_one_meeting_preserves_linked_decision_from_another(env):
    w, h, _ = env.register("owner")
    first = env.publish(w, h)
    second = env.publish(w, h, content=b"Decision revision: Use PostgreSQL instead.")
    base = f"/workspaces/{w}"
    decisions = env.client.get(base + "/intelligence", headers=h).json()["decisions"]
    old = next(d for d in decisions if d["meeting_id"] == first)
    new = next(d for d in decisions if d["meeting_id"] == second)
    linked = env.client.post(
        base + "/decisions",
        headers=h,
        json={"topic": "Storage", "segment_id": new["segment_id"], "supersedes_id": old["id"]},
    )
    assert linked.status_code == 201
    job = env.client.delete(base + f"/meetings/{first}", headers=h).json()["job_id"]
    assert env.worker.run(job)
    remaining = env.client.get(base + "/intelligence", headers=h).json()["decisions"]
    assert [d["id"] for d in remaining] == [new["id"]]
    assert remaining[0]["supersedes_id"] is None
    with env.db.session() as s:
        assert s.get(Decision, old["decision_id"]) is not None


def test_deletion_retries_when_source_unlink_fails(env, monkeypatch):
    w, h, _ = env.register("owner")
    meeting = env.publish(w, h)
    base = f"/workspaces/{w}"
    with env.db.session() as s:
        path = Path(s.get(Meeting, meeting).source_path)
    job_id = env.client.delete(base + f"/meetings/{meeting}", headers=h).json()["job_id"]

    def fail_unlink(self, **kwargs):
        raise OSError("Temporary storage failure")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", fail_unlink)
        assert env.worker.run(job_id)
    with env.db.session() as s:
        job = s.get(Job, job_id)
        assert job.state == "queued"
        assert s.get(Meeting, meeting).status == "DELETING"
        job.available_at = 0
    assert path.exists()
    assert env.worker.run(job_id)
    assert not path.exists()
    assert env.client.get(base + f"/meetings/{meeting}", headers=h).status_code == 404


def test_expired_final_attempt_becomes_failed(env):
    w, h, _ = env.register("owner")
    job = env.upload(w, h).json()["job_id"]
    with env.db.session() as s:
        j = s.get(Job, job)
        j.state, j.attempts, j.lease_until, j.lease_token = "running", env.settings.max_attempts, 0, uid()
    env.worker.sweep()
    assert env.client.get(f"/workspaces/{w}/jobs/{job}", headers=h).json()["error"] == "LeaseExpired"


def test_registration_and_login(env):
    w, _, _ = env.register("owner")
    response = env.client.post(
        "/auth/token", json={"email": "OWNER@example.org", "password": "long-password-123"}
    )
    assert response.status_code == 200
    headers = {"Authorization": "Bearer " + response.json()["access_token"]}
    assert env.client.get("/workspaces", headers=headers).json()[0]["id"] == w
    assert (
        env.client.post("/auth/token", json={"email": "owner@example.org", "password": "wrong"}).status_code
        == 401
    )


def test_workspace_role_can_be_changed_and_revoked(env):
    w, owner, _ = env.register("owner")
    _, member, user_id = env.register("member")
    path = f"/workspaces/{w}"
    for role in ("viewer", "editor"):
        assert (
            env.client.put(
                path + "/members", headers=owner, json={"email": "member@example.org", "role": role}
            ).status_code
            == 200
        )
        assert (
            next(
                m for m in env.client.get(path + "/members", headers=member).json() if m["user_id"] == user_id
            )["role"]
            == role
        )
    assert env.client.delete(path + "/members/" + user_id, headers=owner).status_code == 200


def test_pagination_and_audit(env):
    w, h, _ = env.register("owner")
    env.publish(w, h)
    env.publish(w, h, content=b"Decision: Use PostgreSQL.")
    path = f"/workspaces/{w}"
    assert len(env.client.get(path + "/meetings?limit=1&offset=1", headers=h).json()) == 1
    assert env.client.get(path + "/meetings?limit=0", headers=h).status_code == 400
    assert any(a["event"] == "meeting.queued" for a in env.client.get(path + "/audit", headers=h).json())


def test_query_rejects_unknown_meeting_and_conversation(env):
    w, h, _ = env.register("owner")
    path = f"/workspaces/{w}/query"
    assert (
        env.client.post(path, headers=h, json={"question": "What?", "meeting_ids": ["unknown"]}).status_code
        == 404
    )
    assert (
        env.client.post(path, headers=h, json={"question": "What?", "conversation_id": "unknown"}).status_code
        == 404
    )


def test_invalid_payloads_and_dates_are_rejected(env):
    w, h, _ = env.register("owner")
    assert env.client.post(f"/workspaces/{w}/query", headers=h, json={"question": "x"}).status_code == 422
    assert (
        env.client.post(
            f"/workspaces/{w}/query", headers=h, json={"question": "What?", "workspace_id": "spoof"}
        ).status_code
        == 422
    )
    assert (
        env.client.post(
            "/auth/register", json={"email": "bad", "password": "short", "workspace": "x"}
        ).status_code
        == 422
    )


def test_source_not_ready_cannot_be_queried(env):
    w, h, _ = env.register("owner")
    meeting = env.upload(w, h).json()["meeting"]["id"]
    assert (
        env.client.post(
            f"/workspaces/{w}/query", headers=h, json={"question": "What happened?", "meeting_ids": [meeting]}
        ).status_code
        == 409
    )


def test_health_and_metrics_are_protected(env):
    assert env.client.get("/health/live").status_code == 200
    assert env.client.get("/health/ready").status_code == 200
    assert env.client.get("/metrics").status_code == 401
    _, h, _ = env.register("owner")
    assert env.client.get("/metrics", headers=h).status_code == 401
    operator = {"Authorization": "Bearer " + env.settings.metrics_token}
    assert "meetintel_requests_total" in env.client.get("/metrics", headers=operator).text


def test_queue_backpressure(env):
    w, h, _ = env.register("owner")
    with env.db.session() as s:
        for i in range(env.settings.max_pending):
            s.add(
                Meeting(
                    workspace_id=w,
                    title="Queued",
                    meeting_date="2026-01-01",
                    content_hash=f"hash{i}",
                    source_path="unused",
                    status="QUEUED",
                )
            )
    assert env.upload(w, h).status_code == 429


def test_failed_index_can_be_retried(env):
    w, h, _ = env.register("owner")
    upload = env.upload(w, h).json()
    env.worker.run(upload["job_id"])
    with env.db.session() as s:
        job = s.scalar(select(Job).where(Job.meeting_id == upload["meeting"]["id"], Job.kind == "index"))
        job.state, job.error_code = "failed", "Unavailable"
        s.get(Meeting, job.meeting_id).status = "FAILED"
        job_id = job.id
    assert env.client.post(f"/workspaces/{w}/jobs/{job_id}/retry", headers=h).status_code == 200
    env.worker.run(job_id)
    assert (
        env.client.get(f"/workspaces/{w}/meetings/{upload['meeting']['id']}", headers=h).json()["status"]
        == "READY"
    )
