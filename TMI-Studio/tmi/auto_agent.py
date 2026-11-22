"""Auto chat agent: the model picks high-level tools itself (Claude/ChatGPT style).

Safety rules (unchanged from the rest of the app):
- Paid tools pause the loop and ask the owner; the model can never approve.
- Terminal commands are only *proposed*; running them needs the owner's button.
- Patches are applied only after the owner confirms the exact diff.
- Secrets are redacted from everything that enters the model context.
- Tool results are truncated before they go back to the model.
"""

from __future__ import annotations

import json
import re
import threading
import uuid
from pathlib import Path

from tmi.redact import redact

RESULT_LIMIT = 1500
HISTORY_MESSAGES = 8
HISTORY_CHARS = 1000
MAX_MODEL_TURNS = 8
MAX_CALLS_PER_TURN = 4
MEDIA_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp4", ".webm", ".mov"}

SYSTEM = ("You are Trend Mintt, a local AI studio assistant. Pick tools yourself when they help; "
          "otherwise just answer. Paid tools and patches pause for the owner's approval; terminal "
          "commands are only proposed for the owner to run. If a tool says something is missing, "
          "relay that one line. Never claim work is done unless a tool confirmed it. Be concise.")

RUNS: dict[str, dict] = {}
_LOCKS: dict[str, threading.Lock] = {}


class AutoTool:
    """Duck-types agent_runtime.Tool for _provider_step (name/description/fields/schema)."""

    def __init__(self, name, description, properties, required, handler, intents=()):
        self.name, self.description, self.handler, self.intents = name, description, handler, tuple(intents)
        self.properties, self.required = properties, list(required)

    @property
    def fields(self):
        return self.properties

    def schema(self):
        return {"type": "object", "properties": self.properties, "required": self.required}


def _s(desc=""):
    return {"type": "string", "description": desc} if desc else {"type": "string"}


# ---------------------------------------------------------------- helpers
def _clip(text: str, limit: int = RESULT_LIMIT) -> str:
    return text if len(text) <= limit else text[:limit] + f"... [truncated {len(text) - limit} chars]"


def _secrets(studio) -> list[str]:
    return [s for s in studio.settings.secret_values() if s]


def _clean(studio, text: str) -> str:
    secrets = _secrets(studio)
    return redact(text, secrets) if secrets else text


def _media_url(studio, path) -> str | None:
    try:
        p = Path(str(path)).resolve()
        root = studio.settings.data_dir.resolve()
        if p.is_relative_to(root):
            return "/media/" + p.relative_to(root).as_posix()
    except (OSError, ValueError):
        return None
    return None


def _module_tool(module, name: str, ctx, args: dict) -> dict:
    """Call a TOOLS-list entry with either handler(ctx, args) or handler(**kwargs)."""
    import inspect

    spec = next(item for item in module.TOOLS if item["name"] == name)
    handler = spec["handler"]
    try:
        params = list(inspect.signature(handler).parameters)
    except (TypeError, ValueError):
        params = []
    return handler(ctx, args) if params[:2] == ["ctx", "args"] else handler(**args)


def _capability_block(studio, tool: AutoTool) -> str | None:
    if not tool.intents:
        return None
    from tmi.tools import capabilities

    cap = capabilities.check("", None, studio.settings, intents=list(tool.intents))
    return None if cap["ok"] else cap["message"]


def _remaining(studio) -> float:
    return studio.settings.budget_usd - studio.db.spent_usd()


def _spend_pause(studio, provider, operation, amount, note, run_action):
    if amount > _remaining(studio) + 1e-9:
        return {"error": "This would exceed the remaining budget; raise the budget in Settings."}
    row = studio.gate.request_spend(provider=provider, operation=operation, amount_usd=amount, note=note)
    return {"__pause__": {"kind": "spend", "approval_id": row["id"], "action": run_action}}


# ---------------------------------------------------------------- tools
def _t_image(studio, run, args):
    from tmi.tools import image_gen

    prompt = str(args.get("prompt") or "").strip()
    if not prompt:
        return {"error": "prompt is required"}
    provider = "openai" if studio.settings.key_set("OPENAI_API_KEY") else "gemini"
    est = image_gen.estimate_cost(studio.settings, provider, 1)
    return _spend_pause(studio, provider, "image_generate", est, f"Generate 1 image: {prompt[:80]}",
                        {"do": "image", "prompt": prompt, "provider": provider})


