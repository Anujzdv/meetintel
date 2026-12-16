"""Evaluate deterministic annotation extraction against independently labeled examples."""

import json
from pathlib import Path
from types import SimpleNamespace

from evaluation.baseline import environment
from meetintel.knowledge import annotations, due_date


def main():
    cases = json.loads(Path(__file__).with_name("structure_cases.json").read_text())
    segments = [SimpleNamespace(id=str(i), text=c["text"]) for i, c in enumerate(cases)]
    records = annotations(segments, "Review")
    actual = {(int(r["segment_id"]), r["kind"]): r for r in records}
    result = {}
    for kind in ("action", "decision", "blocker"):
        gold = {(i, kind) for i, c in enumerate(cases) if c["kind"] == kind}
        predicted = {key for key in actual if key[1] == kind}
        tp = len(gold & predicted)
        precision, recall = tp / max(1, len(predicted)), tp / max(1, len(gold))
        result[kind] = {
            "gold": len(gold),
            "predicted": len(predicted),
            "precision": precision,
            "recall": recall,
            "f1": 2 * precision * recall / max(1e-12, precision + recall),
        }
    actions = [(i, c) for i, c in enumerate(cases) if c["kind"] == "action"]
    result["action_fields"] = {
        "samples": len(actions),
        "owner_accuracy": sum(actual.get((i, "action"), {}).get("owner") == c["owner"] for i, c in actions)
        / len(actions),
        "due_date_accuracy": sum(due_date(c["text"], "2026-04-01") == c["due"] for _, c in actions)
        / len(actions),
    }
    report = {
        "environment": environment(),
        "samples": len(cases),
        "metrics": result,
        "configuration": "Explicit prefixed annotations; no model calls. Free-form extraction is not evaluated.",
        "reproduce": "python -m evaluation.structure",
    }
    Path("evaluation/reports/structure_metrics.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
