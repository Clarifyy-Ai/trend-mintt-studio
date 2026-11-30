"""Studio engine v2: ``tmi.auto_agent`` runs driven by :class:`AgentRuntime`.

The run dict stays the legacy one (same ``RUNS`` store, same ``_persist`` file, same ``view()``), so
the web layer and saved runs are unchanged. The runtime adds ``messages``/``ctx``/``usage`` to it and
drives the loop; every legacy side effect is a hook:

    task records + _verify evidence   before_call / before_execute / after_result / on_pause / on_resolve / on_done
    _preflight_block (_askable_key)   auto_agent._preflight_gate before the first turn (missing keys are
                                      left to request_api_key in chat)
    _consume_chat_approval            on_done / on_error via auto_agent._finish / _settle_cancelled
    streaming tokens                  StudioLLM -> auto_agent._model_turn (gate + StreamRedactor + fallback)
    code mode                         before_turn (iteration cap), StudioLLM (final turn, compaction)
    sync_external                     unchanged: reads run["pending"]["approval_id"]
    agent_runtime.dispatch tools      wrapped as AgentTool
    memory / skills                   tmi.memory MemoryStore + tmi.skills SkillRegistry (context, tools, logging)

Engine: v2 is the only engine. The legacy v1 loop was removed (SECURITY_AUDIT S1: it skipped the
PolicyEngine and untrusted-output fencing). A stale ``TMI_AGENT_RUNTIME=v1`` / ``agent_runtime.json``
value is ignored with a warning; ``set_engine("v1")`` is refused.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

from tmi.agent.runtime import AgentRuntime, AgentTool, MockLLM, from_auto_tool, studio_hooks
from tmi.llm.types import ChatResponse, ToolCall, Usage

ENGINES = ("v2",)
REMOVED_ENGINES = ("v1",)
DEFAULT_ENGINE = "v2"
_FILE = "agent_runtime.json"


# ---------------------------------------------------------------- engine setting
def engine(studio) -> str:
    """Always "v2". A configured "v1" (env / settings / agent_runtime.json) is ignored and logged."""
    value = getattr(studio.settings, "agent_runtime", None) or os.environ.get("TMI_AGENT_RUNTIME", "")
    if not value:
        try:
            value = json.loads((Path(studio.settings.data_dir) / _FILE).read_text(encoding="utf-8")).get("engine", "")
        except (OSError, ValueError, AttributeError):
            value = ""
    value = str(value).strip().lower()
    if value in REMOVED_ENGINES:
        import logging
        logging.getLogger("tmi.agent").warning("agent engine %r was removed; using v2 (policy + fencing)", value)
    return DEFAULT_ENGINE


def set_engine(studio, value: str) -> None:
    if value in REMOVED_ENGINES:
        raise ValueError(f"agent engine {value!r} was removed: it bypassed the safety policy. Only v2 is available.")
    if value not in ENGINES:
        raise ValueError(f"agent_runtime must be one of {ENGINES}")
    from tmi.tools.code_assist import atomic_write_json
    atomic_write_json(Path(studio.settings.data_dir) / _FILE, {"engine": value})


# ---------------------------------------------------------------- tmi.llm router
def studio_router(studio):
    """A tmi.llm Router over the studio's keys. Mock unless provider_mode is "live" (spend gate stays mock-first)."""
    if getattr(studio.settings, "provider_mode", "mock") != "live":
        return MockLLM()
    from tmi.llm.router import Router
    return Router(studio.settings, getattr(studio, "transport", None),
                  stream_transport=getattr(studio, "stream_transport", None),
                  allow_local=bool(getattr(studio.settings, "ollama_fallback", True)))


