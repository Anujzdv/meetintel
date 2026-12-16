"""Held-out retrieval ablations and extractive agent checks. No paid API calls."""

import argparse
import csv
import hashlib
import json
import platform
import resource
import statistics
import time
from importlib.metadata import version
from pathlib import Path

from evaluation.baseline import environment
from evaluation.dataset import ROOT, load_dataset
from evaluation.isolated import require_clean_directory
from evaluation.metrics import evaluate, percentile
from meetintel.agent import QueryAgent, route_query
from meetintel.config import DEFAULT_EMBEDDING, DEFAULT_RERANKER
from meetintel.retrieval import Document, Encoder, Search, compress, rewrite, rrf, token_count

MULTILINGUAL = DEFAULT_EMBEDDING
RERANKER = DEFAULT_RERANKER


def model_revision(name):
    from huggingface_hub import snapshot_download

    try:
        repo, _, revision = name.partition("@")
        return Path(snapshot_download(repo, revision=revision or None, local_files_only=True)).name
    except Exception:
        return "local revision unavailable"


def write_csv(path, rows):
    fields = sorted({k for row in rows for k in row})
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def make_docs(segments, encoder):
    vectors = encoder.encode([s.text for s in segments])
    return [
        Document(s.id, s.meeting, s.meeting, i, s.text, v, s.date)
        for i, (s, v) in enumerate(zip(segments, vectors, strict=True))
    ]


def strategy(search, docs, mode, timings=None):
    def retrieve(query, selected_mode, limit):
        hits, timing = search.search(query, docs, "evaluation", selected_mode, limit)
        if timing["degraded"]:
            raise RuntimeError(f"{selected_mode} degraded; benchmark cannot label fallback results")
        if timings is not None:
            timings.append(timing)
        return hits

    def run(query):
        if mode == "multi_query":
            _, queries = route_query(query)
            queries = list(dict.fromkeys([*queries, rewrite(query)]))[:3]
            ranks = []
            for q in queries:
                hits = retrieve(q, "hybrid", 10)
                ranks.append([h["document"].id for h in hits])
            return rrf(*ranks)[:10]
        if mode == "parent_child":
            hits = retrieve(query, "hybrid", 20)
            parents = []
            for h in hits:
                d = h["document"]
                ids = [x.id for x in docs if x.meeting == d.meeting and abs(x.position - d.position) <= 1]
                if ids not in parents:
                    parents.append(ids)
            return parents[:10]
        if mode == "corrective":
            hits = retrieve(query, "hybrid", 10)
            ids = [h["document"].id for h in hits]
            if not hits or hits[0]["similarity"] < 0.30:
                extra = retrieve(rewrite(query), "hybrid", 10)
                ids = rrf(ids, [h["document"].id for h in extra])[:10]
            return ids
        hits = retrieve(query, mode, 10)
        return [h["document"].id for h in hits]

    return run


def ann_check(docs, encoder, questions):
    """Measure approximate index recall against exact cosine, separately from relevance."""
    import chromadb
    import numpy as np

    client = chromadb.EphemeralClient()
    collection = client.create_collection(
        "meetintel_eval_ann", embedding_function=None, metadata={"hnsw:space": "cosine"}
    )
    try:
        collection.add(ids=[d.id for d in docs], embeddings=[d.embedding for d in docs])
        matrix = np.asarray([d.embedding for d in docs], dtype=np.float32)
        scores = []
        for q in questions[:20]:
            vec = encoder.encode([q.text])[0]
            exact = {docs[i].id for i in np.argsort(matrix @ np.asarray(vec))[-10:]}
            found = set(collection.query(query_embeddings=[vec], n_results=10)["ids"][0])
            scores.append(len(found & exact) / len(exact))
        return {"ann_recall@10": statistics.mean(scores), "queries": len(scores), "index_size": len(docs)}
    finally:
        client.delete_collection("meetintel_eval_ann")


def agent_evaluation(search, docs, questions, adaptive=True):
    agent = QueryAgent(search)
    by_id = {d.id: d for d in docs}
    rows = []
    for q in questions:
        start = time.perf_counter()
        result = agent.run(q.text, docs, "evaluation", adaptive=adaptive)
        elapsed = (time.perf_counter() - start) * 1000
        citations = result["citations"]
        relevant = set(q.evidence)
        supported = sum(c["segment_id"] in relevant for c in citations)
        expected_complex = q.kind in {"cross", "multi", "conflict"}
        rows.append(
            {
                "id": q.id,
                "kind": q.kind,
                "answerable": bool(relevant),
                "abstained": not citations,
                "citations": len(citations),
                "relevant_citations": supported,
                "verbatim_citations": sum(
                    c["segment_id"] in by_id and c["quote"] in by_id[c["segment_id"]].text for c in citations
                ),
                "task_success": ({c["segment_id"] for c in citations} == relevant),
                "correction_used": any(t["stage"] == "correct" for t in result["trace"]),
                "route_correct": (result["mode"] == "complex") == expected_complex,
                "tool_calls": result["tool_calls"],
                "model_calls": result["model_calls"],
                "context_tokens": result["context_tokens"],
                "full_tokens": result["full_tokens"],
                "latency_ms": elapsed,
            }
        )
    total_citations = sum(r["citations"] for r in rows)
    true_abstain = sum(r["abstained"] and not r["answerable"] for r in rows)
    predicted_abstain = sum(r["abstained"] for r in rows)
    unanswerable = sum(not r["answerable"] for r in rows)
    return rows, {
        "queries": len(rows),
        "citation_relevance_precision": sum(r["relevant_citations"] for r in rows) / max(1, total_citations),
        "verbatim_support_rate": sum(r["verbatim_citations"] for r in rows) / total_citations
        if total_citations
        else None,
        "abstention_precision": true_abstain / max(1, predicted_abstain),
        "abstention_recall": true_abstain / max(1, unanswerable),
        "abstention_accuracy": sum(r["abstained"] == (not r["answerable"]) for r in rows) / len(rows),
        "route_accuracy_by_category": statistics.mean(r["route_correct"] for r in rows),
        "strict_evidence_task_success": statistics.mean(r["task_success"] for r in rows),
        "correction_frequency": statistics.mean(r["correction_used"] for r in rows),
        "mean_tool_calls": statistics.mean(r["tool_calls"] for r in rows),
        "mean_model_calls": statistics.mean(r["model_calls"] for r in rows),
        "latency_p95_ms": percentile([r["latency_ms"] for r in rows], 0.95),
        "answer_correctness": "NOT MEASURED: no independent answer labels or live judge",
        "semantic_faithfulness": "NOT MEASURED: exact quotes are checked, not semantic entailment",
    }


