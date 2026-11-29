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
          "relay that one line. If a tool needs an API key that is not set, call request_api_key so the owner can paste it into a secure field; never ask them to type a key into the chat. Never claim work is done unless a tool confirmed it. Be concise.")

_TRANSIENT = ("code_workspace", "authorized_code_assist", "code_assist", "tokens", "cancel")
_DIRS: set[str] = set()


def _runs_dir(data_dir) -> Path:
    return Path(data_dir) / "auto_runs"


def _load_file(f: Path) -> dict | None:
    from tmi.tools.code_assist import read_json

    data = read_json(f, None)
    if not isinstance(data, dict) or not data.get("id"):
        return None
    if data.get("status") == "running":
        data["status"] = "interrupted"  # the loop died with the app; not resumable
        data["notice"] = "Interrupted by an app restart."
    data.update(tokens=[], cancel=False, restored=True)
    if data.get("code_assist_on") and data.get("authorized_code_root"):
        try:
            from tmi.tools.code_assist import CodeAssist
            data["code_assist"] = CodeAssist(data["authorized_code_root"], state_dir=data.get("data_dir"))
        except Exception:  # noqa: BLE001
            pass
    if data.get("authorized_code_root"):
        data["authorized_code_root"] = Path(data["authorized_code_root"])
        data["authorized_code_assist"] = data.get("code_assist")
    return data


class _RunStore(dict):
    """RUNS: in-memory runs, lazily reloaded from <data_dir>/auto_runs after a restart."""

    def _dirs(self):
        dirs = set(_DIRS)
        try:
            from tmi.paths import data_dir
            dirs.add(str(data_dir()))
        except Exception:  # noqa: BLE001
            pass
        return dirs

    def _lazy(self, run_id):
        if not isinstance(run_id, str) or not run_id.isalnum():
            return None
        for d in self._dirs():
            run = _load_file(_runs_dir(d) / f"{run_id}.json")
            if run is not None:
                dict.__setitem__(self, run_id, run)
                _LOCKS.setdefault(run_id, threading.Lock())
                if run["status"] == "interrupted":
                    _persist(run)
                return run
        return None

    def get(self, run_id, default=None):
        if dict.__contains__(self, run_id):
            return dict.__getitem__(self, run_id)
        run = self._lazy(run_id)
        return default if run is None else run

    def __getitem__(self, run_id):
        run = self.get(run_id)
        if run is None:
            raise KeyError(run_id)
        return run

    def __contains__(self, run_id):
        return self.get(run_id) is not None

    def load_all(self):
        for d in self._dirs():
            folder = _runs_dir(d)
            if folder.is_dir():
                for f in folder.glob("*.json"):
                    if not dict.__contains__(self, f.stem):
                        self._lazy(f.stem)

    def items(self):
        self.load_all()
        return dict.items(self)


RUNS: dict[str, dict] = _RunStore()
_LOCKS: dict[str, threading.Lock] = {}


def bind(studio) -> None:
    """Remember a studio data dir so its saved runs can be found after a restart."""
    try:
        _DIRS.add(str(Path(studio.settings.data_dir)))
    except Exception:  # noqa: BLE001
        pass


def load_runs(studio) -> list[str]:
    """Load every saved run for this studio (running ones become 'interrupted')."""
    bind(studio)
    RUNS.load_all()
    return list(dict.keys(RUNS))


def _persist(run: dict, studio=None) -> None:
    """Atomically save a redacted snapshot of the run under <data_dir>/auto_runs/<id>.json."""
    from tmi.tools.code_assist import atomic_write_json

    if studio is not None and not run.get("data_dir"):
        run["data_dir"] = str(Path(studio.settings.data_dir))
    base = run.get("data_dir")
    if not base:
        return
    data = {k: v for k, v in run.items() if k not in _TRANSIENT}
    data["code_assist_on"] = run.get("code_assist") is not None
    if run.get("code_workspace") is not None:
        data["code_root"] = str(run["code_workspace"].root)
    if data.get("authorized_code_root") is not None:
        data["authorized_code_root"] = str(data["authorized_code_root"])
    if studio is not None:
        data = _clean_obj(studio, data)
    else:
        from tmi.tools.terminal import redact_output
        data = json.loads(redact_output(json.dumps(data, ensure_ascii=False, default=str)))
    try:
        atomic_write_json(_runs_dir(base) / f"{run['id']}.json", data)
    except OSError:
        pass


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