class StudioLLM:
    """Model adapter that runs one turn through auto_agent._model_turn: the spend gate (run_free /
    run_metered with the chat approval), streaming into run["tokens"], and the Ollama fallback."""

    wants_run = True

    def __init__(self, studio, tools: list):
        self.studio, self.tools = studio, tools

    def complete(self, request, *, run: dict, **_kw) -> ChatResponse:
        from tmi import auto_agent
        from tmi.streaming import RunCancelled

        if run.get("cancel"):
            raise RunCancelled()
        max_turns = run.get("max_turns", auto_agent.MAX_MODEL_TURNS)
        final = run["turns"] == max_turns - 1 or (run.get("mode") == "code" and bool(run.get("tests_passed")))
        run["transcript"] = to_transcript(request.messages)
        if run.get("mode") == "code":
            from tmi import code_workspace
            code_workspace.compact_transcript(run)
        result = auto_agent._model_turn(self.studio, run, self.tools, final)
        calls = [] if final else list(result.get("calls") or [])[:auto_agent.MAX_CALLS_PER_TURN]
        turn = run["turns"] + 1
        tool_calls = [ToolCall(c.get("id") or f"c{turn}_{i}", c.get("name", ""), c.get("arguments"))
                      for i, c in enumerate(calls)]
        usage = result.get("usage") or {}
        return ChatResponse(result.get("text") or "", tool_calls,
                            Usage(int(usage.get("prompt_tokens", 0) or 0), int(usage.get("completion_tokens", 0) or 0)),
                            "tool_calls" if tool_calls else "stop", run.get("provider", ""), "", cost_usd=0.0)


def to_transcript(messages: list[dict]) -> list[dict]:
    """Runtime messages -> the legacy transcript that auto_agent._render understands."""
    out = []
    for m in messages:
        role = m.get("role")
        if role == "assistant" and m.get("tool_calls"):
            out.append({"role": "calls", "text": m.get("content") or "", "calls": [
                {"id": c["id"], "name": c["name"], "arguments": c.get("arguments")} for c in m["tool_calls"]]})
        elif role == "tool":
            out.append({"role": "tool", "id": m.get("tool_call_id", ""), "name": m.get("name", ""),
                        "content": m.get("content", "")})
        else:
            out.append({"role": role, "content": m.get("content") or ""})
    return out


def from_transcript(transcript: list[dict]) -> list[dict]:
    out = []
    for t in transcript:
        if t["role"] == "calls":
            out.append({"role": "assistant", "content": t.get("text", ""), "tool_calls": t["calls"]})
        elif t["role"] == "tool":
            out.append({"role": "tool", "tool_call_id": t["id"], "name": t["name"], "content": t["content"]})
        else:
            out.append({"role": t["role"], "content": t["content"]})
    return out


# ---------------------------------------------------------------- memory + skills
_STORES: dict[str, Any] = {}
_STORE_LOCK = threading.Lock()


def memory_v2(studio):
    """The one memory store for this data dir (shared with /api/memory, /api/v1/memory, memory_* tools)."""
    from tmi.memory.unified import store_for
    return store_for(studio.settings.data_dir)


def skills_v2(studio):
    from tmi.skills.registry import SkillRegistry
    key = "skills:" + str(Path(studio.settings.data_dir))
    with _STORE_LOCK:
        if key not in _STORES:
            builtin = Path(studio.settings.project_root) / "skills"
            _STORES[key] = SkillRegistry(Path(studio.settings.data_dir) / "skills",
                                         builtin_dir=builtin if builtin.is_dir() else None)
        return _STORES[key]


def _memory_on(studio) -> bool:
    from tmi import auto_agent
    return auto_agent.memory_enabled(studio)


def context_text(studio, query: str, bot: str = "") -> str:
    parts = []
    if _memory_on(studio):
        try:
            block = memory_v2(studio).context_block(query)
            if block:
                parts.append(block)
        except Exception:  # noqa: BLE001 - memory never breaks chat
            pass
    try:
        index = skills_v2(studio).index_text(bot=bot or None)
        if index:
            parts.append("Skills you can use (ask for one by name):\n" + index)
    except Exception:  # noqa: BLE001
        pass
    return "\n\n".join(parts)


def memory_tools(studio) -> list[AgentTool]:
    def recall(run, args):
        if not _memory_on(studio):
            return {"error": "Memory is turned off in Settings > Memory."}
        rows = memory_v2(studio).recall(str(args.get("query") or ""), limit=8)
        return {"results": [{"id": r["id"], "text": r["text"], "category": r["category"]} for r in rows]}

    def search(run, args):
        if not _memory_on(studio):
            return {"error": "Memory is turned off in Settings > Memory."}
        rows = memory_v2(studio).search_transcripts(str(args.get("query") or ""), 10)
        return {"results": [{"conversation_id": r["conversation_id"], "role": r["role"],
                             "text": str(r["text"])[:300], "ts": r["ts"]} for r in rows]}

    q = {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}
    return [AgentTool("recall", "Recall saved facts about the user relevant to a query.", q, recall, self_gated=True),
            AgentTool("search_transcripts", "Search past conversation transcripts.", q, search, self_gated=True)]


