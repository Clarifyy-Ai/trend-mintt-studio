"""Secret vault: memory backend, .env import, settings routing, and the Windows store."""

import sys
import uuid

import pytest

from tmi.config import import_env_to_vault, load_settings, save_secret_value, write_env_file
from tmi.vault import MemoryBackend, default_vault

FAKE = "sk-test-vault-value-123456"


def test_memory_backend_roundtrip():
    v = MemoryBackend()
    assert v.get("OPENAI_API_KEY") is None and v.list_names() == []
    v.set("OPENAI_API_KEY", FAKE)
    assert v.get("OPENAI_API_KEY") == FAKE and v.list_names() == ["OPENAI_API_KEY"]
    assert FAKE not in repr(v)
    v.delete("OPENAI_API_KEY")
    v.delete("OPENAI_API_KEY")  # idempotent
    assert v.get("OPENAI_API_KEY") is None


def test_default_vault_is_memory_and_hermetic_under_tests(tmp_path, monkeypatch):
    monkeypatch.delenv("TMI_VAULT", raising=False)
    a, b = default_vault(tmp_path / "a.env"), default_vault(tmp_path / "b.env")
    assert isinstance(a, MemoryBackend) and a is not b
    assert default_vault(tmp_path / "a.env") is a


def test_import_moves_secrets_and_keeps_settings(tmp_path):
    env = tmp_path / ".env"
    write_env_file(env, {"TMI_PROVIDER_MODE": "live", "OPENAI_API_KEY": FAKE, "GEMINI_API_KEY": ""})
    vault = MemoryBackend()
    assert import_env_to_vault(env, vault) == ["OPENAI_API_KEY"]
    text = env.read_text(encoding="utf-8")
    assert FAKE not in text and "OPENAI_API_KEY" not in text and "TMI_PROVIDER_MODE=live" in text
    assert vault.get("OPENAI_API_KEY") == FAKE
    s = load_settings(tmp_path, env_file=env, use_process_env=False, vault=vault)
    assert s.key("OPENAI_API_KEY") == FAKE and s.provider_mode == "live"


def test_vault_overrides_env_and_save_secret_value(tmp_path):
    env = tmp_path / ".env"
    write_env_file(env, {"TMI_PROVIDER_MODE": "mock", "TAVILY_API_KEY": "old-in-file"})
    vault = MemoryBackend()
    vault.set("TAVILY_API_KEY", "from-vault")
    s = load_settings(tmp_path, env_file=env, use_process_env=False, vault=vault)
    assert s.key("TAVILY_API_KEY") == "from-vault"
    save_secret_value(s, "TAVILY_API_KEY", FAKE)
    assert vault.get("TAVILY_API_KEY") == FAKE and s.keys["TAVILY_API_KEY"] == FAKE
    assert FAKE not in env.read_text(encoding="utf-8") and "old-in-file" not in env.read_text(encoding="utf-8")
    save_secret_value(s, "TMI_PROVIDER_MODE", "live")
    assert "TMI_PROVIDER_MODE=live" in env.read_text(encoding="utf-8")
    save_secret_value(s, "TAVILY_API_KEY", "")
    assert vault.get("TAVILY_API_KEY") is None


def test_env_vault_choice_keeps_legacy_file(tmp_path, monkeypatch):
    monkeypatch.setenv("TMI_VAULT", "env")
    env = tmp_path / ".env"
    s = load_settings(tmp_path, env_file=env, use_process_env=False)
    save_secret_value(s, "SERPER_API_KEY", FAKE)
    assert FAKE in env.read_text(encoding="utf-8")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Credential Manager only")
def test_windows_credential_backend_roundtrip():
    from tmi.vault.windows import WindowsCredentialBackend

    service = f"TMIStudioPytest-{uuid.uuid4().hex}"
    v = WindowsCredentialBackend(service)
    try:
        assert v.get("OPENAI_API_KEY") is None and v.list_names() == []
        v.set("OPENAI_API_KEY", FAKE)
        v.set("GEMINI_API_KEY", "g-é-test")
        assert v.get("OPENAI_API_KEY") == FAKE and v.get("GEMINI_API_KEY") == "g-é-test"
        assert v.list_names() == ["GEMINI_API_KEY", "OPENAI_API_KEY"]
        v.delete("OPENAI_API_KEY")
        assert v.get("OPENAI_API_KEY") is None
    finally:
        for name in ("OPENAI_API_KEY", "GEMINI_API_KEY"):
            v.delete(name)
    assert v.list_names() == []
