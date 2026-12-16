"""Retrieval over authorized, current SQL segments. Vector services are derived indexes."""

import hashlib
import json
import math
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from functools import lru_cache
from uuid import UUID

import httpx
import numpy as np
from rank_bm25 import BM25Okapi

TOKEN = re.compile(r"[\w\u0300-\u036f\u0900-\u097f]+(?:[-_][\w\u0300-\u036f\u0900-\u097f]+)*", re.UNICODE)
STOP = set(
    "a an the is are was were what who which when where why how did do does for "
    "to of in on at and or it its this that be by from with as about after before".split()
)


def tokens(text):
    words = TOKEN.findall(text.casefold())
    return [
        part
        for word in words
        for part in ([word] + re.split("[-_]", word) if "-" in word or "_" in word else [word])
        if part not in STOP
    ]


def token_count(text):
    """Portable estimate, not a provider billing token count."""
    return len(re.findall(r"\w+|[^\w\s]", text, re.UNICODE))


@lru_cache(maxsize=2)
def model(name):
    from sentence_transformers import SentenceTransformer

    repo, _, revision = name.partition("@")
    return SentenceTransformer(repo, device="cpu", revision=revision or None, trust_remote_code=False)


@lru_cache(maxsize=2)
def reranker(name):
    from sentence_transformers import CrossEncoder

    repo, _, revision = name.partition("@")
    return CrossEncoder(repo, device="cpu", revision=revision or None, trust_remote_code=False)


class Encoder:
    def __init__(self, name):
        self.name = name

    def encode(self, texts):
        return (
            model(self.name)
            .encode(texts, batch_size=32, normalize_embeddings=True, show_progress_bar=False)
            .tolist()
        )


class HashEncoder:
    """Deterministic test/benchmark fixture; never a semantic model."""

    name = "hash-test-v1"

    def encode(self, texts):
        result = []
        for text in texts:
            vector = [0.0] * 256
            for word in tokens(text):
                index = int.from_bytes(hashlib.sha256(word.encode()).digest()[:2], "big") % 256
                vector[index] += 1
            norm = math.sqrt(sum(x * x for x in vector)) or 1
            result.append([x / norm for x in vector])
        return result


@dataclass
class Document:
    id: str
    meeting: str
    version: str
    position: int
    text: str
    embedding: list
    date: str = ""


def cosine(a, b):
    if not a or len(a) != len(b):
        return 0.0
    denominator = math.sqrt(sum(x * x for x in a) * sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b, strict=True)) / denominator if denominator else 0.0


def rrf(*rankings, constant=60):
    scores = {}
    for ranking in rankings:
        for rank, key in enumerate(dict.fromkeys(ranking), 1):
            scores[key] = scores.get(key, 0) + 1 / (constant + rank)
    return sorted(scores, key=lambda key: (-scores[key], key))


def rewrite(query):
    # Deterministic expansion keeps identifiers intact and adds no model call.
    substitutions = {
        "deadline": "due date",
        "owner": "assigned action",
        "blocker": "blocked dependency",
        "changed": "revision instead",
        "decisions": "decision agreed",
        "who": "owner assigned",
    }
    extra = [value for key, value in substitutions.items() if key in tokens(query)]
    return query + (" " + " ".join(extra) if extra else "")


class ChromaIndex:
    """Small client for Chroma's v2 HTTP API; never loads server settings or dotenv files."""

    def __init__(self, host, port, model_id):
        self.client = httpx.Client(base_url=f"http://{host}:{port}", timeout=15, trust_env=False)
        self.root = "/api/v2/tenants/default_tenant/databases/default_database/collections"
        suffix = hashlib.sha256(model_id.encode()).hexdigest()[:16]
        try:
            response = self.client.post(
                self.root,
                json={
                    "name": "meetintel_segments_v1_" + suffix,
                    "metadata": {"hnsw:space": "cosine"},
                    "get_or_create": True,
                },
            )
            response.raise_for_status()
            self.collection = self.root + "/" + str(UUID(response.json()["id"]))
        except Exception:
            self.client.close()
            raise

    def heartbeat(self):
        response = self.client.get("/api/v2/heartbeat")
        response.raise_for_status()
        return response.json()

    def close(self):
        self.client.close()

    def upsert(self, workspace, docs):
        if docs:
            response = self.client.post(
                self.collection + "/upsert",
                json={
                    "ids": [d.id for d in docs],
                    "embeddings": [d.embedding for d in docs],
                    "documents": [d.text for d in docs],
                    "metadatas": [{"workspace": workspace, "version": d.version} for d in docs],
                },
            )
            response.raise_for_status()

    def search(self, workspace, versions, vector, limit):
        if not versions:
            return []
        response = self.client.post(
            self.collection + "/query",
            json={
                "query_embeddings": [vector],
                "n_results": limit,
                "where": {"$and": [{"workspace": workspace}, {"version": {"$in": list(versions)}}]},
                "include": ["distances"],
            },
        )
        response.raise_for_status()
        return response.json()["ids"][0]

    def delete(self, workspace, version):
        response = self.client.post(
            self.collection + "/delete",
            json={"where": {"$and": [{"workspace": workspace}, {"version": version}]}},
        )
        response.raise_for_status()


