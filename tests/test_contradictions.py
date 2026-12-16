import pytest

from meetintel.review import contradiction_hint


@pytest.mark.parametrize(
    ("left", "right", "expected"),
    [
        (
            "Decision: Atlas uses 15 minute access tokens.",
            "Decision: Atlas uses 10 minute access tokens.",
            "A numeric value changed",
        ),
        (
            "Decision: Editors can delete meetings.",
            "Decision: Editors cannot delete meetings.",
            "Explicit negation differs",
        ),
        (
            "Decision: Editors can delete meetings.",
            "Decision: Editors can't delete meetings.",
            "Explicit negation differs",
        ),
        (
            "Decision: Editors can delete meetings.",
            "Decision: Editors can not delete meetings.",
            "Explicit negation differs",
        ),
        ("Decision: Atlas uses 15 minute tokens.", "Decision: Beacon exports 10 minute reports.", None),
        ("Decision: Atlas uses 15 minute tokens.", "Decision: Atlas uses 15 minute tokens.", None),
    ],
)
def test_contradiction_hints_require_related_explicit_evidence(left, right, expected):
    assert contradiction_hint(left, right) == expected


def test_workspace_surfaces_possible_contradiction_with_evidence(env):
    workspace, headers, _ = env.register("owner")
    env.publish(workspace, headers, content=b"Decision: Atlas uses 15 minute access tokens.")
    env.publish(workspace, headers, content=b"Decision revision: Atlas uses 10 minute access tokens.")
    result = env.client.get(f"/workspaces/{workspace}/intelligence", headers=headers).json()
    candidate = result["contradiction_candidates"][0]
    assert candidate["reason"] == "A numeric value changed"
    assert candidate["earlier"]["segment_id"] != candidate["later"]["segment_id"]
    assert not candidate["later"]["supersedes_id"]


def test_source_evidence_is_scoped_and_preserves_versions(env):
    workspace, headers, _ = env.register("owner")
    other_workspace, other_headers, _ = env.register("other")
    meeting = env.publish(workspace, headers, content=b"Decision: Use Redis.")
    base = f"/workspaces/{workspace}"
    decision = env.client.get(base + "/intelligence", headers=headers).json()["decisions"][0]
    path = "/segments/" + decision["segment_id"]
    source = env.client.get(base + path, headers=headers)
    assert source.json()["text"] == "Decision: Use Redis."
    assert source.json()["meeting_id"] == meeting
    assert source.json()["version"] == 1
    assert env.client.get(base + path, headers=other_headers).status_code == 404
    assert env.client.get(f"/workspaces/{other_workspace}" + path, headers=other_headers).status_code == 404
    assert env.client.get(base + "/segments/missing", headers=headers).status_code == 404
    current = env.client.get(base + "/meetings/" + meeting, headers=headers).json()
    job = env.client.post(
        base + "/meetings/" + meeting + "/versions",
        headers=headers,
        json={"revision": current["revision"], "text": "Decision: Use SQL."},
    ).json()["job_id"]
    assert env.worker.run(job)
    assert env.client.get(base + path, headers=headers).json()["version"] == 1