def _spec_call(module, name: str, ctx, args: dict) -> dict:
    """Call a TOOLS-list entry whose handler takes (ctx, args) positionally."""
    spec = next(item for item in module.TOOLS if item["name"] == name)
    return spec["handler"](ctx, args)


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
    root = str(args.get("root") or "").strip().strip('"')
    authorized = run.get("authorized_code_root")
    if not authorized:
        return {"error": "Open a code workspace in the editor before asking an agent to use it"}
    if not root or Path(root).resolve() != authorized:
        return {"error": "The requested folder is not the owner-selected code workspace"}
    run["code_assist"] = run["authorized_code_assist"]
    return {"workspace": str(authorized)}


def _ws(run):
    assist = run.get("code_assist")
    if assist is None:
        raise ValueError("Open the owner-selected code workspace first")
    return assist


def _t_code_list(studio, run, args):
    return {"files": _ws(run).list_files(args.get("glob") or "**/*")}


def _t_code_read(studio, run, args):
    return _ws(run).read_file(str(args.get("path") or ""), args.get("start"), args.get("end"))


def _t_code_search(studio, run, args):
    return {"matches": _ws(run).search(str(args.get("regex") or ""), args.get("glob") or "**/*")}


def _t_code_fix(studio, run, args):
    from tmi import providers as prov

    issue = str(args.get("issue") or "").strip()
    files = [str(f) for f in (args.get("files") or [])][:8]
    _ws(run)
    if prov.use_ollama_directly(studio.settings, "openai"):
        return _ws(run).propose_fix(issue, "", files)
    return _spend_pause(studio, "openai", "code_propose_fix", 0.05, f"Propose a code fix: {issue[:80]}",
                        {"do": "code_fix", "issue": issue, "files": files})


def _t_code_apply(studio, run, args):
    diff = str(args.get("diff") or "")
    if not diff.strip():
        return {"error": "diff is required"}
    _ws(run)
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

HIGH_LEVEL_PERMISSIONS = {
    "generate_image": "produce", "generate_video": "produce", "web_research": "produce",
    "run_terminal_command": "terminal", "browser_task": "browser", "browser_open": "browser",
    "code_workspace": "code", "code_list": "code", "code_read": "code",
    "code_search": "code", "code_propose_fix": "code", "code_apply_patch": "code",
    "check_capabilities": "status",
}


# ---------------------------------------------------------------- v0.6 tools: memory, vision, schedules, desktop
_MEMORY_STORES: dict[str, object] = {}
_MEMORY_LOCK = threading.Lock()


def memory_store_for(studio):
    """One MemoryStore per data dir (<data_dir>/memory.db)."""
    from tmi.memory_store import MemoryStore

    path = str(Path(studio.settings.data_dir) / "memory.db")
    with _MEMORY_LOCK:
        if path not in _MEMORY_STORES:
            _MEMORY_STORES[path] = MemoryStore(path)
        return _MEMORY_STORES[path]


def memory_enabled(studio) -> bool:
    from tmi.tools.code_assist import read_json

    data = read_json(Path(studio.settings.data_dir) / "memory_settings.json", None)
    return not isinstance(data, dict) or bool(data.get("enabled", True))


def set_memory_enabled(studio, enabled: bool) -> None:
    from tmi.tools.code_assist import atomic_write_json

    atomic_write_json(Path(studio.settings.data_dir) / "memory_settings.json", {"enabled": bool(enabled)})


def _tool_ctx(studio, run=None) -> dict:
    return {"settings": studio.settings, "gate": studio.gate, "db": studio.db,
            "transport": getattr(studio, "transport", None), "data_dir": studio.settings.data_dir,
            "allowed_paths": list((run or {}).get("allowed_paths") or []),
            "memory_store": memory_store_for(studio)}


def _t_memory_add(studio, run, args):
    from tmi.memory_store import MemoryError as MemError

    if not memory_enabled(studio):
        return {"error": "Memory is turned off in Settings > Memory."}
    try:
        row = memory_store_for(studio).add(str(args.get("text") or ""), str(args.get("category") or "fact"),
                                           source_conversation=run.get("conv_id"))
    except MemError as exc:
        return {"error": str(exc)}
    return {"status": "saved" if not row.get("duplicate") else "already saved", "id": row["id"]}


def _t_memory_search(studio, run, args):
    if not memory_enabled(studio):
        return {"error": "Memory is turned off in Settings > Memory."}
    rows = memory_store_for(studio).search(str(args.get("query") or ""), 8)
    return {"results": [{"id": r["id"], "text": r["text"], "category": r["category"]} for r in rows]}


def _vision_cloud(studio) -> str | None:
    from tmi import providers as prov

    if studio.settings.provider_mode != "live":
        return None
    for name in ("openai", "gemini"):
        if prov.cloud_key_set(studio.settings, name):
            return name
    return None