def _t_video(studio, run, args):
    from tmi.tools import video_gen

    prompt = str(args.get("prompt") or "").strip()
    if not prompt:
        return {"error": "prompt is required"}
    provider = "runway" if studio.settings.key_set("RUNWAY_API_KEY") else "kling"
    est = video_gen.estimate_cost(studio.settings, provider)
    return _spend_pause(studio, provider, "text_to_video", est, f"Generate 5s video: {prompt[:80]}",
                        {"do": "video", "prompt": prompt, "provider": provider})


def _t_research(studio, run, args):
    question = str(args.get("question") or "").strip()
    if not question:
        return {"error": "question is required"}
    provider = "tavily" if studio.settings.key_set("TAVILY_API_KEY") else "serper"
    from tmi import providers as prov

    local = prov.use_ollama_directly(studio.settings, "openai")
    amount = 0.02 if local else 0.05
    note = ("Web search (summary by local Ollama, free): " if local else "Web search + AI summary: ") + question[:80]
    return _spend_pause(studio, provider if local else "research", "web_answer" if not local else "search",
                        amount, note, {"do": "research", "question": question, "provider": provider, "local": local})


def _t_terminal(studio, run, args):
    from tmi.tools import terminal

    rec = _module_tool(terminal, "terminal_propose", studio, {
        "command": str(args.get("command") or ""), "shell": args.get("shell") or "powershell",
        "cwd": args.get("cwd") or None, "reason": str(args.get("reason") or "")})
    if not rec.get("ok"):
        return {"error": rec.get("error", "could not propose")}
    cmd = rec["command"]
    return {"status": "awaiting user approval", "id": cmd.get("id"), "risk": cmd.get("risk"),
            "note": "Not run. The owner must press Approve & run; you will not see the output.",
            "__ui__": {"terminal": cmd}}


def _t_browser_task(studio, run, args):
    from tmi import providers as prov
    from tmi.tools import browser_agent

    goal = str(args.get("goal") or "").strip()
    if not goal:
        return {"error": "goal is required"}
    agent = studio.db.get_agent(run["agent_id"])
    if prov.use_ollama_directly(studio.settings, agent["provider"]):
        job_id = browser_agent.enqueue_task(studio, goal, "", agent_id=agent["id"])
        return {"status": "queued", "job_id": job_id, "note": "Runs in the TM Browser; progress in Jobs.",
                "__ui__": {"job_id": job_id}}
    cap = browser_agent.task_cap_usd(studio, agent)
    return _spend_pause(studio, agent["provider"], "browser_task", cap, f"Browser task with {agent['name']}: {goal[:80]}",
                        {"do": "browser_task", "goal": goal})


def _t_browser_open(studio, run, args):
    from tmi.tools import browser_control

    res = _module_tool(browser_control, "browser_open", studio, {"url": str(args.get("url") or "")})
    return {k: v for k, v in res.items() if k in ("ok", "error", "url", "title")}


def _t_workspace(studio, run, args):
    from tmi.tools import code_assist

    root = str(args.get("root") or "").strip().strip('"')
    code_assist.register_workspace(root, settings=studio.settings, gate=studio.gate, transport=studio.transport,
                                   llm_provider="openai")
    return {"workspace": str(Path(root).resolve())}


def _ws():
    from tmi.tools import code_assist
    return code_assist._ws()


def _t_code_list(studio, run, args):
    return {"files": _ws().list_files(args.get("glob") or "**/*")}


def _t_code_read(studio, run, args):
    return _ws().read_file(str(args.get("path") or ""), args.get("start"), args.get("end"))


def _t_code_search(studio, run, args):
    return {"matches": _ws().search(str(args.get("regex") or ""), args.get("glob") or "**/*")}


