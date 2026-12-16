"""Local operator dashboard. Bind this Streamlit process to loopback only."""

import os

import requests
import streamlit as st

from meetintel.config import Settings
from meetintel.ops_metrics import histogram_quantile, parse_metrics, total

st.set_page_config(page_title="MeetIntel Operations", layout="wide")
st.title("MeetIntel operations")
st.caption("Local operator view · aggregate metrics only")
settings = Settings()
if not settings.metrics_token:
    st.warning("Configure MEETINTEL_METRICS_TOKEN before opening this dashboard.")
    st.stop()

api = os.getenv("MEETINTEL_API_URL", "http://127.0.0.1:8000").rstrip("/")
st.button("Refresh metrics")
try:
    response = requests.get(
        api + "/metrics", headers={"Authorization": "Bearer " + settings.metrics_token}, timeout=5
    )
    response.raise_for_status()
    samples = parse_metrics(response.text)
except (requests.RequestException, ValueError):
    st.error("Metrics are unavailable. Check the API address and operator token.")
    st.stop()

a, b, c = st.columns(3)
a.metric("Requests", int(total(samples, "meetintel_requests_total")))
b.metric("Authorization failures", int(total(samples, "meetintel_auth_failures_total")))
c.metric("Query failures", int(total(samples, "meetintel_query_failures_total")))

st.subheader("Job states")
st.dataframe(
    [
        {"state": labels.get("state"), "count": int(value)}
        for labels, value in samples.get("meetintel_jobs", [])
    ],
    hide_index=True,
)
st.subheader("Latency")
rows = []
for title, name in (
    ("HTTP request", "meetintel_request_seconds"),
    ("Query", "meetintel_query_seconds"),
    ("Retrieval", "meetintel_retrieval_seconds"),
    ("Reranking", "meetintel_rerank_seconds"),
    ("Provider", "meetintel_provider_seconds"),
):
    value = histogram_quantile(samples, name)
    rows.append({"stage": title, "estimated P95 ms": round(value * 1000, 2) if value is not None else None})
st.dataframe(rows, hide_index=True)
st.subheader("Execution counters")
st.dataframe(
    [
        {"metric": title, "count": int(total(samples, name))}
        for title, name in (
            ("Tool calls", "meetintel_tool_calls_total"),
            ("Corrective searches", "meetintel_corrections_total"),
            ("Verification failures", "meetintel_verification_failures_total"),
        )
    ]
    + [
        {"metric": "Cache hits", "count": int(total(samples, "meetintel_cache_requests_total", result="hit"))}
    ],
    hide_index=True,
)
