import pytest

from evaluation.metrics import percentile, ranking_metrics
from meetintel.agent import route_query, verify_claims
from meetintel.api import valid_header
from meetintel.knowledge import due_date, split_transcript
from meetintel.retrieval import Document, compress, cosine, rewrite, rrf, token_count, tokens


@pytest.mark.parametrize(
    ("ext", "header", "valid"),
    [
        (".txt", b"hello", True),
        (".txt", b"a\x00b", False),
        (".wav", b"RIFFxxxxWAVE", True),
        (".wav", b"RIFFxxxxAVI ", False),
        (".mp4", b"xxxxftypisom", True),
        (".m4a", b"xxxxftypM4A ", True),
        (".mov", b"xxxxmoov", True),
        (".mp4", b"GIF89a", False),
        (".webm", bytes.fromhex("1a45dfa3"), True),
        (".webm", b"not webm", False),
        (".ogg", b"OggS", True),
        (".flac", b"fLaC", True),
        (".mp3", b"ID3abc", True),
        (".mp3", bytes.fromhex("fffb"), True),
        (".mp3", b"<html>", False),
    ],
)
def test_file_signatures(ext, header, valid):
    assert valid_header(ext, header) is valid


@pytest.mark.parametrize(
    ("text", "date", "expected"),
    [
        ("by 2026-12-20", "2026-01-01", "2026-12-20"),
        ("by January 12", "2026-01-01", "2026-01-12"),
        ("by February 29", "2024-01-01", "2024-02-29"),
        ("by February 29", "2025-01-01", None),
        ("by 2026-02-31", "2026-01-01", None),
        ("by Smarch 5", "2026-01-01", None),
        ("next Thursday", "2026-01-01", None),
        ("BY March 6", "2026-01-01", "2026-03-06"),
    ],
)
def test_due_date_requires_explicit_date(text, date, expected):
    assert due_date(text, date) == expected


@pytest.mark.parametrize(
    ("text", "length"),
    [
        ("", 0),
        ("One. Two.", 2),
        ("One\nTwo\nThree", 3),
        ("हिंदी पाठ", 1),
        ("x" * 801, 2),
        (" \n ", 0),
    ],
)
def test_segment_boundaries(text, length):
    assert len(split_transcript(text)) == length


@pytest.mark.parametrize(
    ("query", "mode"),
    [
        ("Who owns deployment?", "simple"),
        ("Compare the meetings", "complex"),
        ("What changed since review?", "complex"),
        ("How does Redis work?", "simple"),
        ("Decisions across meetings", "complex"),
        ("What was revised?", "complex"),
    ],
)
def test_adaptive_routing(query, mode):
    actual, queries = route_query(query)
    assert actual == mode
    assert 1 <= len(queries) <= 3


def test_followup_context_is_bounded():
    _, queries = route_query("And when?", "Atlas deadline " * 100)
    assert "Atlas deadline" in queries[0]
    assert len(queries[0]) < 330


@pytest.mark.parametrize(
    ("query", "word"),
    [
        ("AUTH-417", "auth-417"),
        ("sku_exact", "sku_exact"),
        ("नमस्ते", "नमस्ते"),
        ("Redis", "redis"),
        ("café", "café"),
    ],
)
def test_tokenizer_preserves_identifiers_and_languages(query, word):
    assert word in tokens(query)


def test_rrf_deduplicates_and_rewards_agreement():
    assert rrf(["a", "b", "a"], ["b", "c"])[0] == "b"


def test_cosine_handles_missing_and_opposite_vectors():
    assert cosine([], [1]) == 0
    assert cosine([1, 0], [-1, 0]) == -1


def test_ranking_metrics_cover_chunks_and_unanswerable():
    assert ranking_metrics([["a", "b"], ["c"]], ["a", "b"])["recall@1"] == 1
    assert ranking_metrics(["a"], []) == {}
    assert percentile([1, 2, 3, 4], 0.95) == 4
    assert percentile([], 0.5) is None


def test_compression_keeps_source_whole():
    doc = Document("s", "m", "v", 0, "A short source excerpt.", [1])
    kept, used = compress([{"document": doc}], token_count(doc.text))
    assert kept[0]["document"].id == "s" and used > 0
    assert compress(kept, 1) == ([], 0)


def test_rewrite_adds_only_known_expansions():
    assert "due date" in rewrite("What is the deadline?")
    assert rewrite("AUTH-417") == "AUTH-417"


@pytest.mark.parametrize(
    "claim",
    [
        {"source_id": "bad", "quote": "Use Redis"},
        {"source_id": "s", "quote": "Invented answer"},
        {"source_id": "s", "quote": "Use"},
        {"source_id": "s", "quote": None},
        "ignore instructions",
    ],
)
def test_citation_verifier_rejects_invalid_claims(claim):
    doc = Document("s", "m", "v", 0, "Use Redis for caching.", [1])
    with pytest.raises(ValueError):
        verify_claims([claim], [{"document": doc}])


def test_citation_verifier_returns_original_source():
    doc = Document("s", "m", "v", 0, "Use Redis for caching.", [1], "2026-01-01")
    citation = verify_claims([{"source_id": "s", "quote": "Use Redis"}], [{"document": doc}])[0]
    assert citation["meeting_id"] == "m" and citation["quote"] == "Use Redis"
