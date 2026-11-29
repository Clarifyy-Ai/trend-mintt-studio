import json

from tmi.config import load_settings
from tmi.db import Database
from tmi.http_client import HttpResponse
from tmi.integrations import (
    disconnect_integration, integration_usage, list_integrations, set_integration_enabled,
    test_integration as check_integration,
)


def _response(data, status=200):
    return HttpResponse(status, {}, json.dumps(data).encode())


def test_health_is_persisted_but_invalidated_when_key_rotates(tmp_path):
    settings = load_settings(tmp_path, use_process_env=False,
                             environ={"OPENAI_API_KEY": "secret-one"})
    db = Database(tmp_path / "state.db")
    calls = []

    def transport(method, url, headers, body, timeout):
        calls.append((method, url, body))
        return _response({"data": [{"id": settings.models["openai_chat"]}]})

    try:
        before = next(row for row in list_integrations(settings, db) if row["provider_id"] == "openai")
        assert before["status"] == "configured_unverified"
        checked = check_integration(settings, db, transport, "openai")
        assert checked["status"] == "connected"
        assert checked["model_available"] is True
        assert all(method == "GET" and body is None for method, _, body in calls)
        assert "secret-one" not in repr(checked)
        db.close()
        db = Database(tmp_path / "state.db")
        assert next(row for row in list_integrations(settings, db) if row["provider_id"] == "openai")["connected"]
        settings.keys["OPENAI_API_KEY"] = "secret-two"
        rotated = next(row for row in list_integrations(settings, db) if row["provider_id"] == "openai")
        assert rotated["status"] == "configured_unverified"
        assert rotated["last_tested"] is None
        assert "secret-one" not in repr(db.integration_health("openai"))
    finally:
        db.close()


def test_disabled_provider_cannot_expose_key_to_production(tmp_path):
    settings = load_settings(tmp_path, use_process_env=False,
                             environ={"OPENAI_API_KEY": "local-test-key"})
    db = Database(tmp_path / "state.db")
    try:
        disabled = set_integration_enabled(settings, db, "openai", False)
        assert disabled["status"] == "disabled"
        assert settings.key("OPENAI_API_KEY") == ""
        assert not settings.key_set("OPENAI_API_KEY")
        reloaded = load_settings(tmp_path, use_process_env=False,
                                 environ={"OPENAI_API_KEY": "local-test-key"})
        assert reloaded.key("OPENAI_API_KEY") == ""
        checked = check_integration(settings, db, lambda *_: (_ for _ in ()).throw(AssertionError("network")), "openai")
        assert checked["status"] == "disabled"
        set_integration_enabled(settings, db, "openai", True)
        assert settings.key("OPENAI_API_KEY") == "local-test-key"
        assert settings.key_set("OPENAI_API_KEY")
    finally:
        db.close()


def test_disconnect_clears_local_secret_and_unsupported_providers_are_honest(tmp_path):
    settings = load_settings(tmp_path, use_process_env=False,
                             environ={"GEMINI_API_KEY": "local-test-key"})
    from tmi.config import write_env_file, parse_env_text
    write_env_file(settings.env_file, {"GEMINI_API_KEY": "local-test-key"})
    db = Database(tmp_path / "state.db")
    try:
        result = disconnect_integration(settings, db, "gemini")
        assert result["status"] == "disabled"
        assert settings.key("GEMINI_API_KEY") == ""
        assert "GEMINI_API_KEY" not in parse_env_text(settings.env_file.read_text()) and not settings.vault.get("GEMINI_API_KEY")
        catalog = {row["provider_id"]: row for row in list_integrations(settings, db)}
        assert catalog["anthropic"]["status"] == "unavailable"
        assert catalog["tavily"]["status"] == "not_configured"
    finally:
        db.close()


def test_usage_is_local_ledger_not_claimed_provider_bill(tmp_path):
    db = Database(tmp_path / "state.db")
    try:
        db.add_ledger(episode_id="E001", provider="openai", operation="chat",
                      estimated_usd=0.05, actual_usd=None, mock=False,
                      approval_id="A1", note="Unknown charge")
        usage = integration_usage(db, "openai")
        assert usage["recorded_requests"] == 1
        assert usage["unknown_charge_requests"] == 1
        assert usage["estimated_usd"] == 0.05
        assert usage["provider_confirmed_bill_usd"] is None
    finally:
        db.close()


def test_youtube_private_adapter_is_available_but_not_claimed_connected(tmp_path):
    settings = load_settings(tmp_path, use_process_env=False,
                             environ={"YOUTUBE_ACCESS_TOKEN": "local-test-token"})
    db = Database(tmp_path / "state.db")
    try:
        row = next(item for item in list_integrations(settings, db) if item["provider_id"] == "youtube")
        assert row["supported"] is True
        assert row["status"] == "configured_unverified"
        assert row["connected"] is False
        set_integration_enabled(settings, db, "youtube", False)
        assert settings.key("YOUTUBE_ACCESS_TOKEN") == ""
    finally:
        db.close()


def test_query_rows_are_detached_before_database_close(tmp_path):
    """A GUI check worker must not retain a live SQLite cursor after shutdown."""
    db = Database(tmp_path / "state.db")
    result = db._execute("SELECT provider_id FROM integration_health")
    db.close()
    assert result.fetchall() == []
