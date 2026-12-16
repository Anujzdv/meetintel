"""Local synthetic load tests. No external AI calls. Run on a machine with spare RAM."""

import argparse
import json
import resource
import statistics
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient

from evaluation.baseline import environment
from evaluation.dataset import load_dataset
from evaluation.isolated import REPO, require_clean_directory
from evaluation.metrics import percentile
from meetintel.api import create_app
from meetintel.config import Settings
from meetintel.db import Database
from meetintel.models import Meeting, Membership, Segment, TranscriptVersion, User, Workspace
from meetintel.retrieval import CachedSearch, Document, HashEncoder, Search, model
from meetintel.security import issue_token
from meetintel.worker import Processor


def timing(values):
    return {f"p{p}_ms": percentile(values, p / 100) for p in (50, 95, 99)}


def api_load(root, chunks=1000):
    cfg = Settings(
        database_url="sqlite:///" + str(root / "load.db"),
        data_dir=root / "files",
        jwt_secret="local-load-test-" * 4,
        embedding_model="hash-test-v1",
        reranker_model="",
        redis_url="",
        chroma_host="",
        mistral_key="",
        extract_with_model=False,
    )
    db = Database(cfg.database_url)
    db.create()
    encoder = HashEncoder()
    texts = [f"Decision: Service {i % 20} uses storage shard {i} for the API." for i in range(chunks)]
    vectors = encoder.encode(texts)
    with db.session() as s:
        w = Workspace(name="Synthetic load")
        s.add(w)
        s.flush()
        users = [User(email=f"load{i}@example.org", password_hash="unused") for i in range(50)]
        s.add_all(users)
        s.flush()
        s.add_all(Membership(user_id=u.id, workspace_id=w.id, role="viewer") for u in users)
        m = Meeting(
            workspace_id=w.id,
            title="Synthetic",
            meeting_date="2026-01-01",
            content_hash="a" * 64,
            source_path=str(root / "unused.txt"),
            status="READY",
        )
        s.add(m)
        s.flush()
        v = TranscriptVersion(meeting_id=m.id, number=1, embedding_model=cfg.embedding_model, indexed=True)
        s.add(v)
        s.flush()
        m.current_version = v.id
        s.add_all(
            Segment(version_id=v.id, position=i, text=text, embedding=vec)
            for i, (text, vec) in enumerate(zip(texts, vectors, strict=True))
        )
        workspace = w.id
        headers = [{"Authorization": "Bearer " + issue_token(u.id, cfg)} for u in users]
    results = []
    with TestClient(create_app(cfg, db, encoder)) as client:
        for concurrency in (10, 25, 50):

            def request(i):
                start = time.perf_counter()
                response = client.post(
                    f"/workspaces/{workspace}/query",
                    headers=headers[i],
                    json={"question": f"Which storage shard does service {i % 20} use?"},
                )
                return (time.perf_counter() - start) * 1000, response.status_code

            start, cpu = time.perf_counter(), time.process_time()
            with ThreadPoolExecutor(max_workers=concurrency) as pool:
                responses = list(pool.map(request, range(concurrency)))
            elapsed = time.perf_counter() - start
            success = sum(status == 200 for _, status in responses)
            results.append(
                {
                    "concurrency": concurrency,
                    "requests": len(responses),
                    "chunks": chunks,
                    "seconds": elapsed,
                    "requests_per_second": len(responses) / elapsed,
                    "success_rate": success / len(responses),
                    "error_rate": 1 - success / len(responses),
                    "cpu_core_equivalents": (time.process_time() - cpu) / elapsed,
                    **timing([ms for ms, _ in responses]),
                }
            )
    db.engine.dispose()
    return results


def vector_load(count):
    import chromadb
    from chromadb.config import Settings as ChromaSettings

    rng = np.random.default_rng(42)
    matrix = rng.standard_normal((count, 64), dtype=np.float32)
    matrix /= np.linalg.norm(matrix, axis=1, keepdims=True)
    queries = matrix[:20] + rng.normal(0, 0.01, (20, 64)).astype(np.float32)
    with tempfile.TemporaryDirectory(prefix="meetintel-chroma-load-") as directory:
        client = chromadb.PersistentClient(
            path=directory, settings=ChromaSettings(anonymized_telemetry=False)
        )
        collection = client.create_collection(
            "synthetic_load", embedding_function=None, metadata={"hnsw:space": "cosine"}
        )
        start = time.perf_counter()
        for offset in range(0, count, 1000):
            end = min(count, offset + 1000)
            collection.add(ids=[str(i) for i in range(offset, end)], embeddings=matrix[offset:end].tolist())
        build = time.perf_counter() - start
        latencies, recalls = [], []
        for query in queries:
            exact = set(np.argsort(matrix @ query)[-10:].tolist())
            start = time.perf_counter()
            result = collection.query(query_embeddings=[query.tolist()], n_results=10, include=["distances"])
            latencies.append((time.perf_counter() - start) * 1000)
            recalls.append(len({int(i) for i in result["ids"][0]} & exact) / 10)
        size = sum(p.stat().st_size for p in Path(directory).rglob("*") if p.is_file())
        client.delete_collection("synthetic_load")
    return {
        "chunks": count,
        "dimensions": 64,
        "build_seconds": build,
        "index_bytes": size,
        "queries": len(queries),
        "ann_recall@10": statistics.mean(recalls),
        **timing(latencies),
    }


