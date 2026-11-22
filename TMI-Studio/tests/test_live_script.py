import json

import pytest

from pipeline.scripting.stage import STRUCTURE
from tmi.config import Settings
from tmi.http_client import HttpResponse
from tmi.pipeline import create_episode
from tmi.studio import Studio
from tmi.live_script import (
    draft_reviewed_script,
    grant_source_review,
    prepare_source_review_template,
    request_script_draft,
)
from tmi.util import read_json, write_json
from tmi.agent_runtime import dispatch
from tmi.gui import App


def setup_desk(tmp_path, response=None):
    calls = []

    def transport(method, url, headers, body, timeout):
        calls.append((method, url, json.loads(body)))
        assert response is not None
        return HttpResponse(200, {}, json.dumps(response, ensure_ascii=False).encode())

    settings = Settings(tmp_path, tmp_path / "data", provider_mode="live", allow_live_run=True,
                        keys={"OPENAI_API_KEY": "fake-key", "GEMINI_API_KEY": "fake-key"})
    desk = Studio(settings, transport=transport)
    create_episode(desk, "sample", "Sample topic")
    return desk, calls


def reviewed_input(desk):
    root = desk.settings.data_dir / "episodes" / "sample"
    write_json(root / "owner_input.json", {
        "sources": [{"source_id": "S1", "title": "Document", "organisation": "Archive",
                     "url": "https://example.org/document", "accessed_at": "2026-11-20",
                     "source_type": "web", "passage": "The document records the event.",
                     "retrieved": True, "reviewed": True, "verified": True}],
        "claims": [{"claim_id": "C1", "text": "The event is recorded in the document.",
                    "label": "HISTORICAL ACCOUNT", "source_ids": ["S1"], "resolved": True}],
    })
    grant_source_review(desk, "sample")
    return root


def script_response():
    text = "ఇది పరిశీలనలో ఉన్న విషయం. " * 32
    payload = {"sections": [{"name": name, "telugu_text": text,
                             "claim_ids": ["C1"], "direction": "calm"} for name in STRUCTURE]}
    return {"choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 200}}


def test_script_draft_is_paid_only_after_matching_approval_and_stays_separate(tmp_path):
    desk, calls = setup_desk(tmp_path, script_response())
    root = reviewed_input(desk)
    try:
        requested = request_script_draft(desk, "sample", provider="openai")
        assert requested["network_calls"] == 0
        assert requested["estimate_usd"] > 0
        assert calls == []
        with pytest.raises(Exception, match="granted"):
            draft_reviewed_script(desk, "sample", provider="openai", approval_id=requested["approval_id"])
        assert calls == []
        desk.gate.grant(requested["approval_id"])
        result = draft_reviewed_script(desk, "sample", provider="openai", approval_id=requested["approval_id"])
        assert result["status"] == "needs_review"
        assert result["approved_for_production"] is False
        assert (root / "drafts" / "script" / "script.md").exists()
        assert not (root / "script.md").exists()
        assert calls[0][2]["max_completion_tokens"] == 16_384
        assert desk.db.spent_usd() > 0
    finally:
        desk.close()


def test_chat_script_request_waits_for_owner_then_returns_review_draft(tmp_path, monkeypatch):
    desk, calls = setup_desk(tmp_path, script_response())
    reviewed_input(desk)
    desk.jobs.start()
    agent = desk.active_agent()
    desk.db.set_conversation_project(agent["id"], "sample")
    try:
        requested = dispatch(desk, agent, "request_script_draft", {"provider": "openai"})
        assert requested["status"] == "awaiting_owner_approval"
        assert calls == []
        approval = desk.db.get_approval(requested["approval_id"])
        assert approval["status"] == "pending"

        class Field:
            def __init__(self, value=""):
                self.value = value

            def get(self):
                return self.value

            def set(self, value):
                self.value = value

        app = object.__new__(App)
        app.studio = desk
        app.root = object()
        app.chat_agent = Field(agent["id"])
        app.chat_spend_msg = Field()
        app.chat_script_approval_id = approval["id"]
        app._refresh_chat_script_approval = lambda: None
        monkeypatch.setattr("tmi.gui.messagebox.askyesno", lambda *_args, **_kwargs: True)
        app._approve_chat_script()
        script_job = next(row for row in desk.db.jobs() if row["kind"] == "script")
        assert desk.jobs.wait(script_job["id"], timeout=15)["status"] == "done"
        assert len(calls) == 1
        assert desk.db.get_approval(approval["id"])["status"] == "consumed"
        assert any("script draft saved" in row["content"].lower()
                   for row in desk.db.messages(agent["id"]) if row["role"] == "assistant")
    finally:
        desk.close()


def test_unreviewed_source_blocks_spend_request(tmp_path):
    desk, calls = setup_desk(tmp_path)
    root = reviewed_input(desk)
    payload = read_json(root / "owner_input.json")
    payload["sources"][0]["reviewed"] = False
    write_json(root / "owner_input.json", payload)
    try:
        with pytest.raises(Exception, match="Approve the current source"):
            request_script_draft(desk, "sample", provider="openai")
        assert calls == []
        assert desk.db.spent_usd() == 0
    finally:
        desk.close()


def test_changed_sources_invalidate_approval(tmp_path):
    desk, calls = setup_desk(tmp_path)
    root = reviewed_input(desk)
    try:
        requested = request_script_draft(desk, "sample", provider="openai")
        desk.gate.grant(requested["approval_id"])
        payload = read_json(root / "owner_input.json")
        payload["sources"][0]["passage"] = "A changed passage."
        write_json(root / "owner_input.json", payload)
        with pytest.raises(Exception, match="Approve the current source"):
            draft_reviewed_script(desk, "sample", provider="openai", approval_id=requested["approval_id"])
        assert calls == []
    finally:
        desk.close()


def test_search_leads_become_unreviewed_template(tmp_path):
    desk, calls = setup_desk(tmp_path)
    root = desk.settings.data_dir / "episodes" / "sample"
    write_json(root / "research.json", {"retrieved": True, "results": [
        {"source_id": "candidate-001", "title": "Lead", "url": "https://example.org/lead", "snippet": "Unverified"}]})
    try:
        path = prepare_source_review_template(desk, "sample")
        template = read_json(path)
        assert template["sources"][0]["reviewed"] is False
        assert template["sources"][0]["passage"] == ""
        assert template["claims"] == []
        with pytest.raises(ValueError, match="already exists"):
            prepare_source_review_template(desk, "sample")
        assert calls == []
    finally:
        desk.close()


def test_gemini_draft_has_explicit_output_cap(tmp_path):
    payload = script_response()
    text = payload["choices"][0]["message"]["content"]
    response = {"candidates": [{"content": {"parts": [{"text": text}]}}],
                "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 200, "thoughtsTokenCount": 20}}
    desk, calls = setup_desk(tmp_path, response)
    reviewed_input(desk)
    try:
        requested = request_script_draft(desk, "sample", provider="gemini")
        desk.gate.grant(requested["approval_id"])
        result = draft_reviewed_script(desk, "sample", provider="gemini", approval_id=requested["approval_id"])
        assert result["status"] == "needs_review"
        assert calls[0][2]["generationConfig"]["maxOutputTokens"] == 16_384
        assert desk.db.spent_usd() > 0
    finally:
        desk.close()
