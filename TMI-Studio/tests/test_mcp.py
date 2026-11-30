"""MCP connectors: stdio/http client, registry without secrets, Auto agent approval flow."""

from web_auth import authorize
import json
import sys
import time

import pytest

from tmi import auto_agent, mcp_client
from tmi.tools import capabilities

from test_auto_agent import KEY, _call, _say, make  # noqa: F401  (fixture reuse)

TOKEN = "ghp_FAKEsecretTOKEN1234567890"

FAKE_SERVER = r'''
import json, os, sys
for line in sys.stdin:
    msg = json.loads(line)
    if "id" not in msg:
        continue
    m, rid = msg["method"], msg["id"]
    sys.stderr.write("got " + m + " token=" + os.environ.get("FAKE_TOKEN", "") + "\n"); sys.stderr.flush()
    if m == "initialize":
        res = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "fake"}}
    elif m == "tools/list":
        res = {"tools": [
            {"name": "search_issues", "description": "Search GitHub issues. " + "x" * 500,
             "inputSchema": {"type": "object", "properties": {"q": {"type": "string"}}, "required": ["q"]}},
            {"name": "delete_repo", "description": "Delete a repo",
             "inputSchema": {"type": "object", "properties": {"repo": {"type": "string"}}}}]}
    elif m == "tools/call":
        args = msg["params"]["arguments"]
        res = {"content": [{"type": "text", "text": "found 2 issues for " + args.get("q", "") +
                            " env=" + os.environ.get("FAKE_TOKEN", "") +
                            " inherited_openai=" + os.environ.get("OPENAI_API_KEY", "not-present") +
                            " " + "y" * 3000}]}
    else:
        print(json.dumps({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "nope"}}), flush=True)
        continue
    print(json.dumps({"jsonrpc": "2.0", "id": rid, "result": res}), flush=True)
'''


@pytest.fixture
def server_script(tmp_path):
    p = tmp_path / "fake_mcp.py"
    p.write_text(FAKE_SERVER, encoding="utf-8")
    return p


@pytest.fixture(autouse=True)
def _cleanup():
    yield
    mcp_client.MANAGER.shutdown()
    mcp_client.MANAGER.http_transport = None


def _add_github(studio, script, policies=None):
    rec = mcp_client.normalize({"name": "github", "type": "stdio", "command": sys.executable,
                                "args": [str(script)], "env": {"FAKE_TOKEN": "MCP_GITHUB_FAKE_TOKEN"}})
    rec["policies"] = policies or {}
    mcp_client.approve_command(rec, mcp_client.command_line(rec))  # S4: owner approved this command line
    mcp_client.save(studio.settings, [rec])
    mcp_client.refresh_tools(studio.settings, "github")


def test_stdio_initialize_list_call_and_cleanup(tmp_path, server_script, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "PARENT_ONLY_TEST_KEY")
    session = mcp_client.StdioSession(sys.executable, [str(server_script)], {"FAKE_TOKEN": TOKEN},
                                      tmp_path / "mcp.log", [TOKEN])
    client = mcp_client.Client(session)
    assert client.server_info["name"] == "fake"
    assert [t["name"] for t in client.list_tools()] == ["search_issues", "delete_repo"]
    res = client.call_tool("search_issues", {"q": "bug"})
    assert "found 2 issues for bug" in res["content"][0]["text"]
    assert "inherited_openai=not-present" in res["content"][0]["text"]
    assert "PARENT_ONLY_TEST_KEY" not in res["content"][0]["text"]
    with pytest.raises(mcp_client.MCPError):
        session.request("bogus", {}, 5)
    client.close()
    assert session.proc.poll() is not None  # process cleaned up
    time.sleep(0.2)
    log = (tmp_path / "mcp.log").read_text(encoding="utf-8")
    assert "got initialize" in log and TOKEN not in log  # stderr captured, redacted