def embedding_load():
    segments, _ = load_dataset()
    texts = [s.text for s in segments] * 3
    name = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    encoder = model(name)
    encoder.encode(texts[:2], show_progress_bar=False)
    rows = []
    for batch in (16, 32, 64):
        start = time.perf_counter()
        encoder.encode(texts, batch_size=batch, normalize_embeddings=True, show_progress_bar=False)
        seconds = time.perf_counter() - start
        rows.append(
            {
                "batch_size": batch,
                "texts": len(texts),
                "seconds": seconds,
                "texts_per_second": len(texts) / seconds,
                "model": name,
            }
        )
    return rows


def cache_load():
    class MemoryCache:
        def __init__(self):
            self.values = {}

        def get(self, key):
            return self.values.get(key)

        def setex(self, key, ttl, value):
            self.values[key] = value

    encoder = HashEncoder()
    texts = [f"Service {i} uses Redis." for i in range(1000)]
    docs = [
        Document(str(i), "m", "v", i, text, vec)
        for i, (text, vec) in enumerate(zip(texts, encoder.encode(texts), strict=True))
    ]
    search = CachedSearch.__new__(CachedSearch)
    search.inner, search.scope, search.reranker_name, search.redis = (
        Search(encoder),
        "test",
        "",
        MemoryCache(),
    )
    samples = []
    for _ in range(20):
        start = time.perf_counter()
        _, trace = search.search("Service uses Redis", docs, "workspace")
        samples.append({"ms": (time.perf_counter() - start) * 1000, "hit": trace["cache_hit"]})
    return {
        "backend": "in-memory Redis stub",
        "requests": len(samples),
        "hit_rate": statistics.mean(r["hit"] for r in samples),
        "miss_ms": samples[0]["ms"],
        "hit_p50_ms": statistics.median(r["ms"] for r in samples[1:]),
    }


def worker_load(root):
    cfg = Settings(
        database_url="sqlite:///" + str(root / "worker.db"),
        data_dir=root / "uploads",
        jwt_secret="local-worker-test-" * 4,
        embedding_model="hash-test-v1",
        reranker_model="",
        redis_url="",
        chroma_host="",
        mistral_key="",
        extract_with_model=False,
    )
    db = Database(cfg.database_url)
    db.create()
    worker = Processor(db, cfg, HashEncoder())
    with TestClient(create_app(cfg, db, HashEncoder())) as client:
        reg = client.post(
            "/auth/register",
            json={"email": "worker@example.org", "password": "long-password-123", "workspace": "load"},
        ).json()
        headers = {"Authorization": "Bearer " + reg["access_token"]}
        jobs, accepted = [], []
        for i in range(10):
            response = client.post(
                f"/workspaces/{reg['workspace_id']}/meetings",
                headers=headers,
                data={"title": f"Meeting {i}", "meeting_date": "2026-01-01"},
                files={"file": (f"m{i}.txt", f"Decision: Service {i} uses Redis.".encode())},
            )
            response.raise_for_status()
            jobs.append(response.json()["job_id"])
            accepted.append(time.perf_counter())
        start = time.perf_counter()
        waits = []
        for job, enqueued in zip(jobs, accepted, strict=True):
            waits.append((time.perf_counter() - enqueued) * 1000)
            worker.run(job)
        worker.sweep()
        elapsed = time.perf_counter() - start
        ready = sum(
            m["status"] == "READY"
            for m in client.get(f"/workspaces/{reg['workspace_id']}/meetings", headers=headers).json()
        )
    db.engine.dispose()
    return {
        "meetings": len(jobs),
        "ready": ready,
        "seconds": elapsed,
        "meetings_per_second": ready / elapsed,
        "ingest_queue_wait": timing(waits),
    }


def main():
    require_clean_directory()
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default=str(REPO / "evaluation/reports/load_test_results.json"))
    parser.add_argument("--max-vector-size", type=int, default=100000)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="meetintel-load-") as directory:
        root = Path(directory)
        result = {
            "environment": environment(),
            "api": api_load(root),
            "worker": worker_load(root),
            "cache": cache_load(),
            "embedding": embedding_load(),
            "chroma": [vector_load(n) for n in (1000, 10000, 100000) if n <= args.max_vector_size],
        }
    result["peak_rss_native"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    result["configuration"] = (
        "Synthetic local ASGI requests, SQLite and hash encoder; one query per user. "
        "Chroma uses 64 dimensional random vectors, not full transcript records. "
        "No network LLM, Redis, PostgreSQL or production concurrency claims."
    )
    Path(args.output).write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
