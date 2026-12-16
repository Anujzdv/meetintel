from meetintel.agent import QueryAgent
from meetintel.retrieval import Document


def test_multiple_hops_reward_repeated_evidence():
    a, b, c = [
        Document(key, "meeting", "version", i, "Decision: " + key + " is approved.", [])
        for i, key in enumerate(("alpha", "beta", "gamma"))
    ]

    class Search:
        reranker_name = ""

        def __init__(self):
            self.calls = 0

        def search(self, *args, **kwargs):
            self.calls += 1
            ranked = [a, b] if self.calls == 1 else [b, c]
            return [{"document": d, "similarity": 0.9} for d in ranked], {
                "dense_ms": 1,
                "rerank_ms": 0,
                "degraded": False,
            }

    result = QueryAgent(Search()).run("Compare release decisions", [a, b, c], "workspace")
    assert result["citations"][0]["segment_id"] == "beta"