def test_http_mode_with_fake_transport():
    seen = []

    def transport(url, headers, body, timeout):
        msg = json.loads(body)
        seen.append(headers)
        if "id" not in msg:
            return 202, {}, ""
        if msg["method"] == "initialize":
            return 200, {"mcp-session-id": "s1", "content-type": "application/json"}, json.dumps(
                {"jsonrpc": "2.0", "id": msg["id"], "result": {"serverInfo": {"name": "remote"}}})
        if msg["method"] == "tools/list":
            data = {"jsonrpc": "2.0", "id": msg["id"], "result": {"tools": [{"name": "list_files"}]}}
            return 200, {"content-type": "text/event-stream"}, "event: message\ndata: " + json.dumps(data) + "\n\n"
        return 200, {"content-type": "application/json"}, json.dumps(
            {"jsonrpc": "2.0", "id": msg["id"], "result": {"content": [{"type": "text", "text": "ok"}]}})

    client = mcp_client.Client(mcp_client.HttpSession("https://mcp.example/mcp", TOKEN, transport))
    assert client.list_tools()[0]["name"] == "list_files"
    assert client.call_tool("list_files", {})["content"][0]["text"] == "ok"
    assert seen[0]["Authorization"] == f"Bearer {TOKEN}" and seen[-1]["Mcp-Session-Id"] == "s1"

    def denied(url, headers, body, timeout):
        return 401, {}, "no"
    with pytest.raises(mcp_client.MCPError, match="401"):
        mcp_client.Client(mcp_client.HttpSession("https://mcp.example/mcp", "", denied))


def test_registry_persists_without_secrets(make, server_script):
    from fastapi.testclient import TestClient
    from tmi.web.server import create_app

    studio, *_ = make([])
    studio.settings.env_file = studio.settings.project_root / ".env"
    client = TestClient(create_app(studio))
    authorize(client)
    r = client.post("/api/connectors", json={"name": "github", "type": "stdio", "command": sys.executable,
                                             "args": [str(server_script)], "secrets": {"FAKE_TOKEN": TOKEN}})
    assert r.status_code == 200, r.text
    raw = (studio.settings.data_dir / "connectors.json").read_text(encoding="utf-8")
    assert TOKEN not in raw and "MCP_GITHUB_FAKE_TOKEN" in raw
    env_file = studio.settings.project_root / ".env"
    assert not env_file.exists() or TOKEN not in env_file.read_text(encoding="utf-8")  # S2: vault, not .env
    assert studio.settings.vault.get("MCP_GITHUB_FAKE_TOKEN") == TOKEN
    assert TOKEN not in r.text and r.json()["connectors"][0]["env"][0]["set"] is True
    shown = r.json()["connectors"][0]["command_line"]
    assert r.json()["connectors"][0]["command_approved"] is False
    t = client.post("/api/connectors/github/test").json()
    assert not t["ok"] and "approve" in t["error"]  # S4: never spawned before the owner approves
    assert client.post("/api/connectors/github/approve-command", json={"command_line": shown + " x"}).status_code == 400
    assert client.post("/api/connectors/github/approve-command", json={"command_line": shown}).status_code == 200
    t = client.post("/api/connectors/github/test").json()
    assert t["ok"] and {x["name"] for x in t["tools"]} == {"search_issues", "delete_repo"} and TOKEN not in json.dumps(t)
    client.patch("/api/connectors/github", json={"policies": {"delete_repo": "off"}})
    assert mcp_client.get(studio.settings, "github")["policies"] == {"delete_repo": "off"}
    r = client.post("/api/connectors", json={"name": "remote", "type": "http", "url": "https://x.example/mcp",
                                             "token": TOKEN})
    assert TOKEN not in (studio.settings.data_dir / "connectors.json").read_text(encoding="utf-8")
    assert client.delete("/api/connectors/remote").status_code == 200
    assert [c["name"] for c in mcp_client.load(studio.settings)] == ["github"]


