import math
import statistics
import time


def ranking_metrics(ranked, relevant):
    """Binary relevance over unique stable segment IDs; undefined for unanswerable queries."""
    if not relevant:
        return {}
    relevant = set(relevant)
    # A legacy chunk may overlap several source segments. A new index item
    # normally represents one segment. Score ranks as returned by each system.
    ranked = [set(x) if not isinstance(x, str) else {x} for x in ranked]
    result = {}
    # A source segment contributes gain once, even when adjacent parent chunks overlap.
    seen, gains = set(), []
    for chunk in ranked:
        new = (chunk & relevant) - seen
        gains.append(bool(new))
        seen.update(chunk & relevant)
    for k in (1, 3, 5, 10):
        found = set().union(*ranked[:k]) & relevant if ranked[:k] else set()
        result[f"recall@{k}"] = len(found) / len(relevant)
        result[f"precision@{k}"] = sum(gains[:k]) / k
    first = next((i for i, gain in enumerate(gains[:10], 1) if gain), None)
    result["mrr@10"] = 1 / first if first else 0
    dcg = sum(gain / math.log2(i + 1) for i, gain in enumerate(gains[:10], 1))
    ideal = sum(1 / math.log2(i + 1) for i in range(1, min(10, len(relevant)) + 1))
    result["ndcg@10"] = dcg / ideal
    return result


def percentile(values, p):
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(p * len(ordered)) - 1)]


def evaluate(questions, search):
    rows = []
    for q in questions:
        start = time.perf_counter()
        ranked = search(q.text)
        ms = (time.perf_counter() - start) * 1000
        rows.append({"id": q.id, "kind": q.kind, "latency_ms": ms, **ranking_metrics(ranked, q.evidence)})
    keys = sorted({k for row in rows for k in row} - {"id", "kind", "latency_ms"})
    latencies = [r["latency_ms"] for r in rows]
    return rows, {
        "queries": len(rows),
        "answerable": sum("recall@5" in r for r in rows),
        **{k: statistics.mean(r[k] for r in rows if k in r) for k in keys},
        "latency_p50_ms": percentile(latencies, 0.5),
        "latency_p95_ms": percentile(latencies, 0.95),
    }
