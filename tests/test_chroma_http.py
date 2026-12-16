import json
from uuid import uuid4

import httpx

from meetintel.retrieval import ChromaIndex, Document


def test_chroma_http_scopes_queries_and_versions(monkeypatch):
    collection_id = str(uuid4())
    calls = []

    def respond(request):
        body = json.loads(request.content) if request.content else {}
        calls.append((request.url.path, body))
        if request.url.path.endswith("/collections"):
            return httpx.Response(200, json={"id": collection_id})
        if request.url.path.endswith("/query"):
            return httpx.Response(200, json={"ids": [["segment"]]})
        return httpx.Response(200, json={})

    client = httpx.Client(base_url="http://chroma", transport=httpx.MockTransport(respond))
    monkeypatch.setattr("meetintel.retrieval.httpx.Client", lambda **kwargs: client)
    index = ChromaIndex("chroma", 8000, "model@revision")
    doc = Document("segment", "meeting", "version", 0, "Source text.", [1.0])
    index.upsert("workspace", [doc])
    assert index.search("workspace", {"version"}, [1.0], 1) == ["segment"]
    index.delete("workspace", "version")
    assert calls[0][1]["get_or_create"] is True
    assert calls[1][1]["metadatas"] == [{"workspace": "workspace", "version": "version"}]
    assert calls[2][1]["where"]["$and"][0] == {"workspace": "workspace"}
    assert calls[3][1]["where"]["$and"][1] == {"version": "version"}
    index.close()