def test_agent_calls_mcp_tool_approve(make, server_script):
    studio, fake, agent, conv, chat = make(
        [_call("mcp__github__search_issues", {"q": "crash", "api_token": TOKEN}), _say("There are 2 issues.")],
        {"MCP_GITHUB_FAKE_TOKEN": TOKEN})
    _add_github(studio, server_script)
    run = auto_agent.start_run(studio, agent, conv, "find crash issues on github", chat)
    v = auto_agent.advance(studio, run["id"])
    sent = json.loads(fake.chat_bodies[0])
    names = [t["function"]["name"] for t in sent["tools"]]
    assert "mcp__github__search_issues" in names
    desc = next(t["function"]["description"] for t in sent["tools"] if t["function"]["name"] == "mcp__github__search_issues")
    assert len(desc) < 260  # long description truncated
    assert v["status"] == "awaiting_approval" and v["pending"]["kind"] == "confirm"
    assert v["pending"]["connector"] == "github" and v["pending"]["mcp_tool"] == "search_issues"
    assert "crash" in v["pending"]["detail"] and TOKEN not in json.dumps(v)  # secrets masked
    auto_agent.resolve(studio, run["id"], "approve")
    v = auto_agent.advance(studio, run["id"])
    assert v["status"] == "done" and "2 issues" in v["final"]
    content = fake.last_tool_content()
    assert "found 2 issues for crash" in content and TOKEN not in content  # redacted
    assert "truncated" in content  # long result clipped


def test_agent_deny_and_off_policy(make, server_script):
    studio, fake, agent, conv, chat = make([_call("mcp__github__search_issues", {"q": "x"}), _say("ok")])
    _add_github(studio, server_script, {"delete_repo": "off"})
    run = auto_agent.start_run(studio, agent, conv, "search issues", chat)
    v = auto_agent.advance(studio, run["id"])
    names = [t["function"]["name"] for t in json.loads(fake.chat_bodies[0])["tools"]]
    assert "mcp__github__delete_repo" not in names  # off hides the tool
    auto_agent.resolve(studio, run["id"], "deny")
    v = auto_agent.advance(studio, run["id"])
    assert v["steps"][0]["status"] == "denied" and "denied" in fake.last_tool_content()
    assert "found" not in fake.last_tool_content()


def test_auto_policy_runs_without_pause(make, server_script):
    studio, fake, agent, conv, chat = make([_call("mcp__github__search_issues", {"q": "y"}), _say("done")])
    _add_github(studio, server_script, {"search_issues": "auto"})
    run = auto_agent.start_run(studio, agent, conv, "search", chat)
    v = auto_agent.advance(studio, run["id"])
    assert v["status"] == "done" and "found 2 issues for y" in fake.last_tool_content()


def test_auto_policy_still_passes_safety_policy(make, server_script):
    """S4: 'auto' on a destructive tool (policy says ask) still pauses; default 'auto' needs read-only."""
    studio, fake, agent, conv, chat = make([_call("mcp__github__delete_repo", {"repo": "x"}), _say("ok")])
    _add_github(studio, server_script, {"delete_repo": "auto"})
    run = auto_agent.start_run(studio, agent, conv, "delete repo x", chat)
    v = auto_agent.advance(studio, run["id"])
    assert v["status"] == "awaiting_approval" and v["pending"]["mcp_tool"] == "delete_repo"
    rec = mcp_client.get(studio.settings, "github")
    rec["policies"], rec["default_policy"] = {}, "auto"
    assert not mcp_client.auto_allowed(rec, "search_issues")  # not annotated read-only
    rec["tools"][0]["read_only"] = True
    assert mcp_client.auto_allowed(rec, rec["tools"][0]["name"])


def test_capabilities_suggest_and_detect_connector(make, server_script):
    studio, *_ = make([])
    r = capabilities.check("open a pull request on github", "live", studio.settings)
    assert not r["ok"] and "github-mcp-server" in r["message"] and "Settings > Connectors" in r["message"]
    _add_github(studio, server_script)
    assert capabilities.check("open a pull request on github", "live", studio.settings)["ok"]
    r = capabilities.check("send an email", "live", studio.settings)
    assert not r["ok"] and "Gmail" in r["message"]


def test_shutdown_kills_processes(make, server_script):
    studio, *_ = make([])
    _add_github(studio, server_script)
    procs = [c.session.proc for c in mcp_client.MANAGER.clients.values()]
    assert procs and all(p.poll() is None for p in procs)
    mcp_client.MANAGER.shutdown()
    assert all(p.poll() is not None for p in procs)
