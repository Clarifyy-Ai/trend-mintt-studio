import json

from tmi.config import load_settings
from tmi.http_client import HttpResponse
from tmi.provider_diagnostics import check_provider


def response(payload, status=200):
    return HttpResponse(status=status, headers={}, body=json.dumps(payload).encode())


def test_read_only_checks_verify_selected_models_and_voice(tmp_path):
    settings = load_settings(tmp_path, environ={
        "OPENAI_API_KEY": "secret-openai",
        "GEMINI_API_KEY": "secret-gemini",
        "ELEVENLABS_API_KEY": "secret-eleven",
        "ELEVENLABS_VOICE_ID": "voice-123",
    }, use_process_env=False)
    seen = []

    def transport(method, url, headers, body, timeout):
        seen.append((method, url, body))
        if "openai" in url:
            return response({"data": [{"id": "gpt-6.2-astra"}]})
        if "/v1beta/models" in url:
            return response({"models": [{"name": "models/gemini-3.8-flash"}]})
        if url.endswith("/v1/models"):
            return response([{"model_id": "eleven_v4"}])
        return response({"voice_id": "voice-123"})

    for provider in ("openai", "gemini", "elevenlabs"):
        result = check_provider(settings, transport, provider)
        assert result["connected"] is True
        assert result["model_available"] is True
        assert "secret" not in repr(result)
    assert all(method == "GET" and body is None for method, _, body in seen)


def test_no_key_and_rejection_are_truthful_and_redacted(tmp_path):
    settings = load_settings(tmp_path, environ={"OPENAI_API_KEY": "secret-openai"}, use_process_env=False)
    assert check_provider(settings, lambda *_: None, "gemini")["status"] == "not_configured"
    result = check_provider(settings, lambda *_: response({"error": {"message": "secret-openai"}}, 401), "openai")
    assert result["connected"] is False
    assert "secret-openai" not in repr(result)