def _t_code_fix(studio, run, args):
    from tmi import providers as prov

    issue = str(args.get("issue") or "").strip()
    files = [str(f) for f in (args.get("files") or [])][:8]
    _ws()
    if prov.use_ollama_directly(studio.settings, "openai"):
        return _ws().propose_fix(issue, "", files)
    return _spend_pause(studio, "openai", "code_propose_fix", 0.05, f"Propose a code fix: {issue[:80]}",
                        {"do": "code_fix", "issue": issue, "files": files})


def _t_code_apply(studio, run, args):
    diff = str(args.get("diff") or "")
    if not diff.strip():
        return {"error": "diff is required"}
    _ws()
    return {"__pause__": {"kind": "confirm", "title": "Apply this patch to the workspace?", "detail": diff,
                          "action": {"do": "apply_patch", "diff": diff}}}


def _t_capabilities(studio, run, args):
    from tmi.tools import capabilities

    cap = capabilities.check(str(args.get("request") or ""), None, studio.settings)
    return {"ok": cap["ok"], "message": cap["message"]}


HIGH_LEVEL = [
    AutoTool("generate_image", "Create an image from a text prompt (paid; owner approves).",
             {"prompt": _s()}, ["prompt"], _t_image, ["image"]),
    AutoTool("generate_video", "Create a short video from a text prompt (paid; owner approves).",
             {"prompt": _s()}, ["prompt"], _t_video, ["video"]),
    AutoTool("web_research", "Search the web and answer with cited sources (paid; owner approves).",
             {"question": _s()}, ["question"], _t_research, ["research"]),
    AutoTool("run_terminal_command", "Propose a shell command (powershell/cmd/bash). Never runs it; the owner decides.",
             {"command": _s(), "reason": _s(), "shell": _s("powershell|cmd|bash"), "cwd": _s()},
             ["command", "reason"], _t_terminal),
    AutoTool("browser_task", "Do a multi-step task in the TM Browser (search, navigate, read).",
             {"goal": _s()}, ["goal"], _t_browser_task, ["browser"]),
    AutoTool("browser_open", "Open a URL in the TM Browser.", {"url": _s()}, ["url"], _t_browser_open, ["browser"]),
    AutoTool("code_workspace", "Register a local code folder for the code tools.", {"root": _s("absolute path")},
             ["root"], _t_workspace),
    AutoTool("code_list", "List workspace files.", {"glob": _s("e.g. **/*.py")}, [], _t_code_list),
    AutoTool("code_read", "Read a workspace file.", {"path": _s(), "start": {"type": "integer"},
             "end": {"type": "integer"}}, ["path"], _t_code_read),
    AutoTool("code_search", "Regex search in the workspace.", {"regex": _s(), "glob": _s()}, ["regex"], _t_code_search),
    AutoTool("code_propose_fix", "Draft a unified diff fixing an issue (does not apply).",
             {"issue": _s(), "files": {"type": "array", "items": {"type": "string"}}}, ["issue"], _t_code_fix,
             ["code_fix"]),
    AutoTool("code_apply_patch", "Ask the owner to apply a unified diff to the workspace.", {"diff": _s()}, ["diff"],
             _t_code_apply),
    AutoTool("check_capabilities", "Check if the app can do a request now (keys, installs).", {"request": _s()},
             ["request"], _t_capabilities),
]


def _mask_args(studio, args) -> str:
    """Arguments for the approval card: secrets masked, key-like fields hidden."""
    def walk(value, key=""):
        if isinstance(value, dict):
            return {k: walk(v, k) for k, v in value.items()}
        if isinstance(value, list):
            return [walk(v) for v in value]
        if isinstance(value, str) and re.search(r"(token|secret|password|api[_-]?key|authorization)", key, re.I):
            return "****"
        return value
    return _clean(studio, json.dumps(walk(args), indent=2, ensure_ascii=False, default=str))[:4000]


def _mcp_handler(connector: str, tool: str):
    def handler(studio, run, args):
        from tmi import mcp_client

        rec = mcp_client.get(studio.settings, connector)
        if rec is None or not rec.get("enabled"):
            return {"error": f"Connector {connector} is not enabled"}
        pol = mcp_client.policy(rec, tool)
        if pol == "off":
            return {"error": f"Tool {tool} is turned off for {connector}"}
        action = {"do": "mcp_call", "connector": connector, "tool": tool, "arguments": args}
        if pol == "auto":
            return mcp_client.call(studio.settings, connector, tool, args)
        return {"__pause__": {"kind": "confirm", "title": f"Allow connector {connector} to run {tool}?",
                              "connector": connector, "mcp_tool": tool, "detail": _mask_args(studio, args),
                              "action": action}}
    return handler


