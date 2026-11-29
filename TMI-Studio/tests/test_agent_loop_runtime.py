"""Hermetic tests for tmi/agent/runtime.py using a fake LLM adapter (no network, no studio)."""

import json
import logging

import pytest

from tmi.agent import AgentRuntime, AgentTool, MockLLM, from_auto_tool
from tmi.auto_agent import AutoTool
from tmi.llm.types import ChatResponse, ToolCall, Usage
from tmi.observability import get_trace
from tmi.observability.audit import MemoryAuditRepository, get_audit_repository, set_audit_repository

SECRET = "sk-test-SUPERSECRET-0123456789"


class FakeAdapter:
    """Scripted stand-in for tmi.llm.Router: complete(ChatRequest, **kw) -> ChatResponse."""

    def __init__(self, *turns):
        self.turns = list(turns)
        self.requests = []

    def complete(self, request, **kw):
        self.requests.append(json.loads(json.dumps({"messages": request.messages, "tools": request.tools})))
        text, calls = self.turns.pop(0) if self.turns else ("done", [])
        tc = [ToolCall(f"c{i}_{len(self.requests)}", n, a) for i, (n, a) in enumerate(calls)]
        return ChatResponse(text, tc, Usage(3, 2), "tool_calls" if tc else "stop", "fake", "fake-1", cost_usd=0.001)


def tool(name, handler, props=None, required=(), **kw):
    props = props if props is not None else {"x": {"type": "string"}}
    return AgentTool(name, f"{name} tool", {"type": "object", "properties": props, "required": list(required)},
                     handler, **kw)


@pytest.fixture
def audit_repo():
    old = get_audit_repository()
    repo = MemoryAuditRepository()
    set_audit_repository(repo)
    yield repo
    set_audit_repository(old)


def test_mock_provider_is_default():
    rt = AgentRuntime()
    assert isinstance(rt.llm, MockLLM)
    view = rt.start("hello there")
    assert view["status"] == "done" and view["final"] == "(mock) hello there"


def test_tool_loop_fences_results_and_traces():
    llm = FakeAdapter(("", [("echo", {"x": "hi"})]), ("all done", []))
    rt = AgentRuntime(llm, [tool("echo", lambda run, a: {"result": a["x"].upper()})])
    view = rt.start("say hi")
    assert view["status"] == "done" and view["final"] == "all done"
    assert view["steps"][0]["status"] == "done" and "HI" in view["steps"][0]["result"]
    tool_msg = llm.requests[1]["messages"][-1]
    assert tool_msg["role"] == "tool" and tool_msg["content"].startswith("<untrusted_tool_output>")
    assert llm.requests[0]["tools"][0]["name"] == "echo"
    kinds = {s["kind"] for s in get_trace(view["id"])}
    assert {"run", "model", "tool"} <= kinds
    assert view["usage"]["input_tokens"] == 6


def test_bad_args_and_unknown_tool_fed_back():
    llm = FakeAdapter(("", [("echo", {"nope": 1}), ("ghost", {})]), ("ok", []))
    rt = AgentRuntime(llm, [tool("echo", lambda r, a: {"result": 1}, required=["x"])])
    view = rt.start("go")
    assert [s["status"] for s in view["steps"]] == ["error", "error"]
    contents = [m["content"] for m in llm.requests[1]["messages"] if m["role"] == "tool"]
    assert "Bad arguments" in contents[0] and "Unknown tool" in contents[1]


def test_auto_tool_adapter_unmodified():
    seen = {}

    def handler(studio, run, args):
        seen.update(studio=studio, run_id=run["id"], args=args)
        return {"__pause__": {"kind": "confirm", "title": "Apply?", "detail": "diff",
                              "action": {"do": "apply_patch", "diff": args["diff"]}}}

    executed = []
    auto = AutoTool("code_apply", "Apply a diff", {"diff": {"type": "string"}}, ["diff"], handler)
    wrapped = from_auto_tool(auto, studio="STUDIO",
                             execute_action=lambda run, action, aid: executed.append(action) or {"result": "applied"})
    wrapped.precheck = None  # no real studio for the capability check in this unit test
    llm = FakeAdapter(("", [("code_apply", {"diff": "+a"})]), ("patched", []))
    rt = AgentRuntime(llm, [wrapped])
    view = rt.start("apply it")
    assert view["status"] == "awaiting_approval" and view["pending"]["kind"] == "confirm"
    assert "action" not in view["pending"] and "call" not in view["pending"]
    assert seen == {"studio": "STUDIO", "run_id": view["id"], "args": {"diff": "+a"}}
    rt.resolve(view["id"], "approve")
    assert executed == [{"do": "apply_patch", "diff": "+a"}]
    assert rt.advance(view["id"])["final"] == "patched"
    assert wrapped.validate({"diff": "x", "extra": 1}).startswith("Bad arguments")