def main():
    require_clean_directory()
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default=MULTILINGUAL)
    parser.add_argument("--reranker", default=RERANKER)
    parser.add_argument("--output", default=str(ROOT / "reports"))
    args = parser.parse_args()
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    segments, all_questions = load_dataset()
    questions = [q for q in all_questions if q.split == "heldout"]
    encoder = Encoder(args.model)
    docs = make_docs(segments, encoder)
    search = Search(encoder, args.reranker)
    search.search("warm up", docs, "evaluation", "hybrid")
    results = []
    by_id = {d.id: d for d in docs}
    for mode in ("dense", "bm25", "hybrid", "rerank", "diverse", "multi_query", "parent_child", "corrective"):
        timing_rows, context_sizes = [], []

        def run(query, mode=mode, timing_rows=timing_rows, context_sizes=context_sizes):
            timings = []
            ranked = strategy(search, docs, mode, timings)(query)
            ids = {sid for chunk in ranked[:5] for sid in (chunk if isinstance(chunk, list) else [chunk])}
            context_sizes.append(sum(token_count(by_id[sid].text) for sid in ids))
            timing_rows.append(sum(t["rerank_ms"] for t in timings))
            return ranked

        _, metrics = evaluate(questions, run)
        results.append(
            {
                "strategy": mode,
                **metrics,
                "rerank_p50_ms": percentile(timing_rows, 0.5),
                "rerank_p95_ms": percentile(timing_rows, 0.95),
                "mean_top5_context_tokens": statistics.mean(context_sizes),
            }
        )
        print(mode, "recall@5", round(metrics["recall@5"], 4), flush=True)
    agent_rows, agent = agent_evaluation(search, docs, questions)
    _, always_advanced = agent_evaluation(search, docs, questions, adaptive=False)
    # Compare fixed context limits on identical retrieved candidates.
    reductions, losses = [], []
    for q in questions:
        hits, _ = search.search(q.text, docs, "evaluation", "hybrid", 8)
        _, used = compress(hits, 80)
        full = sum(token_count(h["document"].text) for h in hits)
        reductions.append(1 - used / max(1, full))
        if q.evidence:
            original = {h["document"].id for h in hits} & set(q.evidence)
            kept, _ = compress(hits, 80)
            after = {h["document"].id for h in kept} & set(q.evidence)
            losses.append((len(original) - len(after)) / len(q.evidence))
    metadata = {
        "environment": {
            **environment(),
            "processor": platform.processor(),
            "peak_rss_native": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        },
        "models": {
            "embedding": args.model,
            "reranker": args.reranker,
            "embedding_revision": model_revision(args.model),
            "reranker_revision": model_revision(args.reranker),
            "sentence_transformers": version("sentence-transformers"),
            "chromadb": version("chromadb"),
        },
        "dataset": {
            "total": len(all_questions),
            "heldout": len(questions),
            "segments": len(docs),
            "sha256": hashlib.sha256(
                (ROOT / "corpus.txt").read_bytes() + (ROOT / "questions.txt").read_bytes()
            ).hexdigest(),
        },
        "configuration": {
            "unit": "one source segment; parent_child expands to adjacent segments",
            "split": "projects A–F dev, G–J heldout",
            "retrieval_k": 10,
            "latency": "warm in-process, excludes generation; reranker included where used",
            "token_count": "Unicode word/punctuation estimate, not provider billing tokens",
        },
        "ann": ann_check(docs, encoder, questions),
        "context_experiment": {
            "budget": 80,
            "mean_reduction": statistics.mean(reductions),
            "mean_recall_loss": statistics.mean(losses),
        },
        "agent": agent,
        "always_advanced_agent": always_advanced,
        "reproduce": "python -m evaluation.isolated benchmark",
        "limitations": [
            "Synthetic English source meetings; multilingual questions are limited.",
            "Extractive quotes do not establish semantic answer correctness.",
            "No provider calls or live transcription. Parent chunks contain more source text.",
            "Cross encoder and rewriting costs depend on hardware.",
        ],
    }
    (out / "benchmark.json").write_text(json.dumps(metadata, indent=2, ensure_ascii=False) + "\n")
    write_csv(out / "retrieval_metrics.csv", results)
    write_csv(out / "ablation_study.csv", results)
    write_csv(out / "agent_metrics.csv", agent_rows)
    write_csv(out / "generation_metrics.csv", [{"metric": k, "value": v} for k, v in agent.items()])
    print(json.dumps(metadata, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
