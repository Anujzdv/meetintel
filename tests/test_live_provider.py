"""Opt-in test. Running it sends a synthetic request to Mistral and may incur cost."""

import os

import pytest

from meetintel.agent import mistral_claims, verify_claims
from meetintel.config import Settings
from meetintel.retrieval import Document


@pytest.mark.skipif(
    os.getenv("MEETINTEL_RUN_LIVE_PROVIDER") != "1",
    reason="Live provider calls require explicit opt-in",
)
def test_mistral_returns_verifiable_synthetic_evidence():
    key = Settings().mistral_key
    assert key, "Set MISTRAL_API_KEY for the opt-in provider test"
    doc = Document("segment", "meeting", "version", 0, "Decision: Launch on Thursday.", [], "2026-01-01")
    hits = [{"document": doc}]
    claims, _ = mistral_claims(key, "When is the launch?", hits)
    assert verify_claims(claims, hits)
