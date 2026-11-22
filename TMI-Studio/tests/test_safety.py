import json
import os
from pathlib import Path

import pytest

from tmi.config import write_env_file
from tmi.errors import ApprovalRequired, BudgetExceeded, MissingCredential, PrivacyError, ProviderModeError, TMIError
from tmi.http_client import HttpResponse
from tmi.paths import project_root
from tmi.pipeline import episode_paths, import_file, run_episode
from tmi.providers import openai_chat
from tmi.redact import mask, redact
from tmi.studio import Studio
from tmi.youtube import build_insert_body, start_resumable_upload


def studio(tmp_path, **env):
    base = {"TMI_PROVIDER_MODE": "mock", "TMI_BUDGET_USD": "10"}
    base.update(env)
    return Studio.open(
        project_root(),
        data_path=tmp_path,
        env_file=tmp_path / "missing.env",
        environ=base,
        use_process_env=False,
    )


def test_mask_and_redact():
    assert mask("") == ""
    assert mask("abcd") == "****"
    assert mask("sk-testsecret1234") == "****1234"
    cleaned = redact("Authorization: Bearer sk-testsecret1234 and AIzaSyDUMMYKEY12345")
    assert "sk-testsecret1234" not in cleaned
    assert "AIzaSyDUMMYKEY12345" not in cleaned


def test_env_file_mode(tmp_path):
    path = tmp_path / ".env"
    write_env_file(path, {"OPENAI_API_KEY": "sk-testsecret1234", "TMI_PROVIDER_MODE": "mock"})
    text = path.read_text(encoding="utf-8")
    assert "sk-testsecret1234" in text
    if os.name != "nt":
        assert path.stat().st_mode & 0o777 == 0o600


def test_mock_mode_does_not_call(tmp_path):
    desk = studio(tmp_path)
    called = {"n": 0}

    def transport(*_args, **_kwargs):
        called["n"] += 1
        return HttpResponse(200, {}, b"{}")

    with pytest.raises(ProviderModeError):
        openai_chat(
            desk.settings,
            desk.gate,
            transport,
            messages=[{"role": "user", "content": "hello"}],
            model="gpt-6.2-astra",
            approval_id="nope",
        )
    assert called["n"] == 0
    desk.close()


def test_approval_and_budget(tmp_path):
    desk = studio(tmp_path, TMI_PROVIDER_MODE="live", TMI_BUDGET_USD="1", OPENAI_API_KEY="sk-testsecret1234")
    called = {"n": 0}

    def transport(*_args, **_kwargs):
        called["n"] += 1
        return HttpResponse(200, {"content-type": "application/json"}, b'{"choices":[{"message":{"content":"ok"}}]}')

    with pytest.raises(ApprovalRequired):
        openai_chat(
            desk.settings,
            desk.gate,
            transport,
            messages=[{"role": "user", "content": "hello"}],
            model="",
            approval_id="",
        )
    approval = desk.gate.request_spend(provider="openai", operation="chat", amount_usd=0.01, note="test")
    desk.gate.grant(approval["id"])
    desk.db.add_ledger(
        episode_id="x",
        provider="openai",
        operation="earlier",
        estimated_usd=0.99,
        actual_usd=0.99,
        mock=False,
        approval_id="",
        note="already spent",
    )
    with pytest.raises(BudgetExceeded):
        openai_chat(
            desk.settings,
            desk.gate,
            transport,
            messages=[{"role": "user", "content": "hello"}],
            model="",
            approval_id=approval["id"],
        )
    assert called["n"] == 0
    desk.close()


def test_failed_provider_call_consumes_approval_to_prevent_duplicate_spend(tmp_path):
    desk = studio(tmp_path, TMI_PROVIDER_MODE="live", OPENAI_API_KEY="local-test-key")
    calls = []

    def failing_transport(*_args, **_kwargs):
        calls.append(1)
        raise OSError("Provider connection dropped after request started")

    approval = desk.gate.request_spend(provider="openai", operation="chat", amount_usd=0.15)
    desk.gate.grant(approval["id"])
    try:
        with pytest.raises(OSError):
            openai_chat(desk.settings, desk.gate, failing_transport,
                        messages=[{"role": "user", "content": "hello"}],
                        model="test", approval_id=approval["id"])
        assert desk.db.get_approval(approval["id"])["status"] == "consumed"
        with pytest.raises(ApprovalRequired):
            openai_chat(desk.settings, desk.gate, failing_transport,
                        messages=[{"role": "user", "content": "hello"}],
                        model="test", approval_id=approval["id"])
        assert len(calls) == 1
    finally:
        desk.close()