class Search:
    # The key includes every immutable segment ID and workspace. Results are
    # always hydrated from the caller's authorized SQL snapshot.
    _indexes = OrderedDict()
    _lock = threading.Lock()

    def __init__(self, encoder, reranker_name="", chroma=None):
        self.encoder = encoder
        self.reranker_name = reranker_name
        self.chroma = chroma

    def index(self, docs, workspace):
        fingerprint = hashlib.sha256("\n".join(d.id for d in docs).encode()).hexdigest()
        key = (workspace, self.encoder.name, fingerprint)
        with self._lock:
            if key in self._indexes:
                self._indexes.move_to_end(key)
                return self._indexes[key]
            matrix = np.asarray([d.embedding for d in docs], dtype=np.float32)
            norms = np.linalg.norm(matrix, axis=1, keepdims=True)
            matrix = matrix / np.maximum(norms, 1e-12)
            corpus = [tokens(d.text) or ["_empty_"] for d in docs]
            value = matrix, BM25Okapi(corpus)
            self._indexes[key] = value
            while len(self._indexes) > 2:
                self._indexes.popitem(last=False)
            return value

    @classmethod
    def clear_indexes(cls):
        with cls._lock:
            cls._indexes.clear()

    def search(self, query, docs, workspace="", mode="hybrid", limit=10):
        if not docs:
            return [], {"dense_ms": 0, "rerank_ms": 0, "degraded": False}
        by_id = {d.id: d for d in docs}
        start = time.perf_counter()
        vector = self.encoder.encode([query])[0]
        matrix, bm25 = self.index(docs, workspace)
        dense_values = matrix @ np.asarray(vector, dtype=np.float32)
        dense_scores = {d.id: float(dense_values[i]) for i, d in enumerate(docs)}
        dense = sorted(by_id, key=lambda k: (-dense_scores[k], k))[:50]
        degraded = False
        if self.chroma and mode != "bm25":
            try:
                found = self.chroma.search(workspace, {d.version for d in docs}, vector, min(50, len(docs)))
                dense = [k for k in found if k in by_id]
            except Exception:
                # The SQL copy remains authoritative and can serve exact search.
                degraded = True
        dense_ms = (time.perf_counter() - start) * 1000
        lexical_scores = bm25.get_scores(tokens(query))
        lexical = [
            docs[i].id
            for i in sorted(range(len(docs)), key=lambda i: (-lexical_scores[i], docs[i].id))
            if lexical_scores[i] > 0
        ]
        if mode == "dense":
            ranked = dense
        elif mode == "bm25":
            ranked = lexical
        else:
            ranked = rrf(dense[:50], lexical[:50])
        if mode == "diverse":
            selected = []
            while ranked and len(selected) < limit:

                def score(key):
                    similarity = max(
                        (cosine(by_id[key].embedding, by_id[s].embedding) for s in selected), default=0
                    )
                    return 1 / (ranked.index(key) + 1) - 0.35 * similarity

                best = max(ranked, key=score)
                selected.append(best)
                ranked.remove(best)
            ranked = selected
        rerank_ms = 0
        if mode == "rerank":
            candidates = ranked[:30]
            if self.reranker_name and candidates:
                begin = time.perf_counter()
                try:
                    scores = reranker(self.reranker_name).predict(
                        [(query, by_id[k].text) for k in candidates]
                    )
                    ranked = [k for _, k in sorted(zip(scores, candidates, strict=True), reverse=True)]
                except Exception:
                    degraded = True
                rerank_ms = (time.perf_counter() - begin) * 1000
            else:
                degraded = True
        hits = [{"document": by_id[k], "similarity": dense_scores[k]} for k in ranked[:limit]]
        return hits, {"dense_ms": dense_ms, "rerank_ms": rerank_ms, "degraded": degraded}


class CachedSearch:
    """Cache only ranked IDs. Rehydrate against the caller's current authorized documents."""

    def __init__(self, search, redis_url, scope):
        from redis import Redis

        self.inner, self.scope = search, scope
        self.reranker_name = search.reranker_name
        self.redis = Redis.from_url(redis_url, socket_connect_timeout=2, socket_timeout=2)

    def search(self, query, docs, workspace="", mode="hybrid", limit=10):
        versions = sorted({d.version for d in docs})
        key_data = [
            self.scope,
            workspace,
            versions,
            self.inner.encoder.name,
            self.reranker_name,
            query,
            mode,
            limit,
        ]
        key = "meetintel:search:" + hashlib.sha256(json.dumps(key_data).encode()).hexdigest()
        by_id = {d.id: d for d in docs}
        try:
            cached = self.redis.get(key)
            if cached:
                entries = json.loads(cached)
                if all(item[0] in by_id for item in entries):
                    return [{"document": by_id[i], "similarity": score} for i, score in entries], {
                        "dense_ms": 0,
                        "rerank_ms": 0,
                        "degraded": False,
                        "cache_hit": True,
                    }
        except Exception:
            pass
        hits, timing = self.inner.search(query, docs, workspace, mode, limit)
        timing["cache_hit"] = False
        if not timing["degraded"]:
            try:
                self.redis.setex(key, 60, json.dumps([(h["document"].id, h["similarity"]) for h in hits]))
            except Exception:
                pass
        return hits, timing


def compress(hits, max_tokens=700):
    """Keep whole source excerpts within budget; citations keep original text."""
    kept, used = [], 0
    for hit in hits:
        size = token_count(hit["document"].text)
        if used + size <= max_tokens:
            kept.append(hit)
            used += size
    return kept, used
