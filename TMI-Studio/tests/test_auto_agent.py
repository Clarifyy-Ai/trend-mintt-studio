"""Auto chat agent: the model picks tools; paid steps, terminal and patches stay owner-gated."""

import base64
import json

import pytest

from tmi import auto_agent
from tmi.http_client import HttpResponse
from tmi.studio import Studio

KEY = "sk-fake-secret-key-123456"
PNG = base64.b64encode(b"\x89PNG\r\n\x1a\nfakeimage").decode()


def _call(name, args, cid="call_1"):
    return {"role": "assistant", "content": None, "tool_calls": [
        {"id": cid, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}


def _say(text):
    return {"role": "assistant", "content": text}


class Fake:
    """Scripted OpenAI chat replies; records every request body."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.chat_bodies, self.other = [], []

    def __call__(self, method, url, headers, body, timeout):
        if url.endswith("/chat/completions"):
            self.chat_bodies.append(body.decode() if isinstance(body, bytes) else str(body))
            message = self.replies.pop(0)
            return HttpResponse(200, {}, json.dumps({"choices": [{"message": message}],
                                                      "usage": {"prompt_tokens": 50, "completion_tokens": 10}}).encode())
        self.other.append(url)
        if "images" in url:
            return HttpResponse(200, {}, json.dumps({"data": [{"b64_json": PNG}]}).encode())
        raise AssertionError(f"unexpected request {url}")

    def last_tool_content(self):
        msgs = json.loads(self.chat_bodies[-1])["messages"]
        return [m["content"] for m in msgs if m["role"] == "tool"][-1]


@pytest.fixture
def make(tmp_path):
    made = []

    def _make(replies, extra=None):
        fake = Fake(replies)
        env = {"TMI_PROVIDER_MODE": "live", "OPENAI_API_KEY": KEY, "TMI_OLLAMA_FALLBACK": "0", **(extra or {})}
        studio = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False,
                             environ=env, transport=fake)
        made.append(studio)
        agent = studio.db.get_agent(studio.active_agent()["id"])
        agent = studio.db.update_agent(agent["id"], {"enabled_tools":
            agent["enabled_tools"] + ",terminal,code,browser,mcp"})
        row = studio.gate.request_spend(provider="openai", operation="chat", amount_usd=0.5)
        studio.gate.grant(row["id"])
        conv = studio.db.active_conversation_id(agent["id"])
        return studio, fake, agent, conv, row["id"]

    yield _make
    for studio in made:
        studio.close()


def test_image_pause_approve_resume_renders_media(make):
    studio, fake, agent, conv, chat = make([_call("generate_image", {"prompt": "temple at sunset"}),
                                            _say("Here is your temple image.")])
    run = auto_agent.start_run(studio, agent, conv, "make an image of a temple at sunset", chat)
    v = auto_agent.advance(studio, run["id"])
    assert v["status"] == "awaiting_approval" and v["pending"]["kind"] == "spend"
    assert "action" not in v["pending"] and not fake.other  # nothing paid yet
    approval_id = v["pending"]["approval"]["id"]
    auto_agent.resolve(studio, run["id"], "approve")
    v = auto_agent.advance(studio, run["id"])
    assert v["status"] == "done" and "temple image" in v["final"]
    assert v["media"] and v["media"][0].startswith("/media/") and v["media"][0].endswith(".png")
    assert v["steps"][0]["name"] == "generate_image" and v["steps"][0]["status"] == "done"
    assert studio.db.get_approval(approval_id)["status"] == "consumed"
    assert studio.db.get_approval(chat)["status"] == "consumed"
    with studio.db.message_scope(conv):
        last = studio.db.messages(agent["id"], 5)[-1]
    assert last["role"] == "assistant" and "/media/" in last["content"]


def test_deny_path_never_calls_paid_api(make):
    studio, fake, agent, conv, chat = make([_call("generate_image", {"prompt": "x"}), _say("Okay, skipped.")])
    run = auto_agent.start_run(studio, agent, conv, "draw a cat", chat)
    v = auto_agent.advance(studio, run["id"])
    approval_id = v["pending"]["approval"]["id"]
    auto_agent.resolve(studio, run["id"], "deny")
    v = auto_agent.advance(studio, run["id"])
    assert v["status"] == "done" and v["steps"][0]["status"] == "denied"
    assert studio.db.get_approval(approval_id)["status"] == "denied"
    assert not fake.other and "denied" in fake.last_tool_content()


def test_external_approval_is_picked_up(make):
    studio, fake, agent, conv, chat = make([_call("generate_image", {"prompt": "x"}), _say("done")])
    run = auto_agent.start_run(studio, agent, conv, "image please", chat)
    v = auto_agent.advance(studio, run["id"])
    studio.gate.grant(v["pending"]["approval"]["id"])  # approved from the global approval bar
    assert auto_agent.sync_external(studio, run["id"]) == "approve"


def test_terminal_is_only_proposed(make):
    studio, fake, agent, conv, chat = make([
        _call("run_terminal_command", {"command": "Get-ChildItem $HOME\\Downloads", "reason": "list files"}),
        _say("Approve the command to see your Downloads.")])
    run = auto_agent.start_run(studio, agent, conv, "list files in my Downloads", chat)
    v = auto_agent.advance(studio, run["id"])
    assert v["status"] == "done"
    term = v["steps"][0]["ui"]["terminal"]
    assert term["status"] not in ("done", "running", "approved") and "exit_code" not in term or term.get("exit_code") is None
    assert "awaiting user approval" in fake.last_tool_content()
    names = {t.name for t in auto_agent.tools_for(agent)}
    assert "terminal_approve" not in names and "terminal_run" not in names


def test_missing_key_relays_capability_message(make):
    studio, fake, agent, conv, chat = make([_call("generate_video", {"prompt": "waves"}),
                                            _say("I can't make videos yet — add RUNWAY_API_KEY.")])
    run = auto_agent.start_run(studio, agent, conv, "make a video of waves", chat)
    v = auto_agent.advance(studio, run["id"])
    assert v["status"] == "done" and v["pending"] is None
    content = fake.last_tool_content()
    assert "Can't" in content and "RUNWAY_API_KEY" in content
    assert v["steps"][0]["status"] == "error"


def test_multi_tool_sequence_truncation_and_secret_redaction(make, tmp_path):
    from tmi import code_workspace

    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "big.py").write_text("x = 1\n" * 2000 + f"KEY = '{KEY}'\n", encoding="utf-8")
    (proj / "secret.py").write_text(f"API = '{KEY}'\n", encoding="utf-8")
    studio, fake, agent, conv, chat = make([
        _call("code_workspace", {"root": str(proj)}, "a"),
        _call("code_read", {"path": "secret.py"}, "b"),
        _call("code_read", {"path": "big.py"}, "c"),
        _say("Read both files.")])
    code_workspace.open_workspace(proj, studio.settings)
    run = auto_agent.start_run(studio, agent, conv, f"read my files, my key is {KEY}", chat)
    v = auto_agent.advance(studio, run["id"])
    assert v["status"] == "done" and [s["name"] for s in v["steps"]] == ["code_workspace", "code_read", "code_read"]
    for body in fake.chat_bodies:
        assert KEY not in body
    assert len(fake.last_tool_content()) <= auto_agent.RESULT_LIMIT + 40
    assert "truncated" in fake.last_tool_content()


def test_patch_needs_owner_confirmation(make, tmp_path):
    from tmi import code_workspace

    proj = tmp_path / "p2"
    proj.mkdir()
    (proj / "a.py").write_text("x = 1\n", encoding="utf-8")
    diff = "--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n"
    studio, fake, agent, conv, chat = make([
        _call("code_workspace", {"root": str(proj)}, "a"),
        _call("code_apply_patch", {"diff": diff, "approved": True}, "b"),
        _say("Patched.")])
    code_workspace.open_workspace(proj, studio.settings)
    run = auto_agent.start_run(studio, agent, conv, "fix a.py", chat)
    v = auto_agent.advance(studio, run["id"])
    assert v["status"] == "done"  # bad args (approved) rejected; nothing applied
    assert (proj / "a.py").read_text() == "x = 1\n"

    studio2, fake2, agent2, conv2, chat2 = make([
        _call("code_workspace", {"root": str(proj)}, "a"),
        _call("code_apply_patch", {"diff": diff}, "b"), _say("Patched.")])
    code_workspace.open_workspace(proj, studio2.settings)
    run = auto_agent.start_run(studio2, agent2, conv2, "fix a.py", chat2)
    v = auto_agent.advance(studio2, run["id"])
    assert v["status"] == "awaiting_approval" and v["pending"]["kind"] == "confirm"
    assert (proj / "a.py").read_text() == "x = 1\n"
    auto_agent.resolve(studio2, run["id"], "approve")
    v = auto_agent.advance(studio2, run["id"])
    assert v["status"] == "done" and (proj / "a.py").read_text() == "x = 2\n"


def test_web_endpoints_gate_then_run(make):
    from fastapi.testclient import TestClient
    from tmi.web.server import create_app

    studio, fake, agent, conv, _ = make([_call("generate_image", {"prompt": "x"}), _say("ok")])
    with TestClient(create_app(studio)) as c:
        assert c.get("/").status_code == 200  # establish the app's local session cookie
        r = c.post(f"/api/conversations/{conv}/auto", json={"text": "make an image"}).json()
        assert r["status"] == "approval_required"
        assert c.post(f"/api/approvals/{r['approval']['id']}/approve").status_code == 200
        changed = c.post(f"/api/conversations/{conv}/auto", json={"text": "make another image",
                                                                   "approval_id": r["approval"]["id"]})
        assert changed.status_code == 400 and not fake.chat_bodies and not fake.other
        r = c.post(f"/api/conversations/{conv}/auto", json={"text": "make an image",
                                                            "approval_id": r["approval"]["id"]}).json()
        assert r["status"] == "queued" and r["run_id"]
        auto_agent.advance(studio, r["run_id"])
        v = c.get(f"/api/auto/runs/{r['run_id']}").json()
        assert v["status"] == "awaiting_approval"
        assert c.post(f"/api/auto/runs/{r['run_id']}/resolve", json={"decision": "deny"}).status_code == 200
        auto_agent.advance(studio, r["run_id"])
        assert c.get(f"/api/auto/runs/{r['run_id']}").json()["status"] == "done"