def mcp_tools(settings) -> list:
    """Enabled connectors' tools as mcp__<connector>__<tool> (capped, short descriptions)."""
    from tmi import mcp_client

    out = []
    try:
        pairs = mcp_client.exposed_tools(settings)
    except Exception:  # noqa: BLE001
        return out
    for rec, t in pairs:
        props, required = mcp_client.compact_schema(t.get("inputSchema") or {})
        desc = (t.get("description") or t["name"]).strip().replace("\n", " ")
        if len(desc) > mcp_client.DESC_LIMIT:
            desc = desc[:mcp_client.DESC_LIMIT - 3] + "..."
        tool = AutoTool(mcp_client.tool_name(rec["name"], t["name"]), f"[{rec['name']} connector] {desc}",
                        props, required, _mcp_handler(rec["name"], t["name"]))
        tool.mcp = True
        out.append(tool)
    return out


def tools_for(agent: dict, run: dict | None = None, studio=None) -> list:
    from tmi import agent_runtime

    if run is not None and run.get("mode") == "code":
        from tmi import code_workspace
        return code_workspace.code_tools()

    out = list(HIGH_LEVEL)
    names = {t.name for t in out}
    out += [t for t in agent_runtime.available_tools(agent) if t.name not in names]
    if studio is not None:
        names = {t.name for t in out}
        out += [t for t in mcp_tools(studio.settings) if t.name not in names]
    return out


# ---------------------------------------------------------------- approved actions
def _execute_action(studio, run, action: dict, approval_id: str) -> dict:
    do = action["do"]
    if do == "image":
        from tmi.tools import image_gen
        return image_gen._handle_generate(studio, {"prompt": action["prompt"], "provider": action["provider"],
                                                   "approval_id": approval_id})
    if do == "video":
        from tmi.tools import video_gen
        return video_gen._handle_t2v(studio, {"prompt": action["prompt"], "provider": action["provider"],
                                              "approval_id": approval_id})
    if do == "research":
        from tmi.tools import web_research
        wr = web_research.configure(settings=studio.settings, gate=studio.gate)
        if action["local"]:
            return wr.answer(action["question"], approval_id, "")
        s_row = studio.gate.request_spend(provider=action["provider"], operation="search", amount_usd=0.02,
                                          note=f"Part of approval {approval_id}")
        l_row = studio.gate.request_spend(provider="openai", operation="chat", amount_usd=0.03,
                                          note=f"Part of approval {approval_id}")
        studio.gate.grant(s_row["id"])
        studio.gate.grant(l_row["id"])
        studio.db.set_approval_status(approval_id, "consumed")
        return wr.answer(action["question"], s_row["id"], l_row["id"])
    if do == "browser_task":
        from tmi.tools import browser_agent
        job_id = browser_agent.enqueue_task(studio, action["goal"], approval_id, agent_id=run["agent_id"])
        return {"status": "queued", "job_id": job_id, "note": "Runs in the TM Browser; progress in Jobs.",
                "__ui__": {"job_id": job_id}}
    if do == "code_fix":
        return _ws().propose_fix(action["issue"], approval_id, action["files"])
    if do == "apply_patch":
        return _ws().apply_patch(action["diff"], approved=True)
    if do == "mcp_call":
        from tmi import mcp_client
        return mcp_client.call(studio.settings, action["connector"], action["tool"], action["arguments"])
    if do == "accept_edit":
        from tmi import code_workspace
        return code_workspace.execute_action(studio, run, action)
    raise ValueError(f"Unknown action {do}")