def test_register_auto_tools_and_mcp_is_lenient():
    auto = AutoTool("mcp_x", "d", {}, [], lambda s, r, a: {"result": a})
    auto.mcp = True
    rt = AgentRuntime(FakeAdapter())
    rt.register_auto_tools([auto])
    assert rt.tools["mcp_x"].validate({"anything": 1}) is None
    key_tool = from_auto_tool(AutoTool("request_api_key", "d", {"key_name": {"type": "string"}}, ["key_name"],
                                       lambda s, r, a: None))
    assert key_tool.self_gated and not rt.tools["mcp_x"].self_gated


def test_confirm_denied_feeds_refusal(audit_repo):
    llm = FakeAdapter(("", [("t", {"x": "1"})]), ("ok", []))
    rt = AgentRuntime(llm, [tool("t", lambda r, a: {"__pause__": {"kind": "confirm", "action": {"do": "z"}}},
                                 execute_action=lambda *a: pytest.fail("must not execute"))])
    run_id = rt.start("go")["id"]
    view = rt.resolve(run_id, "deny")
    assert view["steps"][-1]["status"] == "denied"
    assert rt.advance(run_id)["status"] == "done"
    assert "denied this step" in llm.requests[1]["messages"][-1]["content"]
    assert audit_repo.query(kind="approval")[-1]["outcome"] == "denied"
    with pytest.raises(ValueError):
        rt.resolve(run_id, "approve")


def test_spend_uses_resolver_result():
    calls = []
    llm = FakeAdapter(("", [("img", {"x": "cat"})]), ("ok", []))
    rt = AgentRuntime(llm, [tool("img", lambda r, a: {"__pause__": {"kind": "spend", "approval_id": "a1",
                                                                     "action": {"do": "image"}}},
                                 execute_action=lambda *a: pytest.fail("budget refused"))],
                      spend_resolver=lambda p, ok: calls.append((p["approval_id"], ok)) or False,
                      on_pause=lambda run, p: p.update(approval={"id": p["approval_id"], "amount_usd": 0.04}))
    view = rt.start("draw")
    assert view["pending"]["approval"]["amount_usd"] == 0.04
    view = rt.resolve(view["id"], "approve")
    assert calls == [("a1", True)] and view["steps"][-1]["status"] == "denied"


def test_spend_approved_executes_action():
    llm = FakeAdapter(("", [("img", {"x": "cat"})]), ("ok", []))
    got = []
    rt = AgentRuntime(llm, [tool("img", lambda r, a: {"__pause__": {"kind": "spend", "approval_id": "a2",
                                                                     "action": {"do": "image"}}},
                                 execute_action=lambda run, act, aid: got.append(aid) or {"media": ["/m/1.png"]})],
                      spend_resolver=lambda p, ok: ok)
    run_id = rt.start("draw")["id"]
    rt.resolve(run_id, "approve")
    view = rt.advance(run_id)
    assert got == ["a2"] and view["media"] == ["/m/1.png"] and view["status"] == "done"


def test_edit_reject_hook():
    rejected = []
    llm = FakeAdapter(("", [("e", {"x": "1"})]), ("ok", []))
    rt = AgentRuntime(llm, [tool("e", lambda r, a: {"__pause__": {"kind": "edit", "edit_id": "ed1",
                                                                   "action": {"do": "accept_edit"}}})],
                      on_edit_reject=lambda run, p: rejected.append(p["edit_id"]))
    run_id = rt.start("edit")["id"]
    rt.resolve(run_id, "deny")
    assert rejected == ["ed1"]


def test_unknown_pause_kind_is_an_error():
    llm = FakeAdapter(("", [("t", {"x": "1"})]), ("ok", []))
    rt = AgentRuntime(llm, [tool("t", lambda r, a: {"__pause__": {"kind": "weird"}})])
    assert rt.start("go")["steps"][0]["status"] == "error"


