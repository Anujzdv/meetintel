"""Measure the original LangChain/Chroma dense pipeline without calling an LLM.

The old app indexed one meeting at a time. For a comparable cross-meeting
benchmark, concatenate the synthetic corpus before invoking its unchanged
index builder. Map returned chunks to overlapping stable source segments.
"""

import json
import os
import platform
import subprocess
from statistics import mean

from evaluation.dataset import load_dataset
from evaluation.isolated import REPO, require_clean_directory
from evaluation.metrics import evaluate
from meetintel.retrieval import token_count


def environment():
    info = {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "logical_cpus": os.cpu_count(),
        "git_commit": subprocess.check_output(
            ["git", "-C", str(REPO), "rev-parse", "HEAD"], text=True
        ).strip(),
    }
    if platform.system() == "Darwin":
        for field, key in (("cpu_model", "machdep.cpu.brand_string"), ("ram_bytes", "hw.memsize")):
            result = subprocess.run(["sysctl", "-n", key], capture_output=True, text=True, check=False)
            info[field] = result.stdout.strip() if result.returncode == 0 else "unavailable"
        if str(info["ram_bytes"]).isdigit():
            info["ram_bytes"] = int(info["ram_bytes"])
    elif hasattr(os, "sysconf"):
        try:
            info["ram_bytes"] = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
        except (ValueError, OSError):
            info["ram_bytes"] = "unavailable"
    return info


def main():
    require_clean_directory()
    from langchain_text_splitters import RecursiveCharacterTextSplitter

    from core.vector_store import build_vector_store

    segments, questions = load_dataset()
    transcript = "\n".join(s.text for s in segments)
    offsets = []
    pos = 0
    for segment in segments:
        offsets.append((pos, pos + len(segment.text), segment.id))
        pos += len(segment.text) + 1
    splitter = RecursiveCharacterTextSplitter(chunk_size=500, chunk_overlap=50, add_start_index=True)
    chunks = splitter.create_documents([transcript])
    mapping = {}
    for i, chunk in enumerate(chunks):
        start = chunk.metadata["start_index"]
        end = start + len(chunk.page_content)
        mapping[i] = [sid for a, b, sid in offsets if a < end and b > start]
    store = build_vector_store(transcript)

    def search(query):
        docs = store.similarity_search(query, k=10)
        return [mapping[doc.metadata["chunk_index"]] for doc in docs]

    # Warm model and index before timing.
    search("warm up")
    _, metrics = evaluate([q for q in questions if q.split == "heldout"], search)
    context = [
        sum(token_count(d.page_content) for d in store.similarity_search(q.text, k=4))
        for q in questions
        if q.split == "heldout"
    ]
    report = {
        "environment": environment(),
        "baseline_source_commit": "8ff7cdb1990724837b3b0fb3bbbdc6ebabca7969",
        "configuration": {
            "model": "all-MiniLM-L6-v2",
            "chunk_size_chars": 500,
            "overlap_chars": 50,
            "retrieval": "original Chroma dense, top 10 chunks",
            "mapping": "recall counts unique source segments covered by top K chunks; precision and rank use binary chunk relevance",
            "scope": "heldout projects G–J; synthetic corpus concatenated",
        },
        "retrieval": metrics,
        "generation": "NOT MEASURED: no provider calls",
        "context_tokens": {"mean_estimated_top_4": mean(context), "queries": len(context)},
        "reproduce": "python -m evaluation.isolated baseline",
    }
    path = REPO / "evaluation/reports/baseline.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
