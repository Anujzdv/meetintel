import json
import logging
from contextlib import contextmanager

import pytest
import requests
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from meetintel.api import create_app
from meetintel.config import Settings
from meetintel.db import Database
from meetintel.logging import JsonFormatter
from meetintel.ops_metrics import histogram_quantile, parse_metrics, total
from meetintel.retrieval import HashEncoder


def test_operator_metrics_aggregate_labels():
    samples = parse_metrics(
        "# TYPE latency histogram\n"
        'latency_bucket{method="GET",le="1"} 2\n'
        'latency_bucket{method="GET",le="+Inf"} 2\n'
        'latency_bucket{method="POST",le="1"} 1\n'
        'latency_bucket{method="POST",le="+Inf"} 2\n'
        "# TYPE calls counter\n"
        'calls_total{result="hit"} 3\n'
        'calls_total{result="miss"} 2\n'
    )
    assert histogram_quantile(samples, "latency", 0.5) == pytest.approx(2 / 3)
    assert total(samples, "calls_total", result="hit") == 3
    assert histogram_quantile(samples, "missing") is None


def test_json_log_includes_only_allowed_fields():
    record = logging.LogRecord("meetintel.api", logging.INFO, "", 0, "http.request", (), None)
    record.request_id = "request"
    record.password = "canary"
    event = json.loads(JsonFormatter().format(record))
    assert event["request_id"] == "request"
    assert "canary" not in json.dumps(event)


def test_operator_dashboard_renders_aggregate_metrics(monkeypatch):
    class Response:
        text = '# TYPE meetintel_requests counter\nmeetintel_requests_total{method="GET",status="200"} 4\n'

        def raise_for_status(self):
            pass

    monkeypatch.setenv("MEETINTEL_METRICS_TOKEN", "test-metrics-" * 5)
    monkeypatch.setattr(requests, "get", lambda *args, **kwargs: Response())
    app = AppTest.from_file("../meetintel_ops.py").run()
    assert not app.exception
    assert app.metric[0].value == "4"


@pytest.mark.parametrize(
    "endpoint", ["ftp://example.org", "https://user:pass@example.org", "https://example.org/?key=x"]
)
def test_trace_endpoint_rejects_credentials_and_invalid_urls(endpoint):
    with pytest.raises(RuntimeError):
        Settings(jwt_secret="test-secret-" * 5, otel_endpoint=endpoint).validate_api()


def test_request_tracing_omits_request_data(tmp_path, monkeypatch):
    seen = []

    class Provider:
        def shutdown(self):
            seen.append("shutdown")

    class Span:
        def set_attribute(self, key, value):
            seen.append((key, value))

    class Tracer:
        @contextmanager
        def start_as_current_span(self, name, **kwargs):
            seen.append((name, kwargs))
            yield Span()

    monkeypatch.setattr("meetintel.api.configure_telemetry", lambda _: (Provider(), Tracer()))
    settings = Settings(
        database_url="sqlite:///" + str(tmp_path / "db"),
        data_dir=tmp_path,
        jwt_secret="test-secret-" * 5,
        otel_endpoint="http://localhost:4318/v1/traces",
    )
    db = Database(settings.database_url)
    db.create()
    with TestClient(create_app(settings, db, HashEncoder())) as client:
        assert client.get("/health/live?private=canary").status_code == 200
    assert seen[0] == (
        "http.request",
        {
            "attributes": {"http.request.method": "GET"},
            "record_exception": False,
            "set_status_on_exception": False,
        },
    )
    assert ("http.response.status_code", 200) in seen
    assert seen[-1] == "shutdown"
    assert "canary" not in repr(seen)