def _after_run_memory(studio, run) -> None:
    if not _memory_on(studio):
        return
    try:
        store = memory_v2(studio)
        text = run.get("request_text") or ""
        store.log_message(run["conv_id"], "user", text)
        if run.get("final"):
            store.log_message(run["conv_id"], "assistant", run["final"])
        # "remember that ..." facts were already saved (secret-refusing) when the run was created.
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------- run adoption + tools
def adopt(studio, run: dict) -> dict:
    """Mark a freshly created legacy run as v2 and inject memory/skills context."""
    from tmi import auto_agent

    run["engine"] = "v2"
    agent = studio.db.get_agent(run["agent_id"]) or {}
    extra = context_text(studio, run.get("request_text") or "", str(agent.get("id") or ""))
    if extra and run.get("transcript"):
        run["transcript"][0]["content"] = auto_agent._clean(studio, extra) + "\n\n" + run["transcript"][0]["content"]
    run.setdefault("ctx", {"agent_id": run["agent_id"], "conv_id": run["conv_id"], "bot_id": run["agent_id"]})
    run.setdefault("usage", {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0})
    run.setdefault("fallbacks", [])
    auto_agent._persist(run, studio)
    return run


def _dispatch_tool(studio, t) -> AgentTool:
    from tmi import agent_runtime

    def handler(run, args):
        agent = studio.db.get_agent(run["agent_id"])
        with studio.db.message_scope(run["conv_id"]):
            return agent_runtime.dispatch(studio, agent, t.name, args)

    return AgentTool(t.name, t.description, t.schema(), handler, strict=False, self_gated=True)


def _tools(studio, run) -> tuple[list, list[AgentTool]]:
    from tmi import auto_agent

    agent = studio.db.get_agent(run["agent_id"])
    legacy = auto_agent.tools_for(agent, run, studio)
    wrapped = [from_auto_tool(t, studio, self_gated=True) if isinstance(t, auto_agent.AutoTool)
               else _dispatch_tool(studio, t) for t in legacy]
    if run.get("mode") != "code":
        names = {t.name for t in wrapped}
        wrapped += [t for t in memory_tools(studio) if t.name not in names]
    return legacy, wrapped


class _Offer:
    """Duck-types the legacy tool shape (_provider_step) for a runtime-only AgentTool."""

    def __init__(self, tool: AgentTool):
        self.name, self.description, self._params = tool.name, tool.description, tool.parameters
        self.fields = self._params.get("properties") or {}

    def schema(self) -> dict:
        return {"type": "object", "properties": self.fields, "required": list(self._params.get("required") or [])}


def _summary(result: dict) -> str:
    from tmi import auto_agent
    return auto_agent._short(result.get("error") or result.get("status") or result.get("message") or "done", 200)