# ---------------------------------------------------------------- run state
def _render(transcript: list[dict], provider: str) -> list[dict]:
    out = []
    for item in transcript:
        role = item["role"]
        if role == "calls":
            if provider == "gemini":
                out.append({"role": "assistant_tool", "calls": item["calls"]})
            elif provider == "openai":
                out.append({"role": "assistant", "content": item.get("text") or None, "tool_calls": [
                    {"id": c["id"], "type": "function",
                     "function": {"name": c["name"], "arguments": json.dumps(c["arguments"] or {})}}
                    for c in item["calls"]]})
            else:
                out.append({"role": "assistant", "content": item.get("text") or "", "tool_calls": [
                    {"function": {"name": c["name"], "arguments": c["arguments"] or {}}} for c in item["calls"]]})
        elif role == "tool":
            if provider == "gemini":
                out.append({"role": "tool", "name": item["name"], "content": {"result": item["content"]}})
            elif provider == "openai":
                out.append({"role": "tool", "tool_call_id": item["id"], "content": item["content"]})
            else:
                out.append({"role": "tool", "tool_name": item["name"], "content": item["content"]})
        else:
            out.append({"role": role, "content": item["content"]})
    return out


def _short(value, limit=120) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "..."


def start_run(studio, agent: dict, conv_id: str, text: str, chat_approval: str = "") -> dict:
    """Create a run (history-capped, redacted transcript) and record the user's message."""
    from tmi import providers as prov

    with studio.db.message_scope(conv_id):
        history = [row for row in studio.db.messages(agent["id"], 24)
                   if row["role"] in ("user", "assistant") and not row["mock"]][-HISTORY_MESSAGES:]
        studio.db.add_message(agent["id"], "user", text, mock=False)
    system = SYSTEM + ("\nMemory: " + agent["memory"][:500] if agent.get("memory") else "")
    project = studio.db.conversation_project(agent["id"])
    if project:
        system += f"\nActive project: {project}."
    transcript = [{"role": "system", "content": system}]
    transcript += [{"role": r["role"], "content": _clean(studio, _clip(r["content"], HISTORY_CHARS))} for r in history]
    transcript.append({"role": "user", "content": _clean(studio, text)})
    cloud = agent["provider"]
    local = chat_approval in ("", "ollama") or prov.use_ollama_directly(studio.settings, cloud)
    run = {"id": uuid.uuid4().hex[:12], "agent_id": agent["id"], "conv_id": conv_id,
           "provider": "ollama" if local else cloud, "cloud": cloud, "chat_approval": "" if local else chat_approval,
           "used_usd": 0.0, "turns": 0, "transcript": transcript, "queue": [], "pending": None,
           "steps": [], "media": [], "status": "running", "final": "", "notice": "", "error": "",
           "tokens": [], "stream_turn": 0, "cancel": False}
    RUNS[run["id"]] = run
    _LOCKS[run["id"]] = threading.Lock()
    return run


def view(run: dict) -> dict:
    """What the UI polls: steps, pending approval, final answer, media."""
    pending = run.get("pending")
    if pending:
        hidden = ("action", "call") if pending.get("connector") else ("action",)  # MCP args shown masked in detail
        pending = {k: v for k, v in pending.items() if k not in hidden}
    out = {"id": run["id"], "status": run["status"], "steps": run["steps"], "pending": pending,
           "final": run["final"], "media": run["media"], "error": run["error"], "notice": run["notice"],
           "stream_text": "".join(t["text"] for t in run.get("tokens", []) if t["turn"] == run.get("stream_turn"))}
    if run.get("mode") == "code":
        out.update(mode="code", plan=run.get("plan") or [], test_runs=run.get("test_runs", 0),
                   tests_passed=run.get("tests_passed"), max_iterations=run.get("max_iterations"))
    return out


