"""Run Chroma evaluations outside the repository's legacy dotenv directory."""

import argparse
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

REPO = Path(__file__).resolve().parent.parent


def require_clean_directory():
    if Path(".env").is_file():
        raise RuntimeError("Use python -m evaluation.isolated to keep Chroma away from the legacy .env.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("benchmark", choices=("baseline", "benchmark", "load"))
    args, extra = parser.parse_known_args()
    if args.benchmark == "baseline" and extra:
        parser.error("baseline does not accept additional arguments")
    for i, value in enumerate(extra[:-1]):
        if value == "--output":
            extra[i + 1] = str(Path(extra[i + 1]).resolve())
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("MEETINTEL_", "MISTRAL_", "SARVAM_", "CHROMA_", "OTEL_"))
    }
    env["PYTHONPATH"] = str(REPO) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["ANONYMIZED_TELEMETRY"] = "False"
    env["PYTHON_DOTENV_DISABLED"] = "1"
    with TemporaryDirectory(prefix="meetintel-evaluation-") as directory:
        result = subprocess.run(
            [sys.executable, "-m", "evaluation." + args.benchmark, *extra],
            cwd=directory,
            env=env,
            check=False,
        )
    raise SystemExit(result.returncode)


if __name__ == "__main__":
    main()
