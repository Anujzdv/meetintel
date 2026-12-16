"""Summarize pytest JUnit and coverage JSON without counting cases twice."""

import json
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path

from evaluation.baseline import environment

ROOT = Path("evaluation/reports")
END_TO_END = {
    "test_upload_lifecycle_and_atomic_visibility",
    "test_duplicate_is_scoped_to_workspace",
    "test_cancel_revokes_worker_lease",
    "test_interrupted_worker_lease_is_reclaimed",
    "test_index_failure_never_publishes_partial_evidence",
    "test_query_citations_resolve_to_original_segment",
    "test_query_filters_meetings_and_persists_followup",
    "test_action_history_tracks_manual_status_and_deadline",
    "test_link_decision_revisions_across_meetings",
    "test_deletion_hides_evidence_and_cleans_source_and_conversations",
}


def category(case):
    module, name = case.attrib["classname"], case.attrib["name"].split("[")[0]
    if module.endswith("test_live_provider"):
        return "live_provider"
    if module.endswith("test_security"):
        return "security"
    if module.endswith("test_workflows") and name in END_TO_END:
        return "end_to_end_in_process"
    if module.endswith("test_units") or (
        module.endswith("test_reliability") and name != "test_metrics_do_not_accept_workspace_credentials"
    ):
        return "unit"
    return "integration"


def main():
    counts = Counter()
    groups = defaultdict(Counter)
    for case in ET.parse(ROOT / "junit.xml").iter("testcase"):
        result = next(
            (
                name
                for tag, name in (("error", "error"), ("failure", "failed"), ("skipped", "skipped"))
                if case.find(tag) is not None
            ),
            "passed",
        )
        counts[result] += 1
        groups[category(case)][result] += 1
    totals = json.loads((ROOT / "coverage.json").read_text())["totals"]
    report = {
        "environment": environment(),
        "collected": sum(counts.values()),
        "results": dict(counts),
        "categories": {k: {"collected": sum(v.values()), **v} for k, v in sorted(groups.items())},
        "coverage": totals,
        "configuration": "pytest on meetintel; line and branch coverage. Categories are exclusive; "
        "end-to-end cases use the in-process API and worker with test encoders. "
        "A separate local HTTP smoke test exercises real services.",
        "reproduce": "python -m pytest tests --cov=meetintel --cov-branch "
        "--cov-report=json:evaluation/reports/coverage.json --junitxml=evaluation/reports/junit.xml "
        "&& python -m evaluation.test_report",
    }
    (ROOT / "test_summary.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"collected": report["collected"], "results": report["results"]}, indent=2))


if __name__ == "__main__":
    main()
