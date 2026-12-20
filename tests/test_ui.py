"""Exercise Streamlit navigation and chat against a fake HTTP API."""

import tomllib
from pathlib import Path

import requests
from streamlit.testing.v1 import AppTest

from meetintel.config import Settings


class Response:
    ok = True

    def __init__(self, data):
        self.data = data

    def json(self):
        return self.data


def fake_api(method, url, **kwargs):
    if url.endswith("/workspaces"):
        return Response([{"id": "workspace", "name": "Demo", "role": "admin"}])
    if url.endswith("/intelligence"):
        return Response(
            {
                "decisions": [],
                "actions": [],
                "blockers": [],
                "review_candidates": [],
                "deadline_candidates": [],
                "recurring_blockers": [],
            }
        )
    if "/meetings?" in url:
        return Response([])
    if url.endswith("/query") and method == "POST":
        return Response(
            {
                "conversation_id": "conversation",
                "mode": "simple",
                "trace": [],
                "tool_calls": 1,
                "model_calls": 0,
                "context_tokens": 10,
                "full_tokens": 10,
                "usage": {},
            }
        )
    if url.endswith("/conversations/conversation"):
        return Response(
            [
                {"role": "user", "content": "What was decided?", "citations": []},
                {"role": "assistant", "content": "Launch Thursday.", "citations": []},
            ]
        )
    raise AssertionError("Unexpected UI request")


def test_workspace_navigation_and_chat(monkeypatch):
    monkeypatch.setattr(requests, "request", fake_api)
    app = AppTest.from_file("../meetintel_ui.py")
    app.session_state["token"] = "test-token"
    app.session_state["workspace"] = "workspace"
    app.run()
    assert not app.exception
    assert app.metric[0].label == "Meetings"
    app.radio[0].set_value("Ask").run()
    assert not app.exception
    app.chat_input[0].set_value("What was decided?").run()
    assert not app.exception
    assert app.session_state["conversation"] == "conversation"
    assert len(app.chat_message) == 2


def test_sign_in_screen_renders():
    app = AppTest.from_file("../meetintel_ui.py").run()
    assert not app.exception
    assert len(app.text_input) == 5


def test_streamlit_upload_limit_matches_api():
    config = tomllib.loads((Path(__file__).resolve().parents[1] / ".streamlit/config.toml").read_text())
    assert config["server"]["maxUploadSize"] * 1024 * 1024 == Settings().max_upload
