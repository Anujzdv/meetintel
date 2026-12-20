"""Exercise a running local MeetIntel stack using synthetic data only.

Creates two test accounts and deletes the uploaded meeting. Use a disposable DB.
"""

import argparse
import json
import time
import uuid
from pathlib import Path

import requests

from evaluation.baseline import environment

TRANSCRIPT = """Decision: Deploy the dashboard to the pilot group on Thursday.
Action: Maya will confirm the pilot list by 2026-01-07.
Action: Jon will finish monitoring alerts by 2026-01-08.
Blocker: The release needs the monitoring dashboard.
"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--output", default="evaluation/reports/deployment_checks.json")
    args = parser.parse_args()
    api = args.api.rstrip("/")
    session = requests.Session()
    checks = {}

    def check(name, condition):
        checks[name] = bool(condition)
        if not condition:
            raise RuntimeError("Check failed: " + name)

    def register():
        response = session.post(
            api + "/auth/register",
            json={
                "email": f"smoke-{uuid.uuid4().hex}@example.org",
                "password": uuid.uuid4().hex,
                "workspace": "Synthetic smoke workspace",
            },
            timeout=15,
        )
        check("registration", response.status_code == 201)
        data = response.json()
        return data["workspace_id"], {"Authorization": "Bearer " + data["access_token"]}

    check("readiness", session.get(api + "/health/ready", timeout=15).ok)
    workspace, auth = register()
    _, other_auth = register()
    base = api + "/workspaces/" + workspace
    response = session.post(
        base + "/meetings",
        headers=auth,
        data={"title": "Synthetic release", "meeting_date": "2026-01-01", "language": "english"},
        files={"file": ("synthetic.txt", TRANSCRIPT.encode(), "text/plain")},
        timeout=30,
    )
    check("upload", response.status_code == 201)
    meeting = response.json()["meeting"]["id"]
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        response = session.get(base + "/meetings/" + meeting, headers=auth, timeout=15)
        response.raise_for_status()
        status = response.json()["status"]
        if status == "READY":
            break
        if status == "FAILED":
            raise RuntimeError("Ingestion failed; inspect the local worker job")
        time.sleep(1)
    check("worker_published", status == "READY")
    intelligence = session.get(base + "/intelligence", headers=auth, timeout=15)
    intelligence.raise_for_status()
    records = intelligence.json()
    check("decision_extracted", len(records["decisions"]) == 1)
    check(
        "action_extracted",
        any(a["owner"] == "Maya" and a["due_date"] == "2026-01-07" for a in records["actions"]),
    )
    response = session.post(
        base + "/query",
        headers=auth,
        json={"question": "Compare the deployment decision and who owns the next steps."},
        timeout=120,
    )
    check("query", response.status_code == 200)
    result = response.json()
    check("citations", bool(result["citations"]))
    check("execution_trace", bool(result["trace"]))
    response = session.get(base + "/meetings/" + meeting, headers=other_auth, timeout=15)
    check("tenant_isolation", response.status_code in (403, 404))
    response = session.delete(base + "/meetings/" + meeting, headers=auth, timeout=15)
    check("delete_queued", response.ok)
    job = base + "/jobs/" + response.json()["job_id"]
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        response = session.get(job, headers=auth, timeout=15)
        if response.status_code == 404:
            break
        response.raise_for_status()
        if response.json()["state"] == "failed":
            raise RuntimeError("Worker could not delete the meeting")
        time.sleep(1)
    check("worker_deleted", response.status_code == 404)
    report = {
        "environment": environment(),
        "checks": checks,
        "configuration": "HTTP API and worker with the configured embedding model and data services. "
        "Synthetic text, extractive query; no speech or generation provider.",
        "reproduce": "python -m evaluation.smoke --api http://127.0.0.1:8000",
        "limitations": "Creates test accounts. Does not verify live providers or production deployment.",
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(checks, indent=2))


if __name__ == "__main__":
    main()
