from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient

from meetintel.api import create_app
from meetintel.config import Settings
from meetintel.db import Database
from meetintel.retrieval import HashEncoder
from meetintel.worker import Processor


@dataclass
class Environment:
    client: TestClient
    db: Database
    settings: Settings
    worker: Processor

    def register(self, name):
        result = self.client.post(
            "/auth/register",
            json={"email": name + "@example.org", "password": "long-password-123", "workspace": name},
        )
        assert result.status_code == 201, result.text
        data = result.json()
        return data["workspace_id"], {"Authorization": "Bearer " + data["access_token"]}, data["user_id"]

    def upload(
        self,
        workspace,
        headers,
        content=b"Decision: Use Redis.\nAction: Mira will ship by 2026-12-20.",
        filename="meeting.txt",
    ):
        return self.client.post(
            f"/workspaces/{workspace}/meetings",
            headers=headers,
            data={"title": "Review", "meeting_date": "2026-12-10", "language": "english"},
            files={"file": (filename, content, "application/octet-stream")},
        )

    def publish(self, workspace, headers, **kwargs):
        response = self.upload(workspace, headers, **kwargs)
        assert response.status_code == 201, response.text
        data = response.json()
        self.worker.run(data["job_id"])
        self.worker.sweep()
        return data["meeting"]["id"]


@pytest.fixture
def env(tmp_path):
    cfg = Settings(
        database_url="sqlite:///" + str(tmp_path / "db.sqlite"),
        data_dir=tmp_path / "files",
        jwt_secret="test-secret-" * 5,
        metrics_token="test-metrics-" * 5,
        embedding_model="hash-test-v1",
        reranker_model="",
        mistral_key="",
        redis_url="",
        chroma_host="",
        extract_with_model=False,
    )
    db = Database(cfg.database_url)
    db.create()
    with TestClient(create_app(cfg, db, HashEncoder())) as client:
        yield Environment(client, db, cfg, Processor(db, cfg, HashEncoder()))
    db.engine.dispose()
