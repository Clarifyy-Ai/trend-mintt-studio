"""Parity: scripted conversations through the single engine (v2 AgentRuntime) must produce the same
view() field by field (ids normalised) as the removed v1 loop did. The v1 views were recorded into
``tests/fixtures/agent_v1_golden.json`` just before v1 was deleted (SECURITY_AUDIT S1)."""

import json
import re
from pathlib import Path

import pytest

from tmi import auto_agent
from tmi.agent import AgentRuntime, AgentTool, MockLLM
from tmi.agent import studio as v2
from tmi.llm.types import ChatResponse, Usage
from tmi.studio import Studio

from test_auto_agent import KEY, Fake, _call, _say

VIEW_KEYS = {"id", "status", "steps", "pending", "final", "media", "error", "notice", "stream_text"}


def _norm(value):
    text = json.dumps(value, sort_keys=True, default=str)
    text = re.sub(r"[0-9a-f]{12,32}", "<id>", text)
    text = re.sub(r"_\d{6}_[0-9a-f]{6}_", "_<ts>_", text)  # generated media file names
    text = re.sub(r"\d{4}-\d\d-\d\dT[\d:.]+(\+00:00|Z)?", "<time>", text)
    text = re.sub(r"\d{4}-\d\d-\d\d", "<date>", text)  # dated media folders, e.g. media/images/2026-11-30
    return json.loads(text)


@pytest.fixture
def run_engine(tmp_path, monkeypatch):
    made = []

    def _run(engine, replies, text, decisions=(), extra_tools="", env=None, values=()):
        assert engine == "v2", "v1 was removed"
        fake = Fake(replies)
        base = tmp_path / engine / str(len(made))
        studio = Studio.open(project=base, data_path=base / "data", use_process_env=False, transport=fake,
                             environ={"TMI_PROVIDER_MODE": "live", "OPENAI_API_KEY": KEY,
                                      "TMI_OLLAMA_FALLBACK": "0", **(env or {})})
        made.append(studio)
        agent = studio.db.get_agent(studio.active_agent()["id"])
        agent = studio.db.update_agent(agent["id"], {"enabled_tools": agent["enabled_tools"] + extra_tools})
        row = studio.gate.request_spend(provider="openai", operation="chat", amount_usd=0.5)
        studio.gate.grant(row["id"])
        conv = studio.db.active_conversation_id(agent["id"])
        run = auto_agent.start_run(studio, agent, conv, text, row["id"])
        assert run.get("engine") == engine
        views = [auto_agent.advance(studio, run["id"])]
        values = list(values)
        for d in decisions:
            auto_agent.resolve(studio, run["id"], d, values.pop(0) if values else None)
            views.append(auto_agent.advance(studio, run["id"]))
        return studio, fake, views

    yield _run
    for s in made:
        s.close()


SCENARIOS = {
    "plain_answer": dict(replies=[_say("Hello!")], text="hi"),
    "image_approve": dict(replies=[_call("generate_image", {"prompt": "temple"}), _say("Here it is.")],
                          text="make an image of a temple", decisions=["approve"]),
    "image_deny": dict(replies=[_call("generate_image", {"prompt": "cat"}), _say("Skipped.")],
                       text="draw a cat", decisions=["deny"]),
    "terminal_proposed": dict(replies=[_call("run_terminal_command", {"command": "dir", "reason": "list"}),
                                       _say("Approve to run it.")], text="list files", extra_tools=",terminal"),
    "bad_args_and_unknown": dict(replies=[_call("generate_image", {"nope": 1}), _call("ghost_tool", {}),
                                          _say("ok")], text="please do something"),
    "secret_skip": dict(replies=[_call("request_api_key", {"key_name": "ELEVENLABS_API_KEY", "reason": "voice"}),
                                 _say("No key, fine.")], text="hello there", decisions=["deny"]),
    "secret_saved": dict(replies=[_call("request_api_key", {"key_name": "ELEVENLABS_API_KEY", "reason": "voice"}),
                                  _say("Saved, thanks.")], text="hello there", decisions=["approve"],
                         values=["el-secret-value-987654"]),
    "max_turns": dict(replies=[_call("check_capabilities", {"request": "x"}, f"m{i}") for i in range(8)],
                      text="loop forever"),
}

# Known, intentional v2 differences (see report): a skipped secret card stays "denied" in v2 (v1 flips it to "error").
KNOWN_GAPS = {"secret_skip": {"steps"}}


