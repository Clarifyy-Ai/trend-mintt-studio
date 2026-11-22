import base64
import json

import pytest

from tmi.http_client import HttpResponse
from tmi.live_voice import (approve_script_for_voice, cues_from_eleven_alignment,
                            draft_voice, promote_reviewed_script_draft, request_voice_draft)
from tmi.pipeline import create_episode
from tmi.studio import Studio
from tmi.agent_runtime import dispatch
from tmi.gui import App


def desk(tmp_path, transport):
    app = Studio.open(
        data_path=tmp_path, env_file=tmp_path / "missing.env", use_process_env=False,
        environ={"TMI_PROVIDER_MODE": "live", "TMI_ALLOW_LIVE_RUN": "1",
                 "ELEVENLABS_API_KEY": "test-key", "TMI_ELEVEN_MODEL": "eleven_v4"},
        transport=transport,
    )
    create_episode(app, "sample", "Jagannath Temple")
    root = tmp_path / "episodes" / "sample"
    (root / "script.md").write_text("# Reviewed script\n\nజగన్నాథ ఆలయం", encoding="utf-8")
    (root / "script_telugu.txt").write_text("జగన్నాథ ఆలయం", encoding="utf-8")
    return app, root


def test_voice_requires_script_and_spend_grants(tmp_path):
    calls = []
    app, root = desk(tmp_path, lambda *args: calls.append(args))
    try:
        with pytest.raises(Exception, match="Approve the current script"):
            request_voice_draft(app, "sample")
        approve_script_for_voice(app, "sample")
        requested = request_voice_draft(app, "sample")
        assert requested["estimate_usd"] >= 0.30
        assert requested["network_calls"] == 0
        with pytest.raises(Exception, match="Matching granted voice approval"):
            draft_voice(app, "sample", approval_id=requested["approval_id"])
        assert calls == []
        (root / "script_telugu.txt").write_text("మారిన స్క్రిప్ట్", encoding="utf-8")
        with pytest.raises(Exception, match="Approve the current script"):
            request_voice_draft(app, "sample")
        assert calls == []
    finally:
        app.close()


def test_voice_uses_bharadwaj_v4_and_provider_alignment(tmp_path, monkeypatch):
    seen = []
    characters = list("జగన్నాథ ఆలయం")
    alignment = {"characters": characters,
                 "character_start_times_seconds": [i * 0.1 for i in range(len(characters))],
                 "character_end_times_seconds": [(i + 1) * 0.1 for i in range(len(characters))]}

    def transport(method, url, headers, body, timeout):
        seen.append((method, url, json.loads(body)))
        payload = {"audio_base64": base64.b64encode(b"fake-mp3").decode(), "alignment": alignment}
        return HttpResponse(200, {}, json.dumps(payload).encode())

    app, root = desk(tmp_path, transport)
    def fake_master(source, dest, settings):
        assert settings.playback_speed == 1.05
        dest.write_bytes(b"fake-wav")
        return {"integrated_lufs": -14.0, "true_peak_dbtp": -1.5}
    monkeypatch.setattr("tmi.live_voice.master_audio", fake_master)
    try:
        approve_script_for_voice(app, "sample")
        requested = request_voice_draft(app, "sample")
        app.gate.grant(requested["approval_id"])
        result = draft_voice(app, "sample", approval_id=requested["approval_id"])
        assert result["status"] == "needs_review"
        assert result["approved_for_production"] is False
        assert seen[0][1].endswith("/RoLT1qx7XJRXxWSIG5hS/with-timestamps")
        assert seen[0][2]["model_id"] == "eleven_v4"
        assert (root / "drafts" / "voice" / "subtitle_cues.json").is_file()
        assert app.db.spent_usd() >= 0.30
    finally:
        app.close()