def _model_turn(studio, run, tools, final: bool) -> dict:
    from tmi import providers as prov
    from tmi.agent_runtime import _provider_step
    from tmi.catalog import openai_estimate_usd, rough_tokens

    from tmi.streaming import RunCancelled, StreamRedactor

    agent = studio.db.get_agent(run["agent_id"])
    run.setdefault("tokens", [])
    run["stream_turn"] = run.get("stream_turn", 0) + 1
    turn = run["stream_turn"]
    redactor = StreamRedactor(_secrets(studio))
    emitted = []

    def on_token(chunk: str) -> None:
        if run.get("cancel"):
            raise RunCancelled()
        emitted.append(chunk)
        safe = redactor.feed(chunk)
        if safe:
            run["tokens"].append({"turn": turn, "text": safe})

    def call(provider):
        try:
            result = _provider_step(studio, agent, _render(run["transcript"], provider), tools, final=final,
                                    provider=provider, on_token=on_token)
        finally:
            tail = redactor.flush()
            if tail:
                run["tokens"].append({"turn": turn, "text": tail})
        return result

    if run["provider"] == "ollama":
        return studio.gate.run_free(provider="ollama", operation="chat", call=lambda: call("ollama"))
    provider = run["provider"]
    if provider == "openai":
        size = json.dumps(run["transcript"]) + json.dumps([t.schema() for t in tools])
        estimate = max(0.02, openai_estimate_usd(rough_tokens(size), 400))
    else:
        estimate = 0.05
    try:
        result = studio.gate.run_metered(provider=provider, operation="chat", estimate_usd=estimate,
                                         approval_id=run["chat_approval"], used_usd=run["used_usd"],
                                         call=lambda: call(provider))
    except Exception as exc:  # noqa: BLE001
        reason = prov.fallback_reason(exc)
        if emitted or not reason or not prov.fallback_enabled(studio.settings):
            raise  # mid-stream failures are surfaced (partial text kept), never silently replaced
        run["provider"] = "ollama"
        run["notice"] = prov.fallback_notice(provider, reason)
        return studio.gate.run_free(provider="ollama", operation="chat", call=lambda: call("ollama"))
    usage = result.get("usage") or {}
    if provider == "openai" and "prompt_tokens" in usage:
        run["used_usd"] += openai_estimate_usd(int(usage["prompt_tokens"]), int(usage.get("completion_tokens", 0)))
    else:
        run["used_usd"] += estimate
    return result


def _feed(studio, run, call: dict, result: dict) -> None:
    """Record a tool result: truncated + redacted for the model, short for the UI."""
    ui = result.pop("__ui__", None)
    new_media = []
    for p in list(result.get("paths") or []) + ([result["path"]] if isinstance(result.get("path"), str) else []):
        url = _media_url(studio, p)
        if url and url not in run["media"] and Path(url).suffix.lower() in MEDIA_SUFFIXES:
            run["media"].append(url)
            new_media.append(url)
    text = _clip(_clean(studio, json.dumps(result, ensure_ascii=False, default=str)),
                 run.get("result_limit", RESULT_LIMIT))
    run["transcript"].append({"role": "tool", "id": call["id"], "name": call["name"], "content": text})
    step = run["steps"][-1] if run["steps"] and run["steps"][-1]["call_id"] == call["id"] else None
    summary = result.get("error") or result.get("status") or result.get("message") or "done"
    if step is None:
        step = {"call_id": call["id"], "name": call["name"], "args": ""}
        run["steps"].append(step)
    step.update(status="error" if result.get("error") else "done", result=_clean(studio, _short(summary, 200)))
    if ui:
        step["ui"] = _clean_obj(studio, ui)
    if new_media:
        step["media"] = new_media


