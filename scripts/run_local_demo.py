"""Launch a disposable, loopback-only MeetIntel workspace using the real backend.

Run from a Python environment with requirements-platform.txt installed.
The first run downloads the local embedding model. Audio also needs FFmpeg and Whisper.
"""

import argparse
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
MEETINGS = (
    (
        "Release planning",
        "2026-06-01",
        "Decision: Launch the dashboard to a pilot group on 2026-06-04.\n"
        "Action: Mira will confirm the pilot list by 2026-06-03.\n"
        "Blocker: Monitoring alerts are missing.",
    ),
    (
        "Release review",
        "2026-06-05",
        "Decision: Keep the dashboard rollout limited to the pilot group until monitoring is ready.\n"
        "Action: Dev will configure monitoring alerts by 2026-06-09.\n"
        "Blocker: Monitoring alerts are still missing.",
    ),
    (
        "Pilot retrospective",
        "2026-06-12",
        "Decision: Expand the dashboard rollout to all teams after the pilot passed stability checks.\n"
        "Action: Mira will publish the rollout notes by 2026-06-15.\n"
        "Update: Monitoring alerts are active.",
    ),
)


def check_port(port):
    with socket.socket() as sock:
        try:
            sock.bind(("127.0.0.1", port))
        except OSError as error:
            raise RuntimeError(f"Port {port} is unavailable. Choose another port.") from error


