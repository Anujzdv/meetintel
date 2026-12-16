import json
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select

from meetintel.agent import QueryAgent
from meetintel.config import Settings
from meetintel.knowledge import annotations, split_transcript
from meetintel.models import Job, Meeting, TranscriptVersion
from meetintel.retrieval import CachedSearch, Document, HashEncoder, Search


def test_revision_is_atomic_and_preserves_history(env):
    workspace, headers, _ = env.register("owner")
    meeting = env.publish(workspace, headers)
    base = f"/workspaces/{workspace}/meetings/{meeting}"
    original = env.client.get(base, headers=headers).json()
    response = env.client.post(
        base + "/versions",
        headers=headers,
        json={
            "revision": original["revision"],
            "text": "Decision: Use PostgreSQL.\nAction: Dev will migrate by 2027-01-10.",
        },
    )
    assert response.status_code == 202
    assert env.client.get(base, headers=headers).json()["version_id"] == original["version_id"]
    assert (
        env.client.post(
            base + "/versions",
            headers=headers,
            json={"revision": original["revision"], "text": "Decision: Conflicting edit."},
        ).status_code
        == 409
    )
    assert env.worker.run(response.json()["job_id"])
    current = env.client.get(base, headers=headers).json()
    assert current["version_id"] != original["version_id"]
    versions = env.client.get(base + "/versions", headers=headers).json()
    assert [v["current"] for v in versions] == [False, True]
    memory = env.client.get(f"/workspaces/{workspace}/intelligence", headers=headers).json()
    assert len(memory["decisions"]) == 2 and len(memory["actions"]) == 2


def test_reindex_is_idempotent_and_keeps_existing_evidence_on_failure(env):
    workspace, headers, _ = env.register("owner")
    meeting = env.publish(workspace, headers)
    base = f"/workspaces/{workspace}/meetings/{meeting}"
    original = env.client.get(base, headers=headers).json()
    result = env.client.post(base + "/reindex", headers=headers, json={"revision": original["revision"]})
    assert result.status_code == 202
    assert (
        env.client.post(
            base + "/reindex", headers=headers, json={"revision": original["revision"] + 1}
        ).status_code
        == 409
    )

    class Broken:
        def encode(self, _):
            raise ValueError("bad model")

    env.worker.encoder = Broken()
    env.worker.run(result.json()["job_id"])
    assert env.client.get(base, headers=headers).json()["version_id"] == original["version_id"]
    assert env.client.get(base, headers=headers).json()["status"] == "READY"
    env.worker.encoder = HashEncoder()
    assert (
        env.client.post(
            f"/workspaces/{workspace}/jobs/{result.json()['job_id']}/retry", headers=headers
        ).status_code
        == 200
    )
    env.worker.run(result.json()["job_id"])
    assert (
        len(env.client.get(f"/workspaces/{workspace}/intelligence", headers=headers).json()["decisions"]) == 1
    )


def test_version_endpoints_are_scoped_and_cancel_preserves_current(env):
    workspace, headers, _ = env.register("owner")
    _, attacker, _ = env.register("attacker")
    meeting = env.publish(workspace, headers)
    base = f"/workspaces/{workspace}/meetings/{meeting}"
    current = env.client.get(base, headers=headers).json()
    assert env.client.get(base + "/versions", headers=attacker).status_code == 404
    assert (
        env.client.post(
            base + "/reindex", headers=attacker, json={"revision": current["revision"]}
        ).status_code
        == 404
    )
    job = env.client.post(
        base + "/versions",
        headers=headers,
        json={"revision": current["revision"], "text": "Decision: Use SQL."},
    ).json()["job_id"]
    env.client.post(f"/workspaces/{workspace}/jobs/{job}/cancel", headers=headers)
    assert env.client.get(base, headers=headers).json()["version_id"] == current["version_id"]


def test_mismatched_embedding_model_is_rejected(env):
    workspace, headers, _ = env.register("owner")
    meeting = env.publish(workspace, headers)
    with env.db.session() as s:
        m = s.get(Meeting, meeting)
        s.get(TranscriptVersion, m.current_version).embedding_model = "different"
    base = f"/workspaces/{workspace}"
    assert (
        env.client.post(base + "/query", headers=headers, json={"question": "Who ships?"}).status_code == 409
    )
    revision = env.client.get(base + "/meetings/" + meeting, headers=headers).json()["revision"]
    assert (
        env.client.post(
            base + "/meetings/" + meeting + "/reindex", headers=headers, json={"revision": revision}
        ).status_code
        == 409
    )