def _clean_obj(studio, value):
    if isinstance(value, str):
        return _clean(studio, value)
    if isinstance(value, dict):
        return {k: _clean_obj(studio, v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean_obj(studio, v) for v in value]
    return value


def _run_call(studio, run, call: dict, tools: list) -> bool:
    """Execute one call. Returns True when the run paused for the owner."""
    from tmi import agent_runtime

    by_name = {t.name: t for t in tools}
    run["steps"].append({"call_id": call["id"], "name": call["name"],
                         "args": _clean(studio, _short(call["arguments"] or {})), "status": "running", "result": ""})
    tool = by_name.get(call["name"])
    args = call["arguments"] if isinstance(call["arguments"], dict) else None
    if tool is None or args is None:
        _feed(studio, run, call, {"error": f"Unknown tool or bad arguments: {call['name']}"})
        return False
    if isinstance(tool, AutoTool):
        unknown = set() if getattr(tool, "mcp", False) else set(args) - set(tool.properties)
        if unknown or any(k not in args for k in tool.required):
            _feed(studio, run, call, {"error": f"Bad arguments for {tool.name}: unknown {sorted(unknown)} "
                                               f"or missing {tool.required}"})
            return False
        blocked = _capability_block(studio, tool)
        if blocked:
            _feed(studio, run, call, {"error": "Can't do this yet: " + blocked})
            return False
        try:
            result = tool.handler(studio, run, args)
        except Exception as exc:  # noqa: BLE001
            result = {"error": f"{type(exc).__name__}: {exc}"}
    else:
        agent = studio.db.get_agent(run["agent_id"])
        with studio.db.message_scope(run["conv_id"]):
            result = agent_runtime.dispatch(studio, agent, call["name"], args)
    if isinstance(result, dict) and "__pause__" in result:
        pause = dict(result["__pause__"], call=call, tool=call["name"])
        if pause["kind"] == "spend":
            row = studio.db.get_approval(pause["approval_id"])
            pause["approval"] = {k: row[k] for k in ("id", "provider", "operation", "amount_usd", "note", "status")}
            pause["approval"]["amount_inr"] = round(float(row["amount_usd"] or 0) * studio.settings.inr_per_usd, 2)
        if pause.get("detail"):
            pause["detail"] = _clean(studio, pause["detail"][:20000])
        run["pending"] = pause
        run["status"] = "awaiting_approval"
        run["steps"][-1]["status"] = "awaiting_approval"
        return True
    _feed(studio, run, call, result if isinstance(result, dict) else {"result": result})
    return False


def _finish(studio, run, text: str) -> None:
    final = (text or "").strip() or "Done."
    if run["notice"]:
        final = f"({run['notice']})\n\n{final}"
    run["final"] = _clean(studio, final)
    stored = run["final"] + "".join(f"\n\n[{Path(u).name}]({u})" for u in run["media"])
    with studio.db.message_scope(run["conv_id"]):
        studio.db.add_message(run["agent_id"], "assistant", stored, mock=False)
    _consume_chat_approval(studio, run)
    run["status"] = "done"


def _consume_chat_approval(studio, run) -> None:
    if run["chat_approval"]:
        row = studio.db.get_approval(run["chat_approval"])
        if row and row["status"] == "granted":
            studio.db.set_approval_status(run["chat_approval"], "consumed")


def _partial(run) -> str:
    turn = run.get("stream_turn")
    return "".join(t["text"] for t in run.get("tokens", []) if t["turn"] == turn).strip()


def cancel(studio, run_id: str) -> dict:
    """Stop button: a streaming turn stops at the next token; an idle/paused run stops now."""
    run = RUNS.get(run_id)
    if run is None:
        raise ValueError("Unknown or expired run")
    run["cancel"] = True
    lock = _LOCKS[run_id]
    if lock.acquire(blocking=False):
        try:
            if run["status"] in ("running", "awaiting_approval"):
                pending = run.get("pending")
                if pending and pending.get("kind") == "spend":
                    row = studio.db.get_approval(pending["approval_id"])
                    if row and row["status"] == "pending":
                        studio.gate.deny(row["id"])
                run["pending"] = None
                run["final"] = _clean(studio, _partial(run))
                with studio.db.message_scope(run["conv_id"]):
                    studio.db.add_message(run["agent_id"], "assistant",
                                          (run["final"] + "\n\n" if run["final"] else "") + "[Stopped by owner]",
                                          mock=False)
                _consume_chat_approval(studio, run)
                run["status"] = "cancelled"
        finally:
            lock.release()
    return view(run)


def advance(studio, run_id: str) -> dict:
    """Run the loop until a final answer or a pause. Safe to call from a job."""
    from tmi.streaming import RunCancelled

    run = RUNS.get(run_id)
    if run is None:
        raise ValueError("Unknown or expired run")
    with _LOCKS[run_id]:
        if run["status"] != "running":
            return view(run)
        agent = studio.db.get_agent(run["agent_id"])
        tools = tools_for(agent, run, studio)
        max_turns = run.get("max_turns", MAX_MODEL_TURNS)
        try:
            while True:
                if run.get("cancel"):
                    raise RunCancelled()
                while run["queue"]:
                    call = run["queue"].pop(0)
                    if _run_call(studio, run, call, tools):
                        return view(run)
                if run["turns"] >= max_turns:
                    _finish(studio, run, "I stopped after the maximum number of steps.")
                    return view(run)
                final = run["turns"] == max_turns - 1
                if run.get("mode") == "code":
                    from tmi import code_workspace
                    code_workspace.compact_transcript(run)
                    if run.get("tests_passed"):
                        final = True  # tests pass: only a short summary is left
                    elif run.get("test_runs", 0) >= run.get("max_iterations", 99):
                        _finish(studio, run, f"Stopped after {run['test_runs']} test iterations; tests are "
                                             "still failing. See the last test output in the steps.")
                        return view(run)
                try:
                    response = _model_turn(studio, run, tools, final)
                except Exception as exc:  # noqa: BLE001
                    if "cap is used up" in str(exc) and run["steps"]:
                        _finish(studio, run, "The approved chat budget is used up; send another message to continue.")
                        return view(run)
                    raise
                run["turns"] += 1
                calls = response.get("calls") or []
                if not calls or final:
                    _finish(studio, run, response.get("text") or "")
                    return view(run)
                calls = calls[:MAX_CALLS_PER_TURN]
                for i, c in enumerate(calls):
                    c["id"] = c.get("id") or f"c{run['turns']}_{i}"
                run["transcript"].append({"role": "calls", "text": response.get("text") or "", "calls": calls})
                run["queue"] = list(calls)
        except RunCancelled:
            partial = _partial(run)
            run["final"] = _clean(studio, partial)
            with studio.db.message_scope(run["conv_id"]):
                studio.db.add_message(run["agent_id"], "assistant", (run["final"] + "\n\n" if run["final"] else "")
                                      + "[Stopped by owner]", mock=False)
            _consume_chat_approval(studio, run)
            run["status"] = "cancelled"
            return view(run)
        except Exception as exc:  # noqa: BLE001
            run["status"] = "error"
            run["error"] = _clean(studio, str(exc))
            partial = getattr(exc, "partial", "") or ""
            run["final"] = _clean(studio, partial) if partial else ""
            stored = (run["final"] + "\n\n" if run["final"] else "") + "Chat failed: " + run["error"]
            with studio.db.message_scope(run["conv_id"]):
                studio.db.add_message(run["agent_id"], "assistant", stored, mock=False)
            return view(run)


def resolve(studio, run_id: str, decision: str) -> dict:
    """Owner approves or denies the pending step. Returns the run view; caller then calls advance()."""
    run = RUNS.get(run_id)
    if run is None:
        raise ValueError("Unknown or expired run")
    with _LOCKS[run_id]:
        pending = run.get("pending")
        if run["status"] != "awaiting_approval" or not pending:
            raise ValueError("Nothing is waiting for approval")
        call = pending["call"]
        approved = decision == "approve"
        if pending["kind"] == "spend":
            row = studio.db.get_approval(pending["approval_id"])
            if approved and row["status"] == "pending":
                studio.gate.grant(row["id"])
            elif not approved and row["status"] == "pending":
                studio.gate.deny(row["id"])
            approved = studio.db.get_approval(row["id"])["status"] == "granted"
        run["pending"] = None
        run["status"] = "running"
        if not approved:
            if pending["kind"] == "edit":
                from tmi import code_workspace
                try:
                    code_workspace.current().reject(pending["edit_id"])
                except Exception:  # noqa: BLE001
                    pass
            _feed(studio, run, call, {"error": "The owner denied this step. Do not retry it."})
            run["steps"][-1]["status"] = "denied"
            return view(run)
        try:
            result = _execute_action(studio, run, pending["action"], pending.get("approval_id", ""))
        except Exception as exc:  # noqa: BLE001
            result = {"error": f"{type(exc).__name__}: {exc}"}
        _feed(studio, run, call, result if isinstance(result, dict) else {"result": result})
        return view(run)


def sync_external(studio, run_id: str) -> str | None:
    """If the spend card was approved/denied elsewhere (global approval bar), return that decision."""
    run = RUNS.get(run_id)
    pending = run and run.get("pending")
    if not pending or pending["kind"] != "spend":
        return None
    row = studio.db.get_approval(pending["approval_id"])
    if row and row["status"] in ("granted", "denied"):
        return "approve" if row["status"] == "granted" else "deny"
    return None