def test_spend_approval_is_bound_to_operation_and_episode(tmp_path):
    desk = studio(tmp_path, TMI_PROVIDER_MODE="live")
    approval = desk.gate.request_spend(provider="openai", operation="chat", amount_usd=1.0,
                                       episode_id="episode-a")
    desk.gate.grant(approval["id"])
    called = []
    try:
        for operation, episode_id in (("image_generate", "episode-a"), ("chat", "episode-b"),
                                      ("chat", "")):
            with pytest.raises(ApprovalRequired):
                desk.gate.run_paid(provider="openai", operation=operation, estimate_usd=0.1,
                                   approval_id=approval["id"], episode_id=episode_id,
                                   call=lambda: called.append(1))
        assert called == []
        assert desk.db.get_approval(approval["id"])["status"] == "granted"
        desk.gate.run_paid(provider="openai", operation="chat", estimate_usd=0.1,
                           approval_id=approval["id"], episode_id="episode-a",
                           call=lambda: called.append(1))
        assert called == [1]
    finally:
        desk.close()


def test_blank_provider_approval_cannot_authorize_paid_call(tmp_path):
    desk = studio(tmp_path, TMI_PROVIDER_MODE="live")
    approval = desk.gate.request_spend(provider="", operation="chat", amount_usd=1.0)
    desk.gate.grant(approval["id"])
    called = []
    try:
        with pytest.raises(ApprovalRequired):
            desk.gate.run_paid(provider="openai", operation="chat", estimate_usd=0.1,
                               approval_id=approval["id"], episode_id="", call=lambda: called.append(1))
        assert called == []
    finally:
        desk.close()


def test_youtube_privacy_and_body(tmp_path):
    body = build_insert_body(title="Draft", description="Unverified", tags=["draft"])
    assert body["status"]["privacyStatus"] == "private"
    desk = studio(tmp_path, TMI_PROVIDER_MODE="live", TMI_BUDGET_USD="5", YOUTUBE_ACCESS_TOKEN="ya29-test-token")
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"bytes")
    calls = []

    def transport(method, url, headers, body_bytes, timeout):
        calls.append((method, url, body_bytes, headers))
        if method == "POST":
            return HttpResponse(200, {"location": "https://example.test/session"}, b"")
        return HttpResponse(
            200,
            {"content-type": "application/json"},
            json.dumps({"id": "vid123", "status": {"privacyStatus": "private"}}).encode(),
        )

    with pytest.raises(PrivacyError):
        start_resumable_upload(
            desk.settings,
            desk.gate,
            transport,
            video_path=video,
            title="t",
            description="d",
            tags=["a"],
            privacy="public",
            approval_id="",
            episode_id="ep",
        )
    assert calls == []
    approval = desk.gate.request_spend(provider="youtube", operation="upload_session", amount_usd=0, episode_id="ep", note="test")
    desk.gate.grant(approval["id"])
    result = start_resumable_upload(
        desk.settings,
        desk.gate,
        transport,
        video_path=video,
        title="t",
        description="d",
        tags=["a"],
        privacy="private",
        approval_id=approval["id"],
        episode_id="ep",
    )
    posted = json.loads(calls[0][2].decode())
    assert posted["status"]["privacyStatus"] == "private"
    assert calls[1][0] == "PUT"
    assert result["video_id"] == "vid123"
    assert result["bytes_posted"] is True
    bare = studio(tmp_path / "bare", TMI_PROVIDER_MODE="live")
    with pytest.raises(MissingCredential):
        start_resumable_upload(
            bare.settings,
            bare.gate,
            transport,
            video_path=video,
            title="t",
            description="d",
            tags=["a"],
            privacy="private",
            approval_id=bare.gate.grant(bare.gate.request_spend(provider="youtube", operation="upload_session", amount_usd=0, episode_id="ep")["id"]) or bare.db.approvals()[0]["id"],
            episode_id="ep",
        )
    bare.close()
    desk.close()


def test_import_requires_licence(tmp_path):
    desk = studio(tmp_path)
    from tmi.pipeline import create_episode

    create_episode(desk, "jagannath-temple", "Jagannath Temple, Puri")
    sample = tmp_path / "note.txt"
    sample.write_text("owner file", encoding="utf-8")
    with pytest.raises(TMIError):
        import_file(desk, "jagannath-temple", kind="visual", file=sample, licence="  ", source="disk")
    item = import_file(
        desk,
        "jagannath-temple",
        kind="visual",
        file=sample,
        licence="Owner says: family photo, all rights reserved",
        source="Local disk, not a provider",
    )
    assert item["provider"] == "manual"
    assert item["retrieved"] is True
    desk.close()


def test_unapproved_run_does_not_encode(tmp_path):
    desk = studio(tmp_path)
    result = run_episode(desk, "jagannath-temple", topic="Jagannath Temple, Puri", approve_visuals=False, mode="mock")
    assert result["status"] == "needs_approval"
    assert not episode_paths(desk.settings.data_dir, "jagannath-temple")["long"].exists()
    desk.close()