def build_runtime(studio, run: dict) -> AgentRuntime:
    from tmi import auto_agent, task_records as tr
    from tmi.streaming import RunCancelled

    legacy, tools = _tools(studio, run)
    base = studio_hooks(studio)
    max_turns = run.get("max_turns", auto_agent.MAX_MODEL_TURNS)

    def task(*a, **kw):
        auto_agent._task(studio, run, *a, **kw)

    def before_turn(r):
        if r["turns"] >= max_turns:
            return "I stopped after the maximum number of steps."
        if r.get("mode") == "code" and not r.get("tests_passed") and r.get("test_runs", 0) >= r.get("max_iterations", 99):
            return (f"Stopped after {r['test_runs']} test iterations; tests are still failing. "
                    "See the last test output in the steps.")
        task("PLANNING")
        return None

    def before_call(r, call):
        task("VALIDATING", plan={"tool": call["name"],
                                 "args": auto_agent._clean(studio, auto_agent._short(call.get("arguments") or {}))})

    def after_result(r, call, result, step):
        ui = result.get("__ui__") if isinstance(result, dict) else None
        new_media = []
        for p in list(result.get("paths") or []) + ([result["path"]] if isinstance(result.get("path"), str) else []):
            url = auto_agent._media_url(studio, p)
            if url and url not in r["media"] and Path(url).suffix.lower() in auto_agent.MEDIA_SUFFIXES:
                r["media"].append(url)
                new_media.append(url)
        if step is not None:
            if ui:
                step["ui"] = auto_agent._clean_obj(studio, ui)
            if new_media:
                step["media"] = new_media
        clean = {k: v for k, v in result.items() if k != "__ui__"}
        auto_agent._verify(studio, r, call, clean)
        auto_agent._persist(r, studio)

    def on_pause(r, pending):
        base["on_pause"](r, pending)
        from tmi.approval_inbox import mirror_run_pause
        mirror_run_pause(studio, r, pending)
        task("WAITING_FOR_APPROVAL", approvals={"tool": pending["tool"], "kind": pending["kind"],
                                                "id": pending.get("approval_id", ""), "status": "pending"})
        auto_agent._persist(r, studio)

    def on_resolve(r, pending, approved):
        from tmi.approval_inbox import settle_run_pause
        settle_run_pause(studio, r, pending, approved)
        task(None, approvals={"tool": pending["tool"], "kind": pending["kind"], "id": pending.get("approval_id", ""),
                              "status": "approved" if approved else "denied"})

    def on_done(r):
        auto_agent._finish(studio, r, r.get("final") or "")
        _after_run_memory(studio, r)

    def on_error(r, exc):
        if isinstance(exc, RunCancelled):
            auto_agent._settle_cancelled(studio, r)
        elif "cap is used up" in str(exc) and r["steps"]:
            auto_agent._finish(studio, r, "The approved chat budget is used up; send another message to continue.")
        else:
            auto_agent._settle_error(studio, r, exc)
        return True

    hooks = {"before_turn": before_turn, "before_call": before_call,
             "before_execute": lambda r, call: task(tr.EXECUTING if hasattr(tr, "EXECUTING") else "EXECUTING"),
             "after_result": after_result, "on_resolve": on_resolve, "on_done": on_done, "on_error": on_error}
    names = {t.name for t in legacy}
    offered = list(legacy) + [_Offer(t) for t in tools if t.name not in names]
    return AgentRuntime(StudioLLM(studio, offered), tools, secrets=base["secrets"], max_steps=max_turns + 1,
                        store=auto_agent.RUNS, persist=lambda r: auto_agent._persist(r, studio),
                        on_secret=base["on_secret"], spend_resolver=base["spend_resolver"], on_pause=on_pause,
                        on_edit_reject=base["on_edit_reject"], result_limit=run.get("result_limit", auto_agent.RESULT_LIMIT),
                        hooks=hooks, summarize=_summary)


def _ensure_messages(run: dict) -> None:
    if "messages" not in run:
        run["messages"] = from_transcript(run.get("transcript") or [])
    run.setdefault("ctx", {"agent_id": run["agent_id"], "conv_id": run["conv_id"], "bot_id": run["agent_id"]})
    run.setdefault("usage", {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0})
    run.setdefault("fallbacks", [])


# ---------------------------------------------------------------- public v2 entry points (auto_agent delegates)
def advance(studio, run_id: str) -> dict:
    from tmi import auto_agent

    run = auto_agent.RUNS.get(run_id)
    if run is None:
        raise ValueError("Unknown or expired run")
    with auto_agent._LOCKS[run_id]:
        if run["status"] != "running":
            return auto_agent.view(run)
        if auto_agent._preflight_gate(studio, run):
            return auto_agent.view(run)
        _ensure_messages(run)
        build_runtime(studio, run).advance(run_id)
        return auto_agent.view(run)


def resolve(studio, run_id: str, decision: str, value: str | None = None) -> dict:
    from tmi import auto_agent

    run = auto_agent.RUNS.get(run_id)
    if run is None:
        raise ValueError("Unknown or expired run")
    with auto_agent._LOCKS[run_id]:
        _ensure_messages(run)
        build_runtime(studio, run).resolve(run_id, decision, value)
        return auto_agent.view(run)
