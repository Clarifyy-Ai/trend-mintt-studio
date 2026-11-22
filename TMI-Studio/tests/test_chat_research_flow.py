"""A chat research request stays local until the owner approves its cost."""

import json

from tmi.agent_runtime import dispatch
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


def test_chat_requests_then_approves_one_paid_research_search(tmp_path, monkeypatch):
    calls = []

    def transport(method, url, headers, body, timeout):
        calls.append(url)
        assert url == "https://api.tavily.com/search"
        return HttpResponse(200, {}, json.dumps({"results": [{
            "title": "A document", "url": "https://example.org/document", "content": "Search lead",
        }]}).encode())

    studio = Studio.open(
        project=tmp_path, data_path=tmp_path / "data", use_process_env=False,
        environ={"TMI_PROVIDER_MODE": "live", "TMI_ALLOW_LIVE_RUN": "1",
                 "TAVILY_API_KEY": "local-test-key"},
        transport=transport, start_workers=True,
    )
    try:
        agent = studio.active_agent()
        plan = dispatch(studio, agent, "plan_documentary", {
            "project_id": "mystery", "topic": "An unsolved mystery", "shorts_target": 5,
        })
        assert plan["episode_id"] == "mystery"
        requested = dispatch(studio, agent, "request_research", {"provider": "tavily"})
        assert requested["status"] == "awaiting_owner_approval"
        assert requested["network_request_sent"] is False
        assert calls == []
        approval = studio.db.get_approval(requested["approval_id"])
        assert approval["status"] == "pending"

        app = object.__new__(App)
        app.studio = studio
        app.root = object()
        app.chat_agent = Field(agent["id"])
        app.chat_spend_msg = Field()
        app.chat_research_approval_id = approval["id"]
        app._refresh_chat_research_approval = lambda: None
        monkeypatch.setattr("tmi.gui.messagebox.askyesno", lambda *_args, **_kwargs: True)
        app._approve_chat_research()

        research_job = next(row for row in studio.db.jobs() if row["kind"] == "research")
        finished = studio.jobs.wait(research_job["id"], timeout=10)
        assert finished["status"] == "done", finished.get("error")
        assert calls == ["https://api.tavily.com/search"]
        assert studio.db.get_approval(approval["id"])["status"] == "consumed"
        assert any("unverified source candidates" in row["content"]
                   for row in studio.db.messages(agent["id"]) if row["role"] == "assistant")
    finally:
        studio.close()
