"""Connection diagnostics: runtimes, secrets never exposed, MCP test, API shape."""

from web_auth import authorize
import subprocess
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from tmi import diagnostics, mcp_client
from tmi.studio import Studio
from tmi.web import server

SECRET = "sk-test-SUPERSECRET-123456"


def test_runtime_detection_mocked():
    calls = []

    def runner(argv, **kw):
        calls.append((argv, kw))
        if "docker" in argv[0]:
            raise subprocess.TimeoutExpired(argv, 8)
        if "git" in argv[0]:
            return SimpleNamespace(returncode=1, stdout="", stderr="boom")
        return SimpleNamespace(returncode=0, stdout="v20.1.0\nmore", stderr="")

    which = lambda name: None if name in ("ffmpeg", "ISCC") else f"/bin/{name}"
    rt = diagnostics.detect_runtimes(runner=runner, which=which, find_spec=lambda m: None)
    assert rt["node"] == {"available": True, "version": "v20.1.0", "detail": ""}
    assert rt["docker"]["available"] is False and rt["docker"]["detail"] == "timed out"
    assert rt["git"]["available"] is False
    assert rt["ffmpeg"]["detail"] == "not found on PATH"
    assert rt["pywinauto"]["available"] is False and "faster-whisper" in rt
    assert all(kw["timeout"] == diagnostics.RUN_TIMEOUT for _, kw in calls)
    assert all(isinstance(a, list) for a, _ in calls)  # fixed argv, no shell


def test_ports_mocked():
    rows = diagnostics.check_ports(8123, probe=lambda p: p == 8123)
    assert [r["port"] for r in rows] == [8123, 11434]
    assert rows[1]["in_use"] is False


@pytest.fixture
def client(tmp_path, monkeypatch):
    data = tmp_path / "data"
    monkeypatch.setenv("TMI_DATA_DIR", str(data))
    monkeypatch.delenv("TMI_ENV_FILE", raising=False)
    (tmp_path / ".env").write_text(f"TAVILY_API_KEY={SECRET}\nMCP_GH_TOKEN={SECRET}\n", encoding="utf-8")
    studio = Studio.open(project=tmp_path, data_path=data, use_process_env=False, start_workers=False)
    app = server.create_app(studio)
    app.state.diagnostics_runtimes = {"node": {"available": True, "version": "v20", "detail": ""}}
    with TestClient(app) as c:
        authorize(c)
        c.studio = studio
        yield c
    studio.close()


def _add_connector(settings):
    mcp_client.save(settings, [
        {"name": "gh", "type": "stdio", "command": "npx", "args": ["x"], "env": {"GITHUB_TOKEN": "MCP_GH_TOKEN"},
         "enabled": True, "tools": [], "policies": {}, "default_policy": "ask"}])


def test_endpoint_shape_and_no_secrets(client, monkeypatch):
    monkeypatch.setattr(diagnostics, "port_in_use", lambda p, host="127.0.0.1": False)
    _add_connector(client.studio.settings)
    r = client.get("/api/diagnostics")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"runtimes", "ports", "providers", "connectors"}
    names = {p["id"] for p in body["providers"]}
    assert names == {"openai", "gemini", "ollama", "tavily", "serper", "elevenlabs", "runway", "kling", "youtube"}
    for p in body["providers"] + body["connectors"]:
        assert {"name", "enabled", "runtime", "runtime_available", "auth", "last_ok", "last_error", "fix"} <= set(p)
    tav = next(p for p in body["providers"] if p["id"] == "tavily")
    assert tav["auth"] in ("set", "missing")
    assert body["connectors"][0]["name"] == "gh"
    assert SECRET not in r.text
    t = client.post("/api/diagnostics/provider/tavily/test")
    assert t.status_code == 200 and SECRET not in t.text
    assert client.post("/api/diagnostics/provider/nope/test").status_code == 404


def test_mcp_test_with_fake_client(client):
    _add_connector(client.studio.settings)

    class Fake:
        def list_tools(self):
            return [{"name": "a"}, {"name": "b"}]

    client.app.state.diagnostics_mcp_factory = lambda settings, rec: Fake()
    r = client.post("/api/diagnostics/connector/gh/test").json()
    assert r["ok"] and "2 tools" in r["detail"]

    def boom(settings, rec):
        raise mcp_client.MCPError(f"failed with {SECRET}")

    client.app.state.diagnostics_mcp_factory = boom
    resp = client.post("/api/diagnostics/connector/gh/test")
    assert resp.json()["ok"] is False and SECRET not in resp.text
    rows = client.get("/api/diagnostics").json()["connectors"]
    assert rows[0]["last_ok"] and rows[0]["last_error"] and SECRET not in str(rows)
    assert client.post("/api/diagnostics/connector/missing/test").status_code == 404
