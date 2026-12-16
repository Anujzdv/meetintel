"""Verify optional OTLP export against a loopback receiver; no external service."""

import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from fastapi.testclient import TestClient
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

from evaluation.baseline import environment
from meetintel.api import create_app
from meetintel.config import Settings
from meetintel.db import Database
from meetintel.retrieval import HashEncoder


def main():
    received = []

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_):
            pass

    server = HTTPServer(("127.0.0.1", 0), Receiver)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with TemporaryDirectory() as folder:
            settings = Settings(
                database_url="sqlite:///" + str(Path(folder) / "db"),
                data_dir=Path(folder),
                jwt_secret="synthetic-secret-" * 4,
                otel_endpoint=f"http://127.0.0.1:{server.server_port}/v1/traces",
            )
            db = Database(settings.database_url)
            db.create()
            with TestClient(create_app(settings, db, HashEncoder())) as client:
                assert client.get("/health/live?private=canary").status_code == 200
        spans = [
            span
            for body in received
            for resource in ExportTraceServiceRequest.FromString(body).resource_spans
            for scope in resource.scope_spans
            for span in scope.spans
        ]
        assert len(spans) == 1 and spans[0].name == "http.request"
        assert all(b"canary" not in body for body in received)
        report = {
            "environment": environment(),
            "spans": len(spans),
            "query_data_exported": False,
            "configuration": "OTLP HTTP to a loopback receiver, one synthetic health request.",
            "reproduce": "python -m evaluation.otel_smoke",
        }
        Path("evaluation/reports/otel_checks.json").write_text(json.dumps(report, indent=2) + "\n")
        print("OTLP HTTP export passed")
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


if __name__ == "__main__":
    main()