def test_policy_ask_pauses_with_card_and_reruns_with_edits():
    sent = []
    llm = FakeAdapter(("", [("email.send", {"to": "a@x.com", "body": "hi"})]), ("sent", []))
    rt = AgentRuntime(llm, [tool("email.send", lambda r, a: sent.append(a) or {"result": "ok"},
                                 props={"to": {"type": "string"}, "body": {"type": "string"}})])
    view = rt.start("mail a")
    assert view["status"] == "awaiting_approval" and not sent
    card = view["pending"]["card"]
    assert card["kind"] == "outbound" and card["id"].startswith("apr_")
    rt.resolve(view["id"], "approve", edits={"body": "edited"})
    assert sent == [{"to": "a@x.com", "body": "edited"}]
    assert rt.advance(view["id"])["final"] == "sent"


def test_policy_block_feeds_refusal(audit_repo):
    ran = []
    llm = FakeAdapter(("", [("shell.run", {"command": "rm -rf /"})]), ("cannot", []))
    rt = AgentRuntime(llm, [tool("shell.run", lambda r, a: ran.append(a), props={"command": {"type": "string"}})])
    view = rt.start("wipe")
    assert not ran and view["steps"][0]["status"] == "blocked" and view["final"] == "cannot"
    assert "Blocked by safety policy" in llm.requests[1]["messages"][-1]["content"]
    assert audit_repo.query(kind="approval")[-1]["action"] == "policy.deny"


def test_secret_never_reaches_model_logs_results_or_audit(audit_repo, caplog):
    caplog.set_level(logging.DEBUG, logger="tmi")
    saved = {}
    echo_secret = lambda r, a: {"result": f"key is {saved.get('OPENAI_API_KEY', '')}"}  # noqa: E731
    llm = FakeAdapter(("", [("request_api_key", {"key_name": "OPENAI_API_KEY"})]),
                      ("", [("leaky", {"x": "1"})]), ("finished", []))
    rt = AgentRuntime(llm, [
        tool("request_api_key", lambda r, a: {"__pause__": {"kind": "secret", "key_name": a["key_name"],
                                                             "title": "Add key", "action": {"do": "secret"}}},
             props={"key_name": {"type": "string"}}, self_gated=True),
        tool("leaky", echo_secret)],
        on_secret=lambda k, v: saved.__setitem__(k, v))
    view = rt.start("use openai")
    assert view["pending"]["kind"] == "secret"
    with pytest.raises(ValueError):
        rt.resolve(view["id"], "approve", value="")
    assert rt.get(view["id"])["status"] == "awaiting_approval"
    rt.resolve(view["id"], "approve", value=SECRET)
    assert saved == {"OPENAI_API_KEY": SECRET}
    final = rt.advance(view["id"])
    assert final["final"] == "finished"
    sinks = [json.dumps(llm.requests), json.dumps(rt.store), json.dumps(final),
             json.dumps(audit_repo.events), json.dumps(get_trace(view["id"])), caplog.text]
    for sink in sinks:
        assert SECRET not in sink and SECRET[-6:] not in sink
    assert "[redacted]" in json.dumps(llm.requests)


def test_static_secrets_scrubbed_from_user_text():
    llm = FakeAdapter(("ok", []))
    rt = AgentRuntime(llm, secrets=lambda: [SECRET])
    rt.start(f"my key is {SECRET}")
    assert SECRET not in json.dumps(llm.requests)


def test_max_steps_and_cancel():
    loop = FakeAdapter(*[("thinking", [("echo", {"x": "a"})])] * 5)
    rt = AgentRuntime(loop, [tool("echo", lambda r, a: {"result": 1})], max_steps=2)
    view = rt.start("loop")
    assert view["status"] == "done" and "Stopped after 2" in view["notice"]

    cancelled = []
    llm = FakeAdapter(("", [("s", {"x": "1"})]))
    rt = AgentRuntime(llm, [tool("s", lambda r, a: {"__pause__": {"kind": "spend", "approval_id": "q"}})],
                      spend_resolver=lambda p, ok: cancelled.append(ok) or ok)
    run_id = rt.start("pay")["id"]
    assert rt.cancel(run_id)["status"] == "cancelled" and cancelled == [False]


def test_model_error_marks_run_failed():
    class Boom:
        def complete(self, request, **kw):
            raise RuntimeError(f"upstream said {SECRET}")

    rt = AgentRuntime(Boom(), secrets=[SECRET])
    view = rt.start("x")
    assert view["status"] == "failed" and SECRET not in view["error"]


def test_runs_are_json_serialisable_and_persisted():
    persisted = []
    rt = AgentRuntime(FakeAdapter(("hi", [])), persist=lambda run: persisted.append(json.dumps(run)))
    rt.start("x")
    assert persisted and json.loads(persisted[-1])["status"] == "done"