def wait_ready(url, processes, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if any(process.poll() is not None for process in processes):
            raise RuntimeError("A service exited before becoming ready.")
        try:
            if requests.get(url, timeout=2).ok:
                return
        except requests.RequestException:
            pass
        time.sleep(0.5)
    raise RuntimeError(f"Timed out waiting for {url}.")


def seed(api, email, password, audio, processes):
    session = requests.Session()
    response = session.post(
        api + "/auth/register",
        json={"email": email, "password": password, "workspace": "Release workspace"},
        timeout=15,
    )
    response.raise_for_status()
    account = response.json()
    base = api + "/workspaces/" + account["workspace_id"]
    headers = {"Authorization": "Bearer " + account["access_token"]}
    ids = []
    for title, date, content in MEETINGS:
        response = session.post(
            base + "/meetings",
            headers=headers,
            data={"title": title, "meeting_date": date, "language": "english"},
            files={"file": ("meeting.txt", content.encode(), "text/plain")},
            timeout=30,
        )
        response.raise_for_status()
        ids.append(response.json()["meeting"]["id"])
    if audio:
        with audio.open("rb") as recording:
            response = session.post(
                base + "/meetings",
                headers=headers,
                data={"title": "English audio check", "meeting_date": "2026-06-13", "language": "english"},
                files={"file": (audio.name, recording, "application/octet-stream")},
                timeout=60,
            )
        response.raise_for_status()
        ids.append(response.json()["meeting"]["id"])

    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        if any(process.poll() is not None for process in processes):
            raise RuntimeError("A service exited during processing.")
        statuses = []
        for meeting_id in ids:
            response = session.get(base + "/meetings/" + meeting_id, headers=headers, timeout=15)
            response.raise_for_status()
            statuses.append(response.json()["status"])
        if "FAILED" in statuses:
            raise RuntimeError("A meeting failed to process. Inspect the worker log.")
        if all(status == "READY" for status in statuses):
            break
        time.sleep(2)
    else:
        raise RuntimeError("Timed out waiting for meeting processing.")

    response = session.get(base + "/intelligence", headers=headers, timeout=15)
    response.raise_for_status()
    records = response.json()
    if len(records["decisions"]) < 3 or len(records["actions"]) < 3:
        raise RuntimeError("Expected decision and action records were not found.")
    response = session.post(
        base + "/query",
        headers=headers,
        json={"question": "What changed about the dashboard rollout decision?"},
        timeout=120,
    )
    response.raise_for_status()
    result = response.json()
    if not result["citations"]:
        raise RuntimeError("The sample query returned no citations.")
    if audio:
        response = session.get(base + "/meetings/" + ids[-1], headers=headers, timeout=15)
        response.raise_for_status()
        if not response.json()["segments"]:
            raise RuntimeError("The audio recording produced no transcript segments.")
    print(
        f"Verified {len(ids)} published meetings, {len(records['decisions'])} decisions, "
        f"{len(records['actions'])} actions and {len(result['citations'])} cited excerpts.",
        flush=True,
    )


def stop(processes):
    for process in reversed(processes):
        if process.poll() is None:
            process.terminate()
    for process in reversed(processes):
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-port", type=int, default=18000)
    parser.add_argument("--ui-port", type=int, default=18501)
    parser.add_argument("--verify-only", action="store_true", help="Verify the backend and exit")
    parser.add_argument("--audio", type=Path, help="Optional local English recording to transcribe")
    args = parser.parse_args()
    if args.audio and not args.audio.is_file():
        parser.error("--audio must point to an existing file")
    if args.api_port == args.ui_port and not args.verify_only:
        parser.error("API and UI ports must differ")
    check_port(args.api_port)
    if not args.verify_only:
        check_port(args.ui_port)

    with tempfile.TemporaryDirectory(prefix="meetintel-demo-") as directory:
        root = Path(directory)
        env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("MEETINTEL_", "MISTRAL_", "SARVAM_", "CHROMA_", "OTEL_"))
        }
        api = f"http://127.0.0.1:{args.api_port}"
        env.update(
            {
                "PYTHONPATH": str(ROOT) + os.pathsep + env.get("PYTHONPATH", ""),
                "PYTHON_DOTENV_DISABLED": "1",
                "MEETINTEL_DATABASE_URL": "sqlite:///" + str(root / "demo.db"),
                "MEETINTEL_DATA_DIR": str(root / "files"),
                "MEETINTEL_JWT_SECRET": secrets.token_urlsafe(48),
                "MEETINTEL_METRICS_TOKEN": secrets.token_urlsafe(48),
                "MEETINTEL_REDIS_URL": "",
                "MEETINTEL_CHROMA_HOST": "",
                "MEETINTEL_OTEL_ENDPOINT": "",
                "MEETINTEL_EXTRACT_WITH_MODEL": "0",
                "MEETINTEL_API_URL": api,
                "MISTRAL_API_KEY": "",
                "SARVAM_API_KEY": "",
                "ANONYMIZED_TELEMETRY": "False",
                "STREAMLIT_BROWSER_GATHER_USAGE_STATS": "false",
            }
        )
        processes = []
        with (root / "services.log").open("w+") as log:

            def start(*command):
                process = subprocess.Popen(
                    [sys.executable, *command], cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT
                )
                processes.append(process)

            try:
                subprocess.run(
                    [
                        sys.executable,
                        "-c",
                        "from meetintel.config import Settings; "
                        "from meetintel.db import Database; s=Settings(); Database(s.database_url).create()",
                    ],
                    cwd=root,
                    env=env,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    check=True,
                )
                start(
                    "-m",
                    "uvicorn",
                    "meetintel.api:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(args.api_port),
                    "--no-access-log",
                )
                start("-m", "meetintel.worker")
                wait_ready(api + "/health/ready", processes)
                email = "demo@example.org"
                password = secrets.token_urlsafe(24)
                seed(api, email, password, args.audio.resolve() if args.audio else None, processes)
                if args.verify_only:
                    return
                start(
                    "-m",
                    "streamlit",
                    "run",
                    str(ROOT / "meetintel_ui.py"),
                    "--server.address=127.0.0.1",
                    f"--server.port={args.ui_port}",
                    "--server.headless=true",
                )
                ui = f"http://127.0.0.1:{args.ui_port}"
                wait_ready(ui + "/_stcore/health", processes)
                print(
                    f"\nOpen {ui}\nEmail: {email}\nPassword: {password}\n"
                    "Select Sign in. Use Ctrl+C to stop and remove this temporary workspace.",
                    flush=True,
                )
                while all(process.poll() is None for process in processes):
                    time.sleep(1)
                raise RuntimeError("A demo service exited.")
            except KeyboardInterrupt:
                print("\nStopping the demo.")
            except Exception:
                log.flush()
                log.seek(0)
                print("Service log tail:\n" + log.read()[-3000:], file=sys.stderr)
                raise
            finally:
                stop(processes)


if __name__ == "__main__":
    main()