def test_chat_voice_request_waits_for_owner_then_returns_review_draft(tmp_path, monkeypatch):
    calls = []
    characters = list("జగన్నాథ ఆలయం")
    alignment = {"characters": characters,
                 "character_start_times_seconds": [i * 0.1 for i in range(len(characters))],
                 "character_end_times_seconds": [(i + 1) * 0.1 for i in range(len(characters))]}

    def transport(method, url, headers, body, timeout):
        calls.append(url)
        return HttpResponse(200, {}, json.dumps({
            "audio_base64": base64.b64encode(b"fake-mp3").decode(),
            "alignment": alignment,
        }).encode())

    app, root = desk(tmp_path, transport)
    monkeypatch.setattr("tmi.live_voice.master_audio",
                        lambda _source, dest, _settings: (dest.write_bytes(b"fake-wav") and
                        {"integrated_lufs": -14.0, "true_peak_dbtp": -1.5}))
    app.jobs.start()
    agent = app.active_agent()
    app.db.set_conversation_project(agent["id"], "sample")
    try:
        approve_script_for_voice(app, "sample")
        requested = dispatch(app, agent, "request_voice_draft", {})
        assert requested["status"] == "awaiting_owner_approval"
        assert calls == []
        approval = app.db.get_approval(requested["approval_id"])
        assert approval["status"] == "pending"

        class Field:
            def __init__(self, value=""):
                self.value = value

            def get(self):
                return self.value

            def set(self, value):
                self.value = value

        gui = object.__new__(App)
        gui.studio = app
        gui.root = object()
        gui.chat_agent = Field(agent["id"])
        gui.chat_spend_msg = Field()
        gui.chat_voice_approval_id = approval["id"]
        gui._refresh_chat_voice_approval = lambda: None
        monkeypatch.setattr("tmi.gui.messagebox.askyesno", lambda *_args, **_kwargs: True)
        gui._approve_chat_voice()
        voice_job = next(row for row in app.db.jobs() if row["kind"] == "voice")
        assert app.jobs.wait(voice_job["id"], timeout=15)["status"] == "done"
        assert len(calls) == 1
        assert app.db.get_approval(approval["id"])["status"] == "consumed"
        assert (root / "drafts" / "voice" / "subtitle_cues.json").is_file()
        assert any("narration draft saved" in row["content"].lower()
                   for row in app.db.messages(agent["id"]) if row["role"] == "assistant")
    finally:
        app.close()


def test_alignment_is_scaled_and_invalid_data_rejected():
    alignment = {"characters": ["జ", " ", "ఆ"],
                 "character_start_times_seconds": [0.0, 1.0, 2.0],
                 "character_end_times_seconds": [1.0, 2.0, 3.0]}
    cues = cues_from_eleven_alignment(alignment)
    assert cues[-1]["end_s"] == pytest.approx(3.0 / 1.05)
    with pytest.raises(ValueError, match="incomplete"):
        cues_from_eleven_alignment({"characters": ["ఆ"]})


def test_reviewed_draft_promotion_requires_clean_status(tmp_path):
    app, root = desk(tmp_path, lambda *args: None)
    draft = root / "drafts" / "script"
    draft.mkdir(parents=True)
    (draft / "script.md").write_text("# New\n\nకొత్త స్క్రిప్ట్", encoding="utf-8")
    (draft / "script_telugu.txt").write_text("కొత్త స్క్రిప్ట్", encoding="utf-8")
    from tmi.util import write_json
    try:
        write_json(draft / "draft_status.json", {"status": "needs_review", "approval_reasons": ["word count"]})
        with pytest.raises(ValueError, match="unresolved"):
            promote_reviewed_script_draft(app, "sample")
        assert (root / "script_telugu.txt").read_text(encoding="utf-8") == "జగన్నాథ ఆలయం"
        write_json(draft / "draft_status.json", {"status": "needs_review", "approval_reasons": []})
        result = promote_reviewed_script_draft(app, "sample")
        assert result["characters"] == len("కొత్త స్క్రిప్ట్")
        assert (root / "script_telugu.txt").read_text(encoding="utf-8") == "కొత్త స్క్రిప్ట్"
        assert app.gate.content_granted("sample", "script")
    finally:
        app.close()