def _vision_call(studio, run, name: str, args: dict, approval_id: str = "", provider: str = "ollama") -> dict:
    from tmi.tools import vision

    payload = dict(args, provider=provider, approval_id=approval_id)
    try:
        res = _module_tool(vision, name, _tool_ctx(studio, run), payload)
    except Exception as exc:  # noqa: BLE001
        return {"error": f"Can't analyze the image: {exc}"}
    out = {"text": res.get("text", ""), "provider": res.get("provider")}
    if res.get("fallback_notice"):
        out["notice"] = res["fallback_notice"]
    return out


def _vision_args(run, args, single: bool) -> dict | str:
    imgs = list(run.get("allowed_paths") or [])
    if single:
        path = str(args.get("image_path") or "") or (imgs[-1] if imgs else "")
        return {"image_path": path} if path else "Attach an image to the chat first."
    paths = [str(p) for p in (args.get("image_paths") or [])] or imgs[-5:]
    if not paths:
        return "Attach an image to the chat first."
    return {"image_paths": paths, "question": str(args.get("question") or "Describe this image.")}


def _vision_tool(name: str, single: bool):
    def handler(studio, run, args):
        from tmi.tools import vision

        call_args = _vision_args(run, args, single)
        if isinstance(call_args, str):
            return {"error": call_args}
        try:  # validate before asking the owner to pay
            vision.validate_paths(studio.settings, call_args.get("image_paths") or [call_args["image_path"]],
                                  run.get("allowed_paths"))
        except Exception as exc:  # noqa: BLE001
            return {"error": str(exc)}
        cloud = _vision_cloud(studio)
        if cloud is None:
            from tmi import preflight
            pf = preflight.check_vision(studio.settings, getattr(studio, "transport", None))
            if not pf["ok"]:
                return {"error": "Can't do this yet: " + pf["blocker"]}
            return _vision_call(studio, run, name, call_args)
        n = len(call_args.get("image_paths") or [1])
        est = vision.estimate_cost(studio.settings, cloud, n)
        return _spend_pause(studio, cloud, name, est, f"Look at {n} image(s) with {cloud}",
                            {"do": "vision", "tool": name, "args": call_args, "provider": cloud})
    return handler


def _schedule_tool(name: str):
    def handler(studio, run, args):
        from tmi import scheduler

        if name in ("schedule_create", "schedule_update") and float(args.get("max_cost_usd") or 0) > 0:
            return {"__pause__": {"kind": "confirm", "title": "Allow this schedule to spend money on each run?",
                                  "detail": _mask_args(studio, args),
                                  "action": {"do": "schedule", "tool": name, "args": args}}}
        try:
            return _spec_call(scheduler, name, _tool_ctx(studio, run), args)
        except (KeyError, ValueError) as exc:
            return {"error": str(exc).strip("'\"")}
    return handler


def desktop_available() -> bool:
    import importlib.util
    import sys

    return sys.platform == "win32" and importlib.util.find_spec("pywinauto") is not None


def _desktop_tool(name: str):
    def handler(studio, run, args):
        from tmi.tools import desktop_control

        # State-changing desktop actions block here on the HANDOFF confirm card (unless the owner
        # enabled "Allow desktop control this session" in Settings).
        return _module_tool(desktop_control, name, _tool_ctx(studio, run), args)
    return handler


# ---------------------------------------------------------------- API keys asked for in chat
def _t_request_api_key(studio, run, args):
    """Pause on a masked key card. The value goes straight to .env; it never enters the transcript."""
    from tmi.config import KEY_NAMES, PROVIDER_KEY_NAMES

    name = str(args.get("key_name", "")).strip()
    name = PROVIDER_KEY_NAMES.get(name.lower(), name).upper()
    if name not in KEY_NAMES:
        return {"error": f"Unknown key name. Use one of: {', '.join(KEY_NAMES)}"}
    if studio.settings.key_set(name):
        return {"result": f"{name} is already saved. Use it; ask again only if a call reports it invalid."}
    reason = str(args.get("reason", ""))[:300]
    return {"__pause__": {"kind": "secret", "key_name": name, "reason": reason,
                          "title": f"Add {name}", "action": {"do": "secret", "key_name": name}}}


def save_secret(studio, key_name: str, value: str) -> None:
    from tmi.config import KEY_NAMES, save_secret_value

    value = (value or "").strip()
    if key_name not in KEY_NAMES or not value or len(value) > 4096:
        raise ValueError("Key value is empty or too long")
    save_secret_value(studio.settings, key_name, value)  # vault, not .env; updates settings.keys in place
    if getattr(studio, "jobs", None) is not None:
        studio.jobs.secrets = studio.settings.secret_values()


