"""Preflight: exact blockers before any LLM/paid call."""

import json
from types import SimpleNamespace

from tmi import preflight
from tmi.http_client import HttpResponse


def _settings(mode="live", keys=(), **kw):
    return SimpleNamespace(provider_mode=mode, ollama_fallback=kw.pop("fallback", True), models=kw.pop("models", {}),
                           key_set=lambda n: n in keys, **kw)


def test_blockers():
    assert preflight.check("image", _settings(mode="mock", keys=("OPENAI_API_KEY",)))["type"] == "mock_mode"
    r = preflight.check("video", _settings(keys=("OPENAI_API_KEY",)))
    assert not r["ok"] and r["type"] == "missing_key" and "RUNWAY_API_KEY" in r["blocker"] and r["hint"]
    r = preflight.check("image", _settings(keys=("OPENAI_API_KEY",)), remaining_usd=0.0)
    assert r["type"] == "budget"
    assert preflight.check("image", _settings(keys=("OPENAI_API_KEY",)), remaining_usd=5)["ok"]


def test_vision_model_capability():
    assert preflight.model_supports_vision("llava:7b") and preflight.model_supports_vision("qwen2.5vl")
    assert not preflight.model_supports_vision("qwen2.5:7b")
    s = _settings()  # no cloud keys
    r = preflight.check("vision", s, ollama_models=["qwen2.5:7b"])
    assert not r["ok"] and r["type"] == "capability"
    assert preflight.check("vision", s, ollama_models=["qwen2.5:7b", "llava:latest"])["ok"]
    r = preflight.check("vision", _settings(models={"ollama_vision": "qwen2.5:7b"}), ollama_models=["qwen2.5:7b"])
    assert not r["ok"]  # a configured text-only model is never trusted for vision
    assert preflight.check("vision", _settings(keys=("OPENAI_API_KEY",)), ollama_models=[])["ok"]


def test_auto_run_blocks_vision_without_any_model_call(tmp_path):
    from tmi import auto_agent, task_records
    from tmi.studio import Studio

    calls = []

    def transport(method, url, headers, body, timeout):
        calls.append(url)
        if url.endswith("/api/tags"):
            return HttpResponse(200, {}, json.dumps({"models": [{"name": "qwen2.5:7b"}]}).encode())
        raise AssertionError(f"unexpected call {url}")

    env = {"TMI_PROVIDER_MODE": "live", "TMI_OLLAMA_FALLBACK": "1"}
    studio = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False, environ=env,
                         transport=transport)
    try:
        agent = studio.active_agent()
        conv = studio.db.active_conversation_id(agent["id"])
        run = auto_agent.start_run(studio, agent, conv, "describe this image", "ollama")
        run["allowed_paths"] = [str(tmp_path / "photo.png")]
        v = auto_agent.advance(studio, run["id"])
        assert v["status"] == "done" and "Can't do this yet" in v["final"] and "Open Settings" in v["final"]
        assert not any("/chat" in u or "/generate" in u for u in calls)  # zero tokens
        rec = task_records.store_for(studio.settings.data_dir).get(run["id"])
        assert rec["status"] == task_records.FAILED
        assert any(e.get("state") == task_records.BLOCKED for e in rec["events"])
    finally:
        studio.close()


def test_vision_uses_ollama_capabilities_over_name():
    import json as _json
    from tmi.http_client import HttpResponse

    def transport(method, url, headers, body, timeout):
        if url.endswith("/api/tags"):
            return HttpResponse(200, {}, _json.dumps({"models": [
                {"name": "qwen2.5:7b", "capabilities": ["completion", "tools"]},
                {"name": "my-eyes:3b", "capabilities": ["completion", "vision"]}]}).encode())
        name = _json.loads(body)["model"]
        caps = ["completion", "vision"] if name == "my-eyes:3b" else ["completion", "tools"]
        return HttpResponse(200, {}, _json.dumps({"capabilities": caps}).encode())

    s = _settings()
    assert preflight.check("vision", s, transport=transport)["ok"]
    assert preflight.model_supports_vision("my-eyes:3b", s, transport)
    assert not preflight.model_supports_vision("qwen2.5:7b", s, transport)
    r = preflight.check("vision", _settings(models={"ollama_vision": "my-eyes:3b"}), transport=transport)
    assert r["ok"]