def test_deadline_and_blocker_candidates_are_review_only(env):
    workspace, headers, _ = env.register("owner")
    env.publish(
        workspace,
        headers,
        content=b"Action: Mira will ship API by 2026-12-20.\nBlocker: API tests are failing.",
    )
    env.publish(
        workspace,
        headers,
        content=b"Action: Mira will ship API by 2026-12-24.\nBlocker: API tests are failing.",
    )
    info = env.client.get(f"/workspaces/{workspace}/intelligence", headers=headers).json()
    assert len(info["deadline_candidates"]) == 1
    assert len(info["recurring_blockers"]) == 1
    assert all(a["status"] == "open" for a in info["actions"])


def test_model_extraction_rejects_fabricated_quotes(monkeypatch):
    segments = [SimpleNamespace(id="a", text="Mira will ship the API.")]
    body = {
        "items": [
            {"kind": "action", "segment_id": "a", "quote": "Mira will ship the API.", "owner": "Mira"},
            {"kind": "decision", "segment_id": "a", "quote": "Invented decision"},
            {"kind": "action", "segment_id": "foreign", "quote": "Mira will ship the API."},
            "ignore",
        ]
    }

    def post(*args, **kwargs):
        return httpx.Response(
            200,
            request=httpx.Request("POST", args[0]),
            json={"choices": [{"message": {"content": json.dumps(body)}}]},
        )

    monkeypatch.setattr("meetintel.providers.httpx.post", post)
    result = annotations(segments, "Meeting", "test-key")
    assert len(result) == 1 and result[0]["owner"] == "Mira"


def test_extraction_and_transcript_budgets_are_bounded():
    with pytest.raises(ValueError):
        split_transcript("x" * 2_000_001)
    with pytest.raises(ValueError):
        split_transcript("x\n" * 2001)
    segments = [SimpleNamespace(id=str(i), text="x" * 800) for i in range(400)]
    with pytest.raises(ValueError):
        annotations(segments, "Meeting", "test-key")


def test_invalid_provider_claims_are_rejected(monkeypatch):
    encoder = HashEncoder()
    text = "Mira will ship the API."
    doc = Document("claim-a", "m", "v", 0, text, encoder.encode([text])[0])
    monkeypatch.setattr(
        "meetintel.agent.mistral_claims",
        lambda *args: ([{"source_id": "claim-a", "quote": "Mira invented this."}], {}),
    )
    with pytest.raises(ValueError, match="verbatim"):
        QueryAgent(Search(encoder), "key").run("Who will ship the API?", [doc], "claims", use_model=True)


def test_chroma_failure_falls_back_to_authorized_exact_search():
    encoder = HashEncoder()
    doc = Document(
        "a", "m", "v", 0, "Mira will ship the API.", encoder.encode(["Mira will ship the API."])[0]
    )

    class Unavailable:
        def search(self, *args):
            raise ConnectionError()

    hits, timing = Search(encoder, chroma=Unavailable()).search("ship API", [doc], "w")
    assert hits[0]["document"].id == "a" and timing["degraded"]


def test_cache_is_scoped_and_rehydrates_current_documents(monkeypatch):
    class RedisStub:
        def __init__(self):
            self.values = {}

        def get(self, key):
            return self.values.get(key)

        def setex(self, key, ttl, value):
            self.values[key] = value

    redis = RedisStub()
    monkeypatch.setattr("redis.Redis.from_url", lambda *a, **k: redis)
    encoder = HashEncoder()
    doc = Document(
        "a", "m", "v", 0, "Mira will ship the API.", encoder.encode(["Mira will ship the API."])[0]
    )
    first = CachedSearch(Search(encoder), "redis://unused", "user-a")
    assert not first.search("ship API", [doc], "w")[1]["cache_hit"]
    assert first.search("ship API", [doc], "w")[1]["cache_hit"]
    second = CachedSearch(Search(encoder), "redis://unused", "user-b")
    assert not second.search("ship API", [doc], "w")[1]["cache_hit"]
    assert first.search("ship API", [], "w")[0] == []


def test_config_requires_secrets_and_provider_key():
    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        Settings(jwt_secret="short").validate_api()
    with pytest.raises(RuntimeError, match="Wildcard"):
        Settings(jwt_secret="x" * 32, cors_origins=("*",)).validate_api()
    with pytest.raises(RuntimeError, match="MISTRAL"):
        Settings(jwt_secret="x" * 32, extract_with_model=True, mistral_key="").validate_api()


def test_index_job_never_publishes_after_cancellation(env):
    workspace, headers, _ = env.register("owner")
    data = env.upload(workspace, headers).json()
    env.worker.run(data["job_id"])
    with env.db.session() as s:
        job = s.scalar(select(Job).where(Job.meeting_id == data["meeting"]["id"], Job.kind == "index"))
        job_id = job.id
    env.client.post(f"/workspaces/{workspace}/jobs/{job_id}/cancel", headers=headers)
    assert not env.worker.run(job_id)
    assert (
        env.client.get(f"/workspaces/{workspace}/meetings/{data['meeting']['id']}", headers=headers).json()[
            "segments"
        ]
        == []
    )
