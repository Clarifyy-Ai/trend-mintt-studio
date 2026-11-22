"""A connected GUI agent sends a live reply after one visible cost approval."""

import json
import time

from tmi.gui import App
from tmi.http_client import HttpResponse
from tmi.studio import Studio


class Field:
    def __init__(self, value=""):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value

    def insert(self, _index, value):
        self.value = value

    def delete(self, _start, _end):
        self.value = ""


def test_gui_live_chat_uses_saved_key_without_manual_approval_id(tmp_path, monkeypatch):
    calls = []

    def transport(method, url, headers, body, timeout):
        calls.append((method, url))
        assert method == "POST"
        assert headers["Authorization"] == "Bearer local-test-key"
        return HttpResponse(200, {}, json.dumps({
            "choices": [{"message": {"content": "Live answer"}}],
            "usage": {"prompt_tokens": 60, "completion_tokens": 5},
        }).encode())

    studio = Studio.open(
        project=tmp_path, data_path=tmp_path / "data", use_process_env=False,
        environ={"TMI_PROVIDER_MODE": "live", "OPENAI_API_KEY": "local-test-key"},
        transport=transport, start_workers=True,
    )
    app = object.__new__(App)
    app.studio = studio
    app.root = object()
    app.chat_agent = Field(studio.active_agent()["id"])
    app.chat_entry = Field()
    app.chat_spend_msg = Field()
    try:
        agent_id = app.chat_agent.get()
        app.chat_entry.insert(0, "Hi")
        monkeypatch.setattr("tmi.gui.messagebox.askyesno", lambda *_args, **_kwargs: False)
        app._send_chat()
        assert app.chat_entry.get() == "Hi"
        assert studio.db.messages(agent_id) == []
        assert studio.db.approvals() == []

        monkeypatch.setattr("tmi.gui.messagebox.askyesno", lambda *_args, **_kwargs: True)
        app._send_chat()
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            if any(row["content"] == "Live answer" for row in studio.db.messages(agent_id)):
                break
            time.sleep(0.02)
        replies = [row for row in studio.db.messages(agent_id) if row["role"] == "assistant"]
        assert [row["content"] for row in replies] == ["Live answer"]
        assert replies[0]["mock"] == 0
        assert len(calls) == 1
        assert studio.db.approvals()[0]["status"] == "consumed"
    finally:
        studio.close()