_STR_ARR = {"type": "array", "items": {"type": "string"}}
EXTRA_TOOLS = [
    AutoTool("request_api_key", "Ask the owner to securely add a missing API key (e.g. OPENAI_API_KEY, "
             "ELEVENLABS_API_KEY, or a provider name like 'gemini'). Shows a masked input card.",
             {"key_name": _s(), "reason": _s("one line: what the key is needed for")}, ["key_name"],
             _t_request_api_key),
    AutoTool("memory_add", "Save a lasting fact/preference about the user (no secrets).",
             {"text": _s(), "category": _s("preference|fact|project|person")}, ["text"], _t_memory_add),
    AutoTool("memory_search", "Search saved memories.", {"query": _s()}, ["query"], _t_memory_search),
    AutoTool("vision_analyze", "Answer a question about images attached to this chat (paths optional).",
             {"question": _s(), "image_paths": _STR_ARR}, ["question"], _vision_tool("vision_analyze", False)),
    AutoTool("vision_ocr", "Read the text in an attached image.", {"image_path": _s()}, [],
             _vision_tool("vision_ocr", True)),
    AutoTool("schedule_create", "Schedule a prompt to run later, e.g. 'daily 08:00', 'every weekday at 9am'.",
             {"name": _s(), "prompt": _s(), "schedule": _s(), "max_cost_usd": {"type": "number"}},
             ["prompt", "schedule"], _schedule_tool("schedule_create")),
    AutoTool("schedule_list", "List scheduled tasks.", {}, [], _schedule_tool("schedule_list")),
    AutoTool("schedule_update", "Change a scheduled task.",
             {"id": _s(), "name": _s(), "prompt": _s(), "schedule": _s(), "enabled": {"type": "boolean"},
              "max_cost_usd": {"type": "number"}}, ["id"], _schedule_tool("schedule_update")),
    AutoTool("schedule_delete", "Delete a scheduled task.", {"id": _s()}, ["id"], _schedule_tool("schedule_delete")),
]
_WIN = _s("window title substring")
_REF = _s("control ref from desktop_snapshot")
DESKTOP_TOOLS = [
    AutoTool("desktop_list_windows", "List open desktop windows.", {}, [], _desktop_tool("desktop_list_windows")),
    AutoTool("desktop_snapshot", "Read a window's controls (refs).", {"window": _WIN}, ["window"],
             _desktop_tool("desktop_snapshot")),
    AutoTool("desktop_focus", "Focus a window (owner confirms).", {"window": _WIN}, ["window"],
             _desktop_tool("desktop_focus")),
    AutoTool("desktop_click", "Click a control (owner confirms).", {"ref": _REF}, ["ref"], _desktop_tool("desktop_click")),
    AutoTool("desktop_type", "Type into a control (owner confirms).", {"ref": _REF, "text": _s()}, ["ref", "text"],
             _desktop_tool("desktop_type")),
    AutoTool("desktop_keys", "Press keys, e.g. '^s' (owner confirms).", {"keys": _s()}, ["keys"],
             _desktop_tool("desktop_keys")),
    AutoTool("desktop_launch", "Launch an allowlisted app (owner confirms).", {"name": _s()}, ["name"],
             _desktop_tool("desktop_launch")),
    AutoTool("desktop_screenshot", "Screenshot a window.", {"window": _WIN}, ["window"],
             _desktop_tool("desktop_screenshot")),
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

    grants = {item.strip() for item in str(agent.get("enabled_tools") or "").split(",") if item.strip()}
    if run is not None and run.get("mode") == "code":
        from tmi import code_workspace
        return code_workspace.code_tools() if "code" in grants else []

    out = [tool for tool in HIGH_LEVEL
           if tool.name in grants or HIGH_LEVEL_PERMISSIONS[tool.name] in grants]
    names = {t.name for t in out}
    out += [t for t in agent_runtime.available_tools(agent) if t.name not in names]
    names = {t.name for t in out}
    extra = EXTRA_TOOLS + (DESKTOP_TOOLS if desktop_available() else [])
    out += [t for t in extra if t.name not in names]
    if studio is not None and "mcp" in grants:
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
        return _ws(run).propose_fix(action["issue"], approval_id, action["files"])
    if do == "apply_patch":
        return _ws(run).apply_patch(action["diff"], approved=True)
    if do == "mcp_call":
        from tmi import mcp_client
        return mcp_client.call(studio.settings, action["connector"], action["tool"], action["arguments"])
    if do == "vision":
        return _vision_call(studio, run, action["tool"], action["args"], approval_id, action["provider"])
    if do == "schedule":
        from tmi import scheduler
        return _spec_call(scheduler, action["tool"], _tool_ctx(studio, run), action["args"])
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


# ---------------------------------------------------------------- task records
START_BLOCK_TYPES = {"capability", "unreachable", "budget", "mock_mode", "missing_key"}


def _task(studio, run, state: str | None = None, note: str = "", **fields) -> None:
    """Best-effort task-record update; recording never breaks a run. Invalid transitions are logged."""
    from tmi import task_records as tr

    if not run.get("data_dir"):
        return
    try:
        store = tr.store_for(run["data_dir"], _secrets(studio) if studio is not None else None)
        if state:
            rec = store.get(run["id"])
            if rec and state != rec["status"] and not tr.can_transition(rec["status"], state):
                store.update(run["id"], note=f"skipped invalid transition {rec['status']} -> {state}", **fields)
                return
        store.update(run["id"], state=state, note=note, **fields)
    except Exception:  # noqa: BLE001
        pass


def _task_create(studio, run, agent, text) -> None:
    from tmi import task_records as tr

    try:
        tr.store_for(run["data_dir"], _secrets(studio)).create(
            run["id"], request=_clean(studio, text), inputs=run.get("allowed_paths") or [],
            agent=str(agent.get("name") or agent.get("id")), provider=run["provider"])
    except Exception:  # noqa: BLE001
        pass


def _resolve_path(studio, p: str) -> str:
    path = Path(p)
    if not path.is_absolute():
        for base in (Path(studio.settings.data_dir), Path(studio.settings.data_dir) / "media"):
            if (base / path).exists():
                return str(base / path)
    return str(path)


def _verify(studio, run, call: dict, result: dict) -> None:
    """Record evidence for a tool result (VERIFYING); model text never substitutes for it."""
    from tmi import task_records as tr

    try:
        checks = tr.verify_tool_result(call["name"], result, lambda p: _resolve_path(studio, p))
    except Exception as exc:  # noqa: BLE001
        checks = [{"id": f"{call['name']}_verify", "passed": False, "detail": str(exc)[:200]}]
    if run.get("mode") == "code" and call["name"] == "run_tests" and run.get("tests_passed") is not None:
        checks = [{"id": "tests", "passed": bool(run["tests_passed"]), "detail": "test result"}]
    run.setdefault("evidence", []).extend({"tool": call["name"], **c} for c in checks)
    outputs = [str(p) for p in tr._result_paths(result)] if isinstance(result, dict) else []
    _task(studio, run, tr.VERIFYING, tools_used=call["name"])
    for c in checks:
        _task(studio, run, validation={"tool": call["name"], **c})
    for o in outputs:
        _task(studio, run, outputs=Path(o).name)
    if isinstance(result, dict) and result.get("error"):
        _task(studio, run, errors={"tool": call["name"], "error": _clean(studio, str(result["error"])[:300])})


def _task_final(studio, run) -> None:
    from tmi import task_records as tr

    _task(studio, run, tr.DELIVERING)
    status = tr.final_status(run.get("evidence") or [])
    _task(studio, run, status, final=run.get("final", "")[:2000])


def _askable_key(blocker: str) -> bool:
    from tmi.config import KEY_NAMES
    return any(name in (blocker or "") for name in KEY_NAMES)


def _preflight_block(studio, run, text: str) -> str | None:
    """Zero-token check of what the request clearly needs. Returns the blocker reply or None."""
    from tmi import preflight

    try:
        intents = preflight.request_intents(text, has_images=bool(run.get("allowed_paths")))
        for intent in intents:
            res = preflight.check(intent, studio.settings, remaining_usd=_remaining(studio),
                                  transport=getattr(studio, "transport", None))
            _task(studio, run, validation={"tool": "preflight", "id": f"preflight_{intent}",
                                            "passed": res["ok"], "detail": res["blocker"] or "ok"})
            if not res["ok"] and res["type"] == "missing_key" and _askable_key(res["blocker"]):
                continue  # the model asks for it with request_api_key instead of sending the owner to Settings
            if not res["ok"] and res["type"] in START_BLOCK_TYPES:
                return f"Can't do this yet: {res['blocker']} {res['hint']}"
    except Exception:  # noqa: BLE001 - preflight must never break chat
        return None
    return None


# ---------------------------------------------------------------- engine selection (v1 legacy loop, v2 AgentRuntime)
def start_run(studio, agent: dict, conv_id: str, text: str, chat_approval: str = "") -> dict:
    """Create a run (history-capped, redacted transcript) and record the user's message."""
    run = _start_run_v1(studio, agent, conv_id, text, chat_approval)
    from tmi.agent import studio as v2
    if v2.engine(studio) == "v2":
        v2.adopt(studio, run)
    return run


def advance(studio, run_id: str) -> dict:
    """Run the loop until a final answer or a pause. Safe to call from a job."""
    bind(studio)
    run = RUNS.get(run_id)
    if run is not None and run.get("engine") == "v2":
        from tmi.agent import studio as v2
        return v2.advance(studio, run_id)
    return _advance_v1(studio, run_id)


def resolve(studio, run_id: str, decision: str, value: str | None = None) -> dict:
    """Owner approves or denies the pending step. Returns the run view; caller then calls advance()."""
    bind(studio)
    run = RUNS.get(run_id)
    if run is not None and run.get("engine") == "v2":
        from tmi.agent import studio as v2
        return v2.resolve(studio, run_id, decision, value)
    return _resolve_v1(studio, run_id, decision, value)


def _start_run_v1(studio, agent: dict, conv_id: str, text: str, chat_approval: str = "") -> dict:
    from tmi import providers as prov

    with studio.db.message_scope(conv_id):
        history = [row for row in studio.db.messages(agent["id"], 24)
                   if row["role"] in ("user", "assistant") and not row["mock"]][-HISTORY_MESSAGES:]
        studio.db.add_message(agent["id"], "user", text, mock=False)
    system = SYSTEM + ("\nMemory: " + agent["memory"][:500] if agent.get("memory") else "")
    project = studio.db.conversation_project(agent["id"])
    if project:
        system += f"\nActive project: {project}."
    memory_saved: list[str] = []
    if memory_enabled(studio):
        try:
            from tmi.memory_store import MemoryError as MemError, extract_candidates

            store = memory_store_for(studio)
            block = store.context_block(text)
            if block:
                system = block + "\n\n" + system
            for cand in extract_candidates(text):
                try:
                    row = store.add(cand["text"], cand["category"], source_conversation=conv_id)
                    if not row.get("duplicate"):
                        memory_saved.append(row["text"])
                except MemError:
                    pass
        except Exception:  # noqa: BLE001 - memory must never break chat
            pass
    from tmi.tools.voice import detect_language, reply_language_instruction

    if detect_language(text) == "te":
        system += "\n" + reply_language_instruction("te")
    allowed_paths: list[str] = []
    try:
        from tmi.chat_files import list_chat_files

        allowed_paths = [item["path"] for item in list_chat_files(studio, agent["id"], conv_id)
                         if item.get("kind") == "image"]
    except Exception:  # noqa: BLE001
        pass
    if allowed_paths:
        system += f"\nImages attached to this chat: {len(allowed_paths)} (use vision_analyze / vision_ocr)."
    transcript = [{"role": "system", "content": system}]
    transcript += [{"role": r["role"], "content": _clean(studio, _clip(r["content"], HISTORY_CHARS))} for r in history]
    transcript.append({"role": "user", "content": _clean(studio, text)})
    cloud = agent["provider"]
    local = chat_approval in ("", "ollama") or prov.use_ollama_directly(studio.settings, cloud)
    authorized_code_root = None
    authorized_code_assist = None
    try:
        from tmi import code_workspace

        selected = code_workspace.current()
        ws_dir = getattr(selected, "data_dir", None)
        if ws_dir is not None and Path(ws_dir).resolve() == Path(studio.settings.data_dir).resolve():
            authorized_code_root = selected.root
            authorized_code_assist = selected.assist
    except (ValueError, AttributeError):
        pass
    run = {"id": uuid.uuid4().hex[:12], "agent_id": agent["id"], "conv_id": conv_id,
           "provider": "ollama" if local else cloud, "cloud": cloud, "chat_approval": "" if local else chat_approval,
           "used_usd": 0.0, "turns": 0, "transcript": transcript, "queue": [], "pending": None,
           "steps": [], "media": [], "status": "running", "final": "", "notice": "", "error": "",
           "tokens": [], "stream_turn": 0, "cancel": False,
           "authorized_code_root": authorized_code_root,
           "authorized_code_assist": authorized_code_assist,
           "allowed_paths": allowed_paths, "memory_saved": memory_saved}
    run["data_dir"] = str(Path(studio.settings.data_dir))
    bind(studio)
    RUNS[run["id"]] = run
    _LOCKS[run["id"]] = threading.Lock()
    run["request_text"] = text
    _task_create(studio, run, agent, text)
    _persist(run, studio)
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
        floor = 0.0002 if agent["model"] == "gpt-6-luna" else 0.02
        estimate = max(floor, openai_estimate_usd(rough_tokens(size), 400, agent["model"]))
    else:
        estimate = 0.05
    try:
        result = studio.gate.run_metered(provider=provider, operation="chat", estimate_usd=estimate,
                                         approval_id=run["chat_approval"], used_usd=run["used_usd"],
                                         run_id=run["id"],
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
        run["used_usd"] += openai_estimate_usd(int(usage["prompt_tokens"]),
                                               int(usage.get("completion_tokens", 0)), agent["model"])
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
    _verify(studio, run, call, result)
    _persist(run, studio)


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
    _task(studio, run, "VALIDATING", plan={"tool": call["name"],
                                           "args": _clean(studio, _short(call["arguments"] or {}))})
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
        _task(studio, run, "EXECUTING")
        try:
            result = tool.handler(studio, run, args)
        except Exception as exc:  # noqa: BLE001
            result = {"error": f"{type(exc).__name__}: {exc}"}
    else:
        agent = studio.db.get_agent(run["agent_id"])
        _task(studio, run, "EXECUTING")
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
        _task(studio, run, "WAITING_FOR_APPROVAL", approvals={"tool": call["name"], "kind": pause["kind"],
                                                              "id": pause.get("approval_id", ""), "status": "pending"})
        _persist(run, studio)
        return True
    _feed(studio, run, call, result if isinstance(result, dict) else {"result": result})
    return False


def _finish(studio, run, text: str) -> None:
    final = (text or "").strip() or "Done."
    if run["notice"]:
        final = f"({run['notice']})\n\n{final}"
    if run.get("memory_saved"):
        final += "\n\n*Saved to memory: " + "; ".join(run["memory_saved"]) + "*"
    run["final"] = _clean(studio, final)
    stored = run["final"] + "".join(f"\n\n[{Path(u).name}]({u})" for u in run["media"])
    with studio.db.message_scope(run["conv_id"]):
        studio.db.add_message(run["agent_id"], "assistant", stored, mock=False)
    _consume_chat_approval(studio, run)
    run["status"] = "done"
    _task_final(studio, run)
    _persist(run, studio)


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
    bind(studio)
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
                _task(studio, run, "CANCELLED", note="stopped by owner")
                _persist(run, studio)
            elif run["status"] == "interrupted":
                run["status"] = "cancelled"
                _task(studio, run, "CANCELLED", note="stopped by owner")
                _persist(run, studio)
        finally:
            lock.release()
    return view(run)


def _preflight_gate(studio, run) -> bool:
    """First advance only: answer a clearly blocked request without any model call. True when blocked."""
    if run["turns"] != 0 or run.get("preflight_done"):
        return False
    run["preflight_done"] = True
    _task(studio, run, "ANALYZING")
    blocker = _preflight_block(studio, run, run.get("request_text") or "")
    if not blocker:
        return False
    run["final"] = _clean(studio, blocker)
    with studio.db.message_scope(run["conv_id"]):
        studio.db.add_message(run["agent_id"], "assistant", run["final"], mock=False)
    run["status"] = "done"
    run["blocked"] = True
    _task(studio, run, "BLOCKED", note="preflight", errors={"tool": "preflight", "error": run["final"]})
    _task(studio, run, "DELIVERING")
    _task(studio, run, "FAILED", final=run["final"])
    _persist(run, studio)
    return True


def _settle_cancelled(studio, run) -> None:
    run["final"] = _clean(studio, _partial(run))
    with studio.db.message_scope(run["conv_id"]):
        studio.db.add_message(run["agent_id"], "assistant", (run["final"] + "\n\n" if run["final"] else "")
                              + "[Stopped by owner]", mock=False)
    _consume_chat_approval(studio, run)
    run["pending"] = None
    run["status"] = "cancelled"
    _task(studio, run, "CANCELLED", note="stopped by owner")
    _persist(run, studio)


def _settle_error(studio, run, exc) -> None:
    run["status"] = "error"
    run["error"] = _clean(studio, str(exc))
    partial = getattr(exc, "partial", "") or ""
    run["final"] = _clean(studio, partial) if partial else ""
    stored = (run["final"] + "\n\n" if run["final"] else "") + "Chat failed: " + run["error"]
    with studio.db.message_scope(run["conv_id"]):
        studio.db.add_message(run["agent_id"], "assistant", stored, mock=False)
    _task(studio, run, "FAILED", errors={"tool": "model", "error": run["error"][:300]})
    _persist(run, studio)


def _advance_v1(studio, run_id: str) -> dict:
    from tmi.streaming import RunCancelled

    run = RUNS.get(run_id)
    if run is None:
        raise ValueError("Unknown or expired run")
    with _LOCKS[run_id]:
        if run["status"] != "running":
            return view(run)
        if _preflight_gate(studio, run):  # answered without any model call (zero tokens)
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
                _task(studio, run, "PLANNING")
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
                _persist(run, studio)
        except RunCancelled:
            _settle_cancelled(studio, run)
            return view(run)
        except Exception as exc:  # noqa: BLE001
            _settle_error(studio, run, exc)
            return view(run)


def _resolve_v1(studio, run_id: str, decision: str, value: str | None = None) -> dict:
    run = RUNS.get(run_id)
    if run is None:
        raise ValueError("Unknown or expired run")
    with _LOCKS[run_id]:
        pending = run.get("pending")
        if run["status"] != "awaiting_approval" or not pending:
            raise ValueError("Nothing is waiting for approval")
        call = pending["call"]
        approved = decision == "approve"
        if pending["kind"] == "secret":
            if approved:
                save_secret(studio, pending["key_name"], value or "")  # ValueError -> 400, run stays paused
            run["pending"] = None
            run["status"] = "running"
            run["steps"][-1]["status"] = "done" if approved else "denied"
            _feed(studio, run, call, {"result": f"{pending['key_name']} saved locally. Retry the step that needed it."}
                  if approved else {"error": "The owner skipped adding this key. Do not ask again this run."})
            _persist(run, studio)
            return view(run)
        if pending["kind"] == "spend":
            row = studio.db.get_approval(pending["approval_id"])
            if approved and row["status"] == "pending":
                studio.gate.grant(row["id"])
            elif not approved and row["status"] == "pending":
                studio.gate.deny(row["id"])
            approved = studio.db.get_approval(row["id"])["status"] == "granted"
        run["pending"] = None
        run["status"] = "running"
        _task(studio, run, None, approvals={"tool": call["name"], "kind": pending["kind"],
                                            "id": pending.get("approval_id", ""),
                                            "status": "approved" if approved else "denied"})
        if not approved:
            if pending["kind"] == "edit":
                from tmi import code_workspace
                try:
                    code_workspace._run_workspace(run).reject(pending["edit_id"])
                except Exception:  # noqa: BLE001
                    pass
            _feed(studio, run, call, {"error": "The owner denied this step. Do not retry it."})
            run["steps"][-1]["status"] = "denied"
            _persist(run, studio)
            return view(run)
        _task(studio, run, "EXECUTING")
        try:
            result = _execute_action(studio, run, pending["action"], pending.get("approval_id", ""))
        except Exception as exc:  # noqa: BLE001
            result = {"error": f"{type(exc).__name__}: {exc}"}
        _feed(studio, run, call, result if isinstance(result, dict) else {"result": result})
        return view(run)


def sync_external(studio, run_id: str) -> str | None:
    """If the spend card was approved/denied elsewhere (global approval bar), return that decision."""
    bind(studio)
    run = RUNS.get(run_id)
    pending = run and run.get("pending")
    if not pending or pending["kind"] != "spend":
        return None
    row = studio.db.get_approval(pending["approval_id"])
    if row and row["status"] in ("granted", "denied"):
        return "approve" if row["status"] == "granted" else "deny"
    return None


# ---------------------------------------------------------------- scheduled runs
SCHEDULED_TITLE = "Scheduled"


def scheduled_conversation(studio, agent_id: str) -> str:
    for row in studio.db.conversations(agent_id):
        if row["title"] == SCHEDULED_TITLE:
            return row["id"]
    return studio.db.create_conversation(agent_id, SCHEDULED_TITLE)["id"]


def run_scheduled(studio, schedule: dict) -> dict:
    """Scheduler run_callback: one Auto run in the "Scheduled" conversation.

    The chat brain gets a pre-granted approval capped at schedule.max_cost_usd (0 = free Ollama only).
    Paid tools, patches, connector calls and desktop actions still pause for the owner.
    """
    from tmi import providers as prov

    agent = studio.db.get_agent(schedule.get("agent_id") or "") or studio.active_agent()
    cap = float(schedule.get("max_cost_usd") or 0)
    live = studio.settings.provider_mode == "live"
    cloud_ok = live and cap > 0 and not prov.use_ollama_directly(studio.settings, agent["provider"])
    if cloud_ok and cap > _remaining(studio) + 1e-9:
        return {"status": "skipped", "summary": "skipped: max cost exceeds the remaining budget"}
    approval = "ollama"
    if cloud_ok:
        row = studio.gate.request_spend(provider=agent["provider"], operation="chat", amount_usd=cap,
                                        note=f"Scheduled task '{schedule.get('name', '')}' (pre-approved cap)")
        studio.gate.grant(row["id"])
        approval = row["id"]
    else:
        try:
            free = prov.ollama_status(studio.settings)["model_installed"]
        except Exception:  # noqa: BLE001
            free = False
        if not free:
            return {"status": "skipped", "summary": "skipped: no free AI"}
    conv_id = scheduled_conversation(studio, agent["id"])
    text = str(schedule.get("prompt") or "")
    run = start_run(studio, agent, conv_id, text, approval)
    run["scheduled"] = schedule.get("id", "")
    view_ = advance(studio, run["id"])
    status = view_["status"]
    if status == "done":
        return {"status": "ok", "summary": f"(run {run['id']}) " + _short(view_["final"], 300), "run_id": run["id"]}
    if status == "awaiting_approval":
        return {"status": "waiting", "summary": f"(run {run['id']}) waiting for your approval in the Scheduled chat",
                "run_id": run["id"]}
    return {"status": "error", "summary": f"(run {run['id']}) " + (view_.get("error") or status), "run_id": run["id"]}