GOLDEN = json.loads((Path(__file__).parent / "fixtures" / "agent_v1_golden.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_view_parity(run_engine, name):
    sc = SCENARIOS[name]
    views1, calls1 = GOLDEN[name]["views"], GOLDEN[name]["chat_calls"]
    _, fake2, views2 = run_engine("v2", **sc)
    assert len(views1) == len(views2)
    for a, b in zip(views1, views2):
        assert set(a) == set(b) == VIEW_KEYS
        for key in sorted(VIEW_KEYS - KNOWN_GAPS.get(name, set())):
            assert _norm(a[key]) == _norm(b[key]), f"{name}: view[{key!r}] differs"
    assert calls1 == len(fake2.chat_bodies)
    for body in fake2.chat_bodies:
        assert KEY not in body and "el-secret-value-987654" not in body


def test_secret_never_in_v2_run_or_views(run_engine):
    sc = SCENARIOS["secret_saved"]
    studio, _, views = run_engine("v2", **sc)
    assert "el-secret-value-987654" not in json.dumps(views)
    run = auto_agent.RUNS[views[-1]["id"]]
    assert "el-secret-value-987654" not in json.dumps(run, default=str)
    assert studio.settings.key("ELEVENLABS_API_KEY") == "el-secret-value-987654"


def test_v2_task_records_and_chat_approval(run_engine):
    from tmi import task_records as tr

    studio, _, views = run_engine("v2", **SCENARIOS["image_approve"])
    run = auto_agent.RUNS[views[-1]["id"]]
    rec = tr.store_for(run["data_dir"]).get(run["id"])
    assert rec["status"] in ("COMPLETED", "VERIFIED", tr.final_status(run.get("evidence") or []))
    assert run.get("evidence")
    assert studio.db.get_approval(run["chat_approval"])["status"] == "consumed"


def test_v2_sync_external(run_engine):
    studio, _, views = run_engine("v2", replies=[_call("generate_image", {"prompt": "x"}), _say("ok")], text="img")
    studio.gate.grant(views[0]["pending"]["approval"]["id"])
    assert auto_agent.sync_external(studio, views[0]["id"]) == "approve"


def test_v2_memory_context_logging_and_tools(run_engine):
    studio, fake, views = run_engine("v2", replies=[_call("recall", {"query": "tea"}), _say("You like tea.")],
                                     text="remember that I prefer green tea")
    assert views[-1]["status"] == "done"
    store = v2.memory_v2(studio)
    assert store.search_transcripts("green tea")
    assert views[-1]["steps"][0]["name"] == "recall"
    tools = [t["function"]["name"] for t in json.loads(fake.chat_bodies[0])["tools"]]
    assert {"recall", "search_transcripts"} <= set(tools)


def test_v2_memory_block_injected(run_engine, tmp_path):
    studio, fake, _ = run_engine("v2", replies=[_say("a")], text="hello")
    v2.memory_v2(studio).add_fact("The owner likes masala chai", "preference")
    agent = studio.active_agent()
    run = auto_agent.start_run(studio, agent, studio.db.active_conversation_id(agent["id"]), "what chai do I like",
                               auto_agent.RUNS[next(iter(dict.keys(auto_agent.RUNS)))]["chat_approval"])
    assert "masala chai" in run["transcript"][0]["content"]


def test_engine_setting(tmp_path):
    studio = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False, environ={})
    try:
        assert v2.engine(studio) == "v2"
        with pytest.raises(ValueError, match="removed"):
            v2.set_engine(studio, "v1")  # S1: the policy-free loop cannot be re-enabled
        (tmp_path / "data" / "agent_runtime.json").write_text('{"engine": "v1"}', encoding="utf-8")
        assert v2.engine(studio) == "v2"  # a stale v1 setting is ignored
        with pytest.raises(ValueError):
            v2.set_engine(studio, "v3")
        assert isinstance(v2.studio_router(studio), MockLLM)  # mock mode: no network, ever
    finally:
        studio.close()


def test_router_built_from_settings_in_live_mode(tmp_path):
    from tmi.llm.router import Router

    studio = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False,
                         environ={"TMI_PROVIDER_MODE": "live", "OPENAI_API_KEY": KEY}, transport=Fake([]))
    try:
        router = v2.studio_router(studio)
        assert isinstance(router, Router) and router.adapter("openai").available()
    finally:
        studio.close()


def test_runtime_streams_tokens_secret_free():
    secret = "sk-stream-SECRET-123456789"

    class Streamer:
        def complete(self, request, on_token=None, **kw):
            assert request.stream
            for part in ("Hel", "lo ", secret[:8], secret[8:], " bye"):
                on_token(part)
            return ChatResponse("Hello bye", [], Usage(1, 1), "stop", "fake", "f")

    rt = AgentRuntime(Streamer(), secrets=[secret], stream=True)
    view = rt.start("x")
    assert view["stream_text"].startswith("Hello") and secret not in view["stream_text"]


def test_runtime_code_mode_view_fields():
    rt = AgentRuntime(MockLLM())
    view = rt.start("x", advance=False)
    run = rt.get(view["id"])
    run.update(mode="code", plan=["a"], test_runs=2, tests_passed=True, max_iterations=5)
    v = rt.view(run)
    assert v["mode"] == "code" and v["plan"] == ["a"] and v["test_runs"] == 2 and v["tests_passed"] is True


def test_runtime_hooks_called():
    seen = []
    hooks = {k: (lambda *a, k=k: seen.append(k)) for k in
             ("before_call", "before_execute", "after_result", "on_done")}
    llm = MockLLM([{"tool_calls": [{"name": "t", "arguments": {}}]}, {"text": "fin"}])
    rt = AgentRuntime(llm, [AgentTool("t", "t", {"type": "object", "properties": {}}, lambda r, a: {"ok": 1})],
                      hooks=hooks)
    assert rt.start("go")["final"] == "fin"
    assert seen == ["before_call", "before_execute", "after_result", "on_done"]
