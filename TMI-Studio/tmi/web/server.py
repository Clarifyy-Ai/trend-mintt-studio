"""FastAPI backend for the Trend Mintt Studio web UI.

Binds only to 127.0.0.1 (see tmi.webapp). Reuses Studio, Database, Gate,
JobRunner, config and integrations. Never returns or logs API key values.
"""

from __future__ import annotations

import importlib
import json
import hashlib
import hmac
import mimetypes
import os
import secrets
import shutil
import tempfile
import threading
from pathlib import Path
from typing import Callable

from fastapi import Body, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from tmi.config import KEY_NAMES, load_settings, parse_env_text, save_settings_values, settings_env_path, write_env_file
from tmi.paths import resource_path
from tmi.redact import mask, redact
from tmi.web import v1 as _v1

# Source checkout and the PyInstaller bundle both work. The install directory
# does not contain these files; they travel inside the frozen payload.
STATIC_DIR = resource_path("tmi", "web", "static")
DIST_DIR = resource_path("tmi", "web", "dist")
MEDIA_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp4", ".webm", ".mov", ".mp3", ".wav", ".m4a"}
MEDIA_ROOTS = {"episodes", "video_projects", "chat_files", "input_center", "universal_outputs", "media"}
SESSION_COOKIE = "tmi_local_session"
SETTING_FIELDS = {"TMI_PROVIDER_MODE", "TMI_BUDGET_INR", "TMI_ALLOW_LIVE_RUN",
                  "TMI_OLLAMA_FALLBACK", "TMI_OLLAMA_MODEL", "TMI_OPENAI_IMAGE_MODEL",
                  "TMI_CHAT_PROVIDER", "TMI_OPENAI_MODEL", "TMI_GEMINI_MODEL",
                  "TMI_SUPABASE_URL", "TMI_SUPABASE_MODE"}

# name -> callable(studio, payload: dict) -> dict
TOOL_REGISTRY: dict[str, Callable] = {}
TOOL_MODULES = ("image_gen", "video_gen", "code_assist", "web_research", "browser_control", "browser_agent", "terminal", "capabilities")


def register_tool(name: str, func: Callable) -> None:
    TOOL_REGISTRY[name] = func


TOOL_SPECS: dict[str, dict] = {}


def _allowed_media(root: Path, path: Path) -> bool:
    """Expose only media files from known project/output folders."""
    try:
        parts = path.resolve().relative_to(root.resolve()).parts
    except ValueError:
        return False
    return bool(parts and parts[0] in MEDIA_ROOTS and path.suffix.lower() in MEDIA_EXT)


def _adapt_handler(handler: Callable) -> Callable:
    """Tools use either handler(ctx, args) or handler(**kwargs); expose both as (studio, body)."""
    import inspect

    try:
        params = list(inspect.signature(handler).parameters)
    except (TypeError, ValueError):
        params = []
    if params[:2] == ["ctx", "args"]:
        return lambda studio, body: handler(studio, body or {})
    return lambda studio, body: handler(**(body or {}))


def _setup_tool_modules(studio) -> None:
    """Bind module-level tool state (workspace, research config) to this studio."""
    try:
        from tmi.tools import web_research
        search_provider = "tavily" if studio.settings.key_set("TAVILY_API_KEY") else "serper"
        llm_provider = "openai" if studio.settings.key_set("OPENAI_API_KEY") else \
            ("gemini" if studio.settings.key_set("GEMINI_API_KEY") else "openai")
        web_research.configure(settings=studio.settings, gate=studio.gate, transport=studio.transport,
                               search_provider=search_provider, llm_provider=llm_provider)
    except Exception:
        pass
    try:
        from tmi.tools import code_assist

        default_llm = "openai" if studio.settings.key_set("OPENAI_API_KEY") else \
            ("gemini" if studio.settings.key_set("GEMINI_API_KEY") else "openai")

        def _register(root: str, llm_provider: str = ""):
            chosen = llm_provider or default_llm
            if chosen not in {"openai", "gemini"}:
                raise ValueError("Code provider must be OpenAI or Gemini")
            code_assist.register_workspace(root, settings=studio.settings, gate=studio.gate,
                                           transport=studio.transport, llm_provider=chosen)
            return {"workspace": str(root)}

        TOOL_REGISTRY["code_register_workspace"] = lambda st, body: _register(**(body or {}))
    except Exception:
        pass


def load_tools() -> dict[str, Callable]:
    """Import optional tmi.tools.* modules. Supported shapes: register(registry),
    TOOLS dict, or a module-level run(ctx, payload). Missing modules are skipped."""
    for mod_name in TOOL_MODULES:
        try:
            module = importlib.import_module(f"tmi.tools.{mod_name}")
        except ImportError:
            continue
        except Exception:  # a broken optional tool must not break the app
            continue
        try:
            if callable(getattr(module, "register", None)):
                module.register(TOOL_REGISTRY)
            elif isinstance(getattr(module, "TOOLS", None), dict):
                TOOL_REGISTRY.update(module.TOOLS)
            elif isinstance(getattr(module, "TOOLS", None), list):
                for spec in module.TOOLS:
                    TOOL_REGISTRY[spec["name"]] = _adapt_handler(spec["handler"])
                    TOOL_SPECS[spec["name"]] = {k: v for k, v in spec.items() if k != "handler"}
            elif callable(getattr(module, "run", None)):
                TOOL_REGISTRY.setdefault(mod_name, module.run)
        except Exception:
            continue
    return TOOL_REGISTRY


def _clean(studio, value):
    secrets = studio.settings.secret_values()
    if isinstance(value, str):
        return redact(value, secrets) if secrets else value
    if isinstance(value, dict):
        return {k: _clean(studio, v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean(studio, v) for v in value]
    return value


CSP_TEMPLATE = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data: blob:; media-src 'self' data: blob:; font-src 'self' data:; "
                "connect-src 'self' ws://{host}; worker-src 'self' blob:; object-src 'none'; base-uri 'self'; "
                "form-action 'self'; frame-ancestors 'none'")


def _pinned_token() -> str:
    """SECURITY_AUDIT S6: TMI_WEB_TOKEN pins the session token only with the dev flag TMI_DEV_PIN_TOKEN=1
    (never in a packaged build). Otherwise every launch gets a fresh random token."""
    import logging
    import sys

    token = os.environ.get("TMI_WEB_TOKEN", "")
    if not token:
        return ""
    dev = os.environ.get("TMI_DEV_PIN_TOKEN", "").strip().lower() in ("1", "true", "yes")
    log = logging.getLogger("tmi.web")
    if not dev or getattr(sys, "frozen", False):
        log.warning("TMI_WEB_TOKEN ignored: token pinning needs TMI_DEV_PIN_TOKEN=1 in a source (dev) run")
        return ""
    if len(token) < 32:
        log.warning("TMI_WEB_TOKEN ignored: it must be at least 32 characters")
        return ""
    log.warning("TMI_WEB_TOKEN pins the local API session token (dev flag TMI_DEV_PIN_TOKEN=1)")
    return token


def chat_estimate_usd(studio, agent: dict, text: str) -> float:
    """Same provisional cap the desktop GUI shows before a live chat."""
    from tmi.catalog import openai_estimate_usd, rough_tokens
    from tmi.providers import use_ollama_directly

    if use_ollama_directly(studio.settings, agent["provider"]):
        return 0.0
    if agent["provider"] == "openai":
        history = [row["content"] for row in studio.db.messages(agent["id"], 24)
                   if row["role"] in ("user", "assistant") and not row["mock"]]
        prompt = agent["system_prompt"] + (agent.get("memory") or "") + "\n".join(history[-12:]) + text
        floor = 0.005 if agent.get("model") == "gpt-6-luna" else 0.15
        amount = max(floor, openai_estimate_usd(rough_tokens(prompt), 400, agent.get("model", "")) * 3)
    else:
        per_turn = studio.settings.estimates.get(f"{agent['provider']}_chat") or 0.05
        amount = max(0.15, float(per_turn) * 3)
    return round(amount, 4)


def create_app(studio=None) -> FastAPI:
    if studio is None:
        from tmi.paths import data_dir
        from tmi.studio import Studio

        studio = Studio.open(data_path=data_dir(), start_workers=True)
    try:
        from tmi.observability.logging import configure, register_secret_provider

        configure(studio.settings.data_dir)
        register_secret_provider(lambda: studio.settings.secret_values())
    except Exception:
        pass
    load_tools()
    _setup_tool_modules(studio)
    try:
        from tmi import auto_agent
        auto_agent.load_runs(studio)
    except Exception:
        pass
    try:
        from tmi.tools import browser_agent
        browser_agent.register_job(studio)
    except Exception:
        pass
    app = FastAPI(title="Trend Mintt Studio", docs_url=None, redoc_url=None)
    app.state.studio = studio
    from tmi.web.routes_tasks import router as _tasks_router; app.include_router(_tasks_router)  # noqa: E702
    app.include_router(importlib.import_module("tmi.web.routes_timeline").router)
    app.include_router(importlib.import_module("tmi.web.routes_budget_voice").build_router(app, studio))
    app.include_router(importlib.import_module("tmi.web.routes_voice_mode").build_router(app, studio))
    app.include_router(importlib.import_module("tmi.web.routes_documents").build_router(app, studio))
    app.include_router(importlib.import_module("tmi.web.routes_orchestrator").build_router(app, studio))
    app.include_router(importlib.import_module("tmi.web.routes_operator").build_router(app, studio))
    app.include_router(importlib.import_module("tmi.web.routes_dashboard").build_router(app, studio))
    app.include_router(importlib.import_module("tmi.web.routes_product").router)
    app.include_router(importlib.import_module("tmi.web.routes_database").build_router(app, studio))
    # Per-launch API token: sent as an HttpOnly cookie (browser) or `Authorization: Bearer` (tools/tests).
    # It is never handed to an anonymous GET /; the window exchanges a one-time bootstrap token for it.
    app.state.local_session = _pinned_token() or secrets.token_urlsafe(32)
    app.state.bootstrap_token = secrets.token_urlsafe(32)
    app.state.bootstrap_used = False
    app.state.allowed_port = None  # set by the launcher to pin the Host header to the exact port
    bootstrap_lock = threading.Lock()
    composite_approval_lock = threading.Lock()

    def _host_allowed(request: Request) -> bool:
        host = request.headers.get("host", "").lower()
        if host.startswith("["):
            name, _, rest = host.partition("]")
            name += "]"
            port = rest[1:] if rest.startswith(":") else ""
        else:
            name, _, port = host.partition(":")
        if name == "testserver" and not port and request.client and request.client.host == "testclient":
            return True  # in-process Starlette TestClient only; real sockets always carry an IP
        if name not in {"127.0.0.1", "localhost", "[::1]"}:
            return False
        want = app.state.allowed_port
        return want is None or port == str(want)

    def _authorized(request: Request) -> bool:
        expected = app.state.local_session
        supplied = request.cookies.get(SESSION_COOKIE, "")
        if supplied and hmac.compare_digest(supplied, expected):
            return True
        auth = request.headers.get("authorization", "")
        if auth[:7].lower() == "bearer ":
            return hmac.compare_digest(auth[7:].strip(), expected)
        return False

    @app.middleware("http")
    async def local_session_guard(request: Request, call_next):
        """Keep other origins and other local processes from driving this local desktop API."""
        if not _host_allowed(request):
            return JSONResponse({"detail": "Local host required"}, status_code=403)
        host = request.headers.get("host", "").lower()
        if request.headers.get("sec-fetch-site", "").lower() == "cross-site":
            return JSONResponse({"detail": "Cross-site requests are blocked"}, status_code=403)
        origin = request.headers.get("origin")
        if origin and origin.rstrip("/").lower() != f"http://{host}":
            return JSONResponse({"detail": "Origin mismatch"}, status_code=403)
        path = request.url.path
        boot = request.query_params.get("tmi_bootstrap")
        if path == "/" and request.method == "GET" and boot is not None:
            with bootstrap_lock:
                ok = not app.state.bootstrap_used and hmac.compare_digest(boot, app.state.bootstrap_token)
                if ok:
                    app.state.bootstrap_used = True
            if not ok:
                return JSONResponse({"detail": "Bootstrap link already used or invalid"}, status_code=403)
            response = RedirectResponse("/app/" if DIST_DIR.is_dir() else "/", status_code=303)
            response.set_cookie(SESSION_COOKIE, app.state.local_session,
                                httponly=True, samesite="strict", path="/")
            response.headers["Cache-Control"] = "no-store"
            response.headers["Referrer-Policy"] = "no-referrer"
            return response
        # /api/v1/hooks/{id}/{secret}: routine webhooks authenticate by their path secret instead.
        public = (path in {"/", "/app", "/api/health", "/favicon.ico"}
                  or path.startswith("/static/") or path.startswith("/app/")
                  or path.startswith(_v1.WEBHOOK_PREFIX))
        if not public and not _authorized(request):
            return JSONResponse({"detail": "Open the TMI Studio window to start a local session"},
                                status_code=401)
        return await call_next(request)

    @app.middleware("http")
    async def content_security_policy(request: Request, call_next):
        """SECURITY_AUDIT S13: same-origin only CSP (model output is rendered as markdown in the UI)."""
        response = await call_next(request)
        host = request.headers.get("host", "").lower()
        response.headers.setdefault("Content-Security-Policy", CSP_TEMPLATE.format(host=host))
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        return response

    def _ws_authorized(ws) -> bool:
        """Same checks for the /ws events socket (HTTP middleware does not see websockets)."""
        if not _host_allowed(ws):
            return False
        host = ws.headers.get("host", "").lower()
        origin = ws.headers.get("origin")
        if origin and origin.rstrip("/").lower() != f"http://{host}":
            return False
        return _authorized(ws)

    from tmi.paths import data_dir as _data_dir
    app.state.v1 = _v1.mount_v1(app, _authorized, _ws_authorized, _data_dir())
    # One memory store and one approval inbox for this Studio (MASTER_ARCHITECTURE section 5).
    from tmi import approval_inbox as _inbox
    from tmi.memory.unified import store_for as _memory_store_for
    app.state.v1.memory = _memory_store_for(studio.settings.data_dir)
    _owner_inbox = _inbox.inbox_for(studio)
    _inbox.wire_owner_gate(_owner_inbox, app.state.v1.approvals)
    _inbox.wire_routines(_owner_inbox, app.state.v1.routines)
    _inbox.register_auto_runs(studio)
    app.state.approval_inbox = _owner_inbox

    def agent_or_active(agent_id: str | None) -> dict:
        if agent_id:
            agent = studio.db.get_agent(agent_id)
            if not agent:
                raise HTTPException(404, "Unknown agent")
            return agent
        return studio.active_agent()

    def conversation(agent_id: str, conv_id: str) -> dict:
        for row in studio.db.conversations(agent_id):
            if row["id"] == conv_id:
                return row
        raise HTTPException(404, "Unknown conversation")

    def chat_approval_note(agent: dict, conv_id: str, text: str) -> str:
        return (f"One live chat message with {agent['name']} ({agent['model']}); provisional authorization cap "
                f"{_input_tag('chat', agent['id'], conv_id, text)}")

    def require_chat_approval(approval_id: str, agent: dict, conv_id: str, text: str) -> None:
        row = studio.db.get_approval(approval_id) if approval_id else None
        if not row or row["status"] != "granted" or row["kind"] != "spend" \
                or row["provider"] != agent["provider"] or row["operation"] != "chat" \
                or row["note"] != chat_approval_note(agent, conv_id, text):
            raise HTTPException(400, "Approval does not match this chat request")

    @app.exception_handler(ValueError)
    async def _value_error(_req, exc):
        return JSONResponse({"detail": _clean(studio, str(exc))}, status_code=400)

    # ---- basics -------------------------------------------------------
    @app.get("/api/health")
    def health():
        return {"ok": True, "mode": studio.settings.provider_mode, "tools": sorted(TOOL_REGISTRY)}

    @app.get("/api/agents")
    def agents():
        active = studio.active_agent()["id"]
        return {"active": active, "agents": [
            {k: a[k] for k in ("id", "name", "provider", "model", "context_label") if k in a}
            for a in studio.db.agents()]}

    @app.post("/api/agents/{agent_id}/select")
    def select_agent(agent_id: str):
        agent_or_active(agent_id)
        studio.select_agent(agent_id)
        return {"active": agent_id}

    # ---- conversations ------------------------------------------------
    @app.get("/api/conversations")
    def list_conversations(q: str = "", agent_id: str | None = None):
        agent = agent_or_active(agent_id)
        rows = studio.db.search_conversations(agent["id"], q) if q.strip() else studio.db.conversations(agent["id"])
        return {"agent_id": agent["id"], "active": studio.db.active_conversation_id(agent["id"]),
                "conversations": rows}

    @app.post("/api/conversations")
    def new_conversation(body: dict = Body(default={})):
        agent = agent_or_active(body.get("agent_id"))
        row = studio.db.create_conversation(agent["id"], body.get("title") or "New conversation")
        studio.db.select_conversation(agent["id"], row["id"])
        return row

    @app.patch("/api/conversations/{conv_id}")
    def rename_conversation(conv_id: str, body: dict = Body(...)):
        agent = agent_or_active(body.get("agent_id"))
        conversation(agent["id"], conv_id)
        return studio.db.rename_conversation(agent["id"], conv_id, str(body.get("title", "")))

    @app.delete("/api/conversations/{conv_id}")
    def delete_conversation(conv_id: str, agent_id: str | None = None):
        agent = agent_or_active(agent_id)
        conversation(agent["id"], conv_id)
        return {"active": studio.db.delete_conversation(agent["id"], conv_id)}

    @app.post("/api/conversations/{conv_id}/select")
    def select_conversation(conv_id: str, agent_id: str | None = None):
        agent = agent_or_active(agent_id)
        conversation(agent["id"], conv_id)
        return studio.db.select_conversation(agent["id"], conv_id)

    @app.get("/api/conversations/{conv_id}/messages")
    def messages(conv_id: str, agent_id: str | None = None):
        agent = agent_or_active(agent_id)
        conversation(agent["id"], conv_id)
        with studio.db.message_scope(conv_id):
            rows = studio.db.messages(agent["id"], 200)
        return {"messages": _clean(studio, rows)}

    @app.post("/api/conversations/{conv_id}/messages", status_code=202)
    def send_message(conv_id: str, body: dict = Body(...)):
        text = str(body.get("text", "")).strip()
        if not text:
            raise HTTPException(400, "Message is empty")
        agent = agent_or_active(body.get("agent_id"))
        conversation(agent["id"], conv_id)
        studio.db.select_conversation(agent["id"], conv_id)
        approval_id = str(body.get("approval_id") or "")
        from tmi import providers as prov
        if (studio.settings.provider_mode == "live" and not text.startswith("/") and not approval_id
                and prov.use_ollama_directly(studio.settings, agent["provider"])
                and prov.ollama_status(studio.settings)["model_installed"]):
            # No cloud key: answer with local Ollama, no approval, $0.
            job_id = studio.enqueue_chat(agent["id"], text, live_approval="ollama")
            return {"status": "queued", "job_id": job_id, "provider": "ollama"}
        if studio.settings.provider_mode == "live" and not text.startswith("/"):
            key = prov.CLOUD_KEYS.get(agent["provider"], "GEMINI_API_KEY")
            if not studio.settings.key_set(key):
                raise HTTPException(400, f"Add {key} in Settings before live chat.")
            note = chat_approval_note(agent, conv_id, text)
            if not approval_id:
                amount = chat_estimate_usd(studio, agent, text)
                remaining = studio.settings.budget_usd - studio.db.spent_usd()
                if amount > remaining:
                    raise HTTPException(400, "This chat estimate exceeds the remaining budget.")
                row = studio.gate.request_spend(
                    provider=agent["provider"], operation="chat", amount_usd=amount,
                    note=note)
                return {"status": "approval_required", "approval": _approval_view(row)}
            require_chat_approval(approval_id, agent, conv_id, text)
        job_id = studio.enqueue_chat(agent["id"], text, live_approval=approval_id)
        return {"status": "queued", "job_id": job_id}

    # ---- auto agent: the model picks tools itself ----------------------
    from tmi import auto_agent

    def _auto_job(payload: dict) -> dict:
        return {"run_id": payload["run_id"], "status": auto_agent.advance(studio, payload["run_id"])["status"]}

    studio.jobs.register("auto_chat", _auto_job)

    def _auto_enqueue(run_id: str) -> str:
        return studio.jobs.enqueue("auto_chat", {"run_id": run_id}, lane="interactive")

    @app.post("/api/conversations/{conv_id}/auto", status_code=202)
    def send_auto(conv_id: str, body: dict = Body(...)):
        text = str(body.get("text", "")).strip()
        if not text:
            raise HTTPException(400, "Message is empty")
        from tmi import providers as prov
        agent = agent_or_active(body.get("agent_id"))
        conversation(agent["id"], conv_id)
        live = studio.settings.provider_mode == "live" and not text.startswith("/")
        direct = live and prov.use_ollama_directly(studio.settings, agent["provider"])
        if not live or (direct and not prov.ollama_status(studio.settings)["model_installed"]):
            return send_message(conv_id, body)  # mock mode / slash commands / no brain: classic chat
        approval_id = str(body.get("approval_id") or "")
        if not direct:
            if not approval_id:
                result = send_message(conv_id, body)  # returns approval_required without queueing
                if result.get("status") == "approval_required":
                    return result
            require_chat_approval(approval_id, agent, conv_id, text)
        studio.db.select_conversation(agent["id"], conv_id)
        run = auto_agent.start_run(studio, agent, conv_id, text, "ollama" if direct else approval_id)
        job_id = _auto_enqueue(run["id"])
        return {"status": "queued", "run_id": run["id"], "job_id": job_id, "provider": run["provider"]}

    @app.get("/api/auto/runs/{run_id}")
    def auto_run(run_id: str):
        run = auto_agent.RUNS.get(run_id)
        if run is None:
            raise HTTPException(404, "Unknown or expired run")
        decision = auto_agent.sync_external(studio, run_id)
        if decision:
            auto_agent.resolve(studio, run_id, decision)
            _auto_enqueue(run_id)
        return auto_agent.view(run)

    @app.post("/api/auto/runs/{run_id}/cancel")
    def auto_cancel(run_id: str):
        try:
            return auto_agent.cancel(studio, run_id)
        except ValueError as exc:
            raise HTTPException(404, str(exc))

    @app.get("/api/auto/runs/{run_id}/stream")
    def auto_stream(run_id: str, max_seconds: float = 1800.0):
        """Server-sent events: step, approval, token, final, error, done (polling stays available)."""
        import json as _json
        import time as _time

        from fastapi.responses import StreamingResponse

        if auto_agent.RUNS.get(run_id) is None:
            raise HTTPException(404, "Unknown or expired run")

        def sse(event: str, data) -> str:
            return f"event: {event}\ndata: {_json.dumps(data, ensure_ascii=False, default=str)}\n\n"

        def events():
            run = auto_agent.RUNS[run_id]
            sent_tokens, step_sigs, pending_sig = 0, [], ""
            started = last_beat = _time.monotonic()
            while True:
                decision = auto_agent.sync_external(studio, run_id)
                if decision:
                    try:
                        auto_agent.resolve(studio, run_id, decision)
                        _auto_enqueue(run_id)
                    except ValueError:
                        pass
                tokens = run.get("tokens", [])
                while sent_tokens < len(tokens):
                    tok = tokens[sent_tokens]
                    sent_tokens += 1
                    yield sse("token", {"turn": tok["turn"], "text": tok["text"]})
                for i, step in enumerate(list(run["steps"])):
                    sig = _json.dumps(step, sort_keys=True, default=str)
                    if i >= len(step_sigs) or step_sigs[i] != sig:
                        if i < len(step_sigs):
                            step_sigs[i] = sig
                        else:
                            step_sigs.append(sig)
                        yield sse("step", {"index": i, **step})
                pending = auto_agent.view(run)["pending"]
                psig = _json.dumps(pending, sort_keys=True, default=str) if pending else ""
                if psig != pending_sig:
                    pending_sig = psig
                    yield sse("approval", {"pending": pending})
                status = run["status"]
                if status in ("done", "cancelled", "error"):
                    view = auto_agent.view(run)
                    if status == "error":
                        yield sse("error", {"error": view["error"], "partial": view["final"]})
                    else:
                        yield sse("final", {"final": view["final"], "media": view["media"],
                                            "notice": view["notice"], "status": status})
                    yield sse("done", {"status": status})
                    return
                now = _time.monotonic()
                if now - started > max_seconds:
                    yield sse("done", {"status": status, "timeout": True})
                    return
                if now - last_beat > 15:
                    last_beat = now
                    yield ": keep-alive\n\n"
                _time.sleep(0.04)

        return StreamingResponse(events(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.post("/api/auto/runs/{run_id}/resolve")
    def auto_resolve(run_id: str, body: dict = Body(...)):
        decision = str(body.get("decision", ""))
        if decision not in ("approve", "deny"):
            raise HTTPException(400, "decision must be approve or deny")
        try:
            result = auto_agent.resolve(studio, run_id, decision, body.get("value"))
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        _auto_enqueue(run_id)
        return result

    # ---- MCP connectors ---------------------------------------------------
    from tmi import mcp_client

    def _store_connector_secrets(updates: dict[str, str]) -> None:
        if not updates:
            return
        path = env_path()
        try:  # MCP_* connector secrets go to the vault (Windows Credential Manager), not .env
            from tmi.config import save_settings_values
            save_settings_values(path, updates, studio.settings.vault)
        except (OSError, ValueError) as exc:
            raise HTTPException(400, f"Could not save secret: {type(exc).__name__}")
        studio.settings = load_settings(studio.settings.project_root, env_file=path,
                                        data_path=studio.settings.data_dir)
        studio.gate.settings = studio.settings
        studio.jobs.secrets = studio.settings.secret_values()

    def _connector_secrets(rec: dict, body: dict) -> dict[str, str]:
        """Secret values typed in the UI -> MCP_* .env entries; the record keeps only key names."""
        updates = {}
        if rec["type"] == "stdio":
            for var, value in (body.get("secrets") or {}).items():
                value = str(value or "").strip()
                if not value:
                    continue
                if not mcp_client.ENV_RE.match(str(var)):
                    raise HTTPException(400, "Bad environment variable name")
                key = rec.setdefault("env", {}).get(var) or mcp_client.secret_key_for(rec["name"], var)
                rec["env"][var] = key
                updates[key] = value
        else:
            token = str(body.get("token") or "").strip()
            if token:
                rec["token_key"] = rec.get("token_key") or mcp_client.secret_key_for(rec["name"], "TOKEN")
                updates[rec["token_key"]] = token
        return updates

    def _connectors_view():
        return {"connectors": [mcp_client.public(c, studio.settings) for c in mcp_client.load(studio.settings)],
                "suggestions": [{"intent": k, "label": v[0], "server": v[1]} for k, v in mcp_client.SUGGESTIONS.items()],
                "policies": list(mcp_client.POLICIES)}

    @app.get("/api/connectors")
    def connectors_list():
        return _connectors_view()

    @app.post("/api/connectors")
    def connectors_add(body: dict = Body(...)):
        rec = mcp_client.normalize(body)
        connectors = mcp_client.load(studio.settings)
        if any(c["name"] == rec["name"] for c in connectors):
            raise HTTPException(400, "A connector with this name already exists")
        if rec["type"] == "stdio" and body.get("approve_command") is not None:
            try:  # the owner confirmed this exact command line in the add dialog (S4)
                mcp_client.approve_command(rec, str(body.get("approve_command")))
            except ValueError as exc:
                raise HTTPException(400, str(exc))
        updates = _connector_secrets(rec, body)
        _store_connector_secrets(updates)
        connectors.append(rec)
        mcp_client.save(studio.settings, connectors)
        return _connectors_view()

    @app.patch("/api/connectors/{name}")
    def connectors_update(name: str, body: dict = Body(...)):
        connectors = mcp_client.load(studio.settings)
        rec = next((c for c in connectors if c["name"] == name), None)
        if rec is None:
            raise HTTPException(404, "Unknown connector")
        if "enabled" in body:
            rec["enabled"] = bool(body["enabled"])
        for tool, pol in (body.get("policies") or {}).items():
            if pol not in mcp_client.POLICIES:
                raise HTTPException(400, "policy must be ask, auto or off")
            rec.setdefault("policies", {})[str(tool)] = pol
        if body.get("default_policy") in mcp_client.POLICIES:
            rec["default_policy"] = body["default_policy"]
        _store_connector_secrets(_connector_secrets(rec, body))
        mcp_client.save(studio.settings, connectors)
        mcp_client.MANAGER.drop(studio.settings.data_dir, name)
        return _connectors_view()

    @app.post("/api/connectors/{name}/approve-command")
    def connectors_approve_command(name: str, body: dict = Body(...)):
        """Owner approves the exact stdio command line (body.command_line must match what is shown)."""
        connectors = mcp_client.load(studio.settings)
        rec = next((c for c in connectors if c["name"] == name), None)
        if rec is None:
            raise HTTPException(404, "Unknown connector")
        try:
            mcp_client.approve_command(rec, str(body.get("command_line") or ""))
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        mcp_client.save(studio.settings, connectors)
        mcp_client.MANAGER.drop(studio.settings.data_dir, name)
        return _connectors_view()

    @app.post("/api/connectors/{name}/test")
    def connectors_test(name: str):
        if mcp_client.get(studio.settings, name) is None:
            raise HTTPException(404, "Unknown connector")
        try:
            tools = mcp_client.refresh_tools(studio.settings, name)
        except mcp_client.MCPError as exc:
            return {"ok": False, "error": _clean(studio, str(exc)), **_connectors_view()}
        return {"ok": True, "tools": [{"name": t["name"], "description": _clean(studio, t["description"][:200])}
                                      for t in tools], **_connectors_view()}

    @app.delete("/api/connectors/{name}")
    def connectors_remove(name: str):
        connectors = mcp_client.load(studio.settings)
        rec = next((c for c in connectors if c["name"] == name), None)
        if rec is None:
            raise HTTPException(404, "Unknown connector")
        mcp_client.MANAGER.drop(studio.settings.data_dir, name)
        mcp_client.save(studio.settings, [c for c in connectors if c["name"] != name])
        keys = list((rec.get("env") or {}).values()) + ([rec["token_key"]] if rec.get("token_key") else [])
        _store_connector_secrets({k: "" for k in keys if k.startswith(mcp_client.secret_key_for(name, ""))})
        return _connectors_view()

    # ---- code workspace (Cursor-like view) -----------------------------
    from tmi import code_workspace as cw
    from tmi.tools import terminal as term

    def _ws_or_400():
        try:
            return cw.current()
        except ValueError as exc:
            raise HTTPException(400, str(exc))

    def _ws_info(ws):
        return {"root": str(ws.root), "name": ws.root.name, "auto_accept": ws.auto_accept,
                "pending": ws.pending(), "recent": cw.recent(studio.settings)}

    @app.get("/api/code/workspace")
    def code_workspace_info():
        ws = cw._CURRENT.get("ws")
        if ws is None:
            return {"root": None, "recent": cw.recent(studio.settings)}
        return _ws_info(ws)

    @app.post("/api/code/open")
    def code_open(body: dict = Body(...)):
        return _ws_info(cw.open_workspace(str(body.get("root") or ""), studio.settings))

    @app.get("/api/code/tree")
    def code_tree(path: str = ""):
        return {"path": path, "entries": _ws_or_400().tree(path)}

    @app.get("/api/code/file")
    def code_file(path: str):
        return _ws_or_400().read(path)

    @app.post("/api/code/save")
    def code_save(body: dict = Body(...)):
        return _ws_or_400().save(str(body.get("path") or ""), body.get("text"))

    @app.post("/api/code/undo")
    def code_undo():
        return _ws_or_400().undo()

    @app.post("/api/code/settings")
    def code_settings(body: dict = Body(...)):
        ws = _ws_or_400()
        if "auto_accept" in body:
            ws.auto_accept = bool(body["auto_accept"])
        return _ws_info(ws)

    @app.get("/api/code/edits")
    def code_edits():
        try:
            ws = cw.current()
        except ValueError:
            return {"edits": []}  # no workspace open yet: nothing pending
        return {"edits": _clean(studio, ws.pending())}

    @app.post("/api/code/edits/{edit_id}/{decision}")
    def code_edit_decide(edit_id: str, decision: str):
        if decision not in ("accept", "reject"):
            raise HTTPException(404, "Use accept or reject")
        ws = _ws_or_400()
        run_id = cw.find_run_for_edit(edit_id)
        if run_id:  # the agent is paused on this edit: resolve the run, then let it continue
            auto_agent.resolve(studio, run_id, "approve" if decision == "accept" else "deny")
            _auto_enqueue(run_id)
            return {"edit": cw.public_edit(ws._edit(edit_id)), "run_id": run_id}
        edit = ws.accept(edit_id) if decision == "accept" else ws.reject(edit_id)
        return {"edit": edit}

    @app.post("/api/code/terminal/propose")
    def code_term_propose(body: dict = Body(...)):
        ws = _ws_or_400()
        rec = term.get_manager(studio).propose(str(body.get("command") or ""), str(body.get("shell") or "powershell"),
                                               str(ws.root), str(body.get("reason") or "Typed in the Code terminal"))
        return {"command": term.get_manager(studio)._public(rec)}

    @app.get("/api/code/terminal/{cmd_id}")
    def code_term_get(cmd_id: str):
        rec = term.get_manager(studio).records.get(cmd_id)
        if rec is None:
            raise HTTPException(404, "Unknown command")
        return {"command": term.get_manager(studio)._public(rec)}

    @app.post("/api/code/terminal/{cmd_id}/run")
    def code_term_run(cmd_id: str):
        from tmi import terminal_stream
        mgr = term.get_manager(studio)
        try:
            rec = mgr.approve(cmd_id)
            terminal_stream.start(mgr, cmd_id)
        except (KeyError, ValueError, PermissionError) as exc:
            raise HTTPException(400, str(exc).strip("'\""))
        return {"command": mgr._public(rec), "status": "started", "stream": f"/api/code/terminal/{cmd_id}/stream"}

    @app.get("/api/code/terminal/{cmd_id}/stream")
    def code_term_stream(cmd_id: str):
        import json as _json
        from fastapi.responses import StreamingResponse
        from tmi import terminal_stream
        mgr = term.get_manager(studio)
        rec = mgr.records.get(cmd_id)
        if rec is None:
            raise HTTPException(404, "Unknown command")
        run = terminal_stream.get(cmd_id)
        if run is None:
            if rec["status"] in ("blocked", "pending", "approved", "denied"):
                raise HTTPException(409, f"Command is '{rec['status']}'; it must be approved and started before streaming.")
        def sse(event, data):
            return f"event: {event}\ndata: {_json.dumps(data, ensure_ascii=False)}\n\n"
        def gen():
            if run is None:  # ran outside the stream runner (e.g. agent): replay the stored result
                for stream in ("stdout", "stderr"):
                    for line in (rec.get(stream) or "").splitlines():
                        yield sse("line", {"stream": stream, "text": terminal_stream.strip_ansi(line)})
                yield sse("exit", {"code": rec.get("exit_code"), "status": rec.get("status")})
                return
            for ev in run.iter_events():
                if ev is None:
                    yield ": keep-alive\n\n"
                    continue
                yield sse(ev["type"], {k: v for k, v in ev.items() if k != "type"})
        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.post("/api/code/terminal/{cmd_id}/stop")
    def code_term_stop(cmd_id: str):
        from tmi import terminal_stream
        mgr = term.get_manager(studio)
        if cmd_id not in mgr.records:
            raise HTTPException(404, "Unknown command")
        run = terminal_stream.get(cmd_id)
        stopped = bool(run and run.stop())
        return {"stopped": stopped, "command": mgr._public(mgr.records[cmd_id])}

    @app.post("/api/code/terminal/{cmd_id}/deny")
    def code_term_deny(cmd_id: str):
        try:
            return {"command": term.get_manager(studio).deny(cmd_id)}
        except KeyError as exc:
            raise HTTPException(404, str(exc))

    @app.post("/api/code/agent", status_code=202)
    def code_agent(body: dict = Body(...)):
        text = str(body.get("text", "")).strip()
        if not text:
            raise HTTPException(400, "Message is empty")
        _ws_or_400()
        from tmi import providers as prov
        agent = agent_or_active(body.get("agent_id"))
        conv_id = str(body.get("conv_id") or studio.db.active_conversation_id(agent["id"]))
        conversation(agent["id"], conv_id)
        if studio.settings.provider_mode != "live":
            raise HTTPException(400, "The coding agent needs Live mode (or local Ollama) in Settings.")
        direct = prov.use_ollama_directly(studio.settings, agent["provider"])
        approval_id = str(body.get("approval_id") or "")
        if direct and not prov.ollama_status(studio.settings)["model_installed"]:
            raise HTTPException(400, "No AI brain: add an API key or install an Ollama model in Settings.")
        if not direct:
            if not approval_id:
                result = send_message(conv_id, {**body, "text": text})
                if result.get("status") == "approval_required":
                    return result
            require_chat_approval(approval_id, agent, conv_id, text)
        run = cw.start_coding_run(studio, agent, conv_id, text, "ollama" if direct else approval_id,
                                  int(body.get("max_iterations") or cw.DEFAULT_MAX_ITERATIONS))
        job_id = _auto_enqueue(run["id"])
        return {"status": "queued", "run_id": run["id"], "job_id": job_id, "provider": run["provider"]}

    @app.post("/api/conversations/{conv_id}/attachments")
    async def attach(conv_id: str, file: UploadFile = File(...), agent_id: str | None = None):
        from tmi.chat_files import MAX_BYTES, attach_chat_file

        agent = agent_or_active(agent_id)
        conversation(agent["id"], conv_id)
        studio.db.select_conversation(agent["id"], conv_id)
        name = Path(file.filename or "upload").name
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / name
            with path.open("wb") as handle:
                copied = 0
                while chunk := await file.read(1024 * 1024):
                    copied += len(chunk)
                    if copied > MAX_BYTES:
                        raise HTTPException(413, "Attachment exceeds the 512 MB limit")
                    handle.write(chunk)
            item = attach_chat_file(studio, agent["id"], path)
        return _clean(studio, item)

    # ---- jobs ---------------------------------------------------------
    @app.get("/api/jobs")
    def jobs(limit: int = 30):
        return {"jobs": _clean(studio, studio.db.jobs(min(max(limit, 1), 200)))}

    @app.get("/api/jobs/{job_id}")
    def job(job_id: str):
        row = studio.db.get_job(job_id)
        if not row:
            raise HTTPException(404, "Unknown job")
        return _clean(studio, row)

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: str):
        row = studio.jobs.cancel(job_id)
        try:
            from tmi.tools import browser_agent
            browser_agent.cancel_task(job_id)
        except ImportError:
            pass
        return _clean(studio, row)

    @app.get("/api/jobs/{job_id}/steps")
    def job_steps(job_id: str):
        row = studio.db.get_job(job_id)
        if not row:
            raise HTTPException(404, "Unknown job")
        from tmi.tools import browser_agent
        return {"status": row["status"], "progress_message": _clean(studio, row.get("progress_message") or ""),
                "steps": _clean(studio, browser_agent.task_log(job_id))}

    @app.post("/api/jobs/{job_id}/retry")
    def retry_job(job_id: str):
        return _clean(studio, studio.jobs.retry(job_id))

    # ---- approvals ----------------------------------------------------
    def _approval_view(row: dict) -> dict:
        out = dict(row)
        out["amount_inr"] = round(float(row.get("amount_usd") or 0) * studio.settings.inr_per_usd, 2)
        return out

    @app.get("/api/approvals")
    def approvals(status: str | None = "pending"):
        rows = studio.db.approvals(status=status or None)
        spent = studio.db.spent_usd()
        return {"approvals": [_approval_view(r) for r in rows],
                "budget_usd": studio.settings.budget_usd, "spent_usd": spent,
                "remaining_usd": round(studio.settings.budget_usd - spent, 4)}

    def _decide(approval_id: str, decision: str) -> dict:
        """The one inbox: spend rows grant/deny; mirrored cards run/settle their source's action."""
        from tmi.approval_inbox import inbox_for
        if not studio.db.get_approval(approval_id):
            raise HTTPException(404, "Unknown approval")
        try:
            out = inbox_for(studio).resolve(approval_id, decision)
        except ValueError as exc:
            raise HTTPException(409, _clean(studio, str(exc)))
        view = _approval_view(out["approval"])
        if out.get("result") is not None:
            view["result"] = _clean(studio, json.loads(json.dumps(out["result"], default=str)))
        return view

    @app.post("/api/approvals/{approval_id}/approve")
    def approve(approval_id: str):
        return _decide(approval_id, "approve")

    @app.post("/api/approvals/{approval_id}/deny")
    def deny(approval_id: str):
        return _decide(approval_id, "deny")

    # ---- settings / providers ----------------------------------------
    def env_path() -> Path:
        return studio.settings.env_file or settings_env_path(studio.settings.project_root)

    @app.get("/api/settings")
    def get_settings():
        view = studio.settings.public_view()
        view["keys"] = {name: {"set": studio.settings.key_set(name),
                               "masked": mask(studio.settings.keys.get(name, ""))}
                        for name in KEY_NAMES}
        view.pop("keys_present", None)
        return view

    @app.post("/api/settings/openai-image-models")
    def check_openai_image_models():
        """List image models with a free model-list GET; generation remains untested."""
        from tmi.provider_diagnostics import check_provider

        result = check_provider(studio.settings, studio.transport, "openai")
        models = sorted(m for m in result.get("available_models", []) if m.startswith("gpt-image-2"))
        return {"connected": bool(result.get("connected")), "models": models,
                "selected_model": studio.settings.models["openai_image"],
                "detail": result.get("detail", "Connection check failed."),
                "generation_verified": False}

    @app.post("/api/settings")
    def save_settings(body: dict = Body(...)):
        updates: dict[str, str] = {}
        for name, value in (body.get("keys") or {}).items():
            if name not in KEY_NAMES:
                raise HTTPException(400, f"Unknown key {name}")
            value = str(value or "").strip()
            if value == "" and not body.get("clear_empty"):
                continue
            if value == mask(studio.settings.keys.get(name, "")):
                continue
            updates[name] = value
        for name, value in (body.get("settings") or {}).items():
            if name not in SETTING_FIELDS:
                raise HTTPException(400, f"Unknown setting {name}")
            if name == "TMI_OPENAI_IMAGE_MODEL" and (not str(value).startswith("gpt-image-2") or len(str(value)) > 100):
                raise HTTPException(400, "Choose a supported OpenAI image model from the connection check")
            if name == "TMI_CHAT_PROVIDER" and str(value).strip().lower() not in ("openai", "gemini"):
                raise HTTPException(400, "Chat provider must be openai or gemini")
            if name == "TMI_SUPABASE_MODE" and str(value).strip().lower() not in ("off", "sync", "primary"):
                raise HTTPException(400, "Supabase mode must be off, sync, or primary")
            if name == "TMI_SUPABASE_URL" and value and not str(value).startswith("https://"):
                raise HTTPException(400, "Supabase URL must start with https://")
            if name in ("TMI_OPENAI_MODEL", "TMI_GEMINI_MODEL"):
                from tmi.chat_brain import model_id_ok
                if not model_id_ok(str(value)):
                    raise HTTPException(400, "Model id must be a short name with letters, numbers, dots or dashes")
            updates[name] = str(value).strip()
        path = env_path()
        existing = parse_env_text(path.read_text(encoding="utf-8")) if path.is_file() else {}
        existing.update(updates)
        try:
            save_settings_values(path, existing, studio.settings.vault)  # keys -> vault, rest -> .env
        except (OSError, ValueError) as exc:
            raise HTTPException(400, f"Could not save settings: {type(exc).__name__}")
        studio.settings = load_settings(studio.settings.project_root, env_file=path,
                                        data_path=studio.settings.data_dir)
        studio.gate.settings = studio.settings
        studio.jobs.secrets = studio.settings.secret_values()
        _setup_tool_modules(studio)
        return {"saved": sorted(updates), **get_settings()}

    @app.get("/api/ollama")
    def ollama_info(refresh: bool = False):
        from tmi.providers import ollama_status

        return {**ollama_status(studio.settings, refresh=refresh),
                "fallback_enabled": studio.settings.ollama_fallback}

    @app.get("/api/providers")
    def providers():
        from tmi.integrations import list_integrations

        return {"status": studio.provider_status(),
                "integrations": _clean(studio, list_integrations(studio.settings, studio.db))}

    # ---- projects & media --------------------------------------------
    @app.get("/api/projects")
    def projects():
        root = studio.settings.data_dir / "episodes"
        items = []
        if root.is_dir():
            for d in sorted(root.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
                if d.is_dir():
                    items.append({"id": d.name, "archived": (d / ".archived").exists()})
        agent = studio.active_agent()
        return {"projects": items, "active": studio.db.conversation_project(agent["id"])}

    @app.post("/api/projects/{project_id}/open")
    def open_project(project_id: str):
        agent = studio.active_agent()
        studio.db.set_conversation_project(agent["id"], project_id)
        return {"active": project_id}

    @app.get("/api/media")
    def media(limit: int = 120):
        root = studio.settings.data_dir.resolve()
        found = []
        for path in root.rglob("*"):
            if path.is_file() and _allowed_media(root, path):
                found.append(path)
        found.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        out = []
        for path in found[:max(1, min(limit, 500))]:
            rel = path.resolve().relative_to(root).as_posix()
            kind = (mimetypes.guess_type(path.name)[0] or "").split("/")[0]
            out.append({"path": rel, "name": path.name, "kind": kind,
                        "size": path.stat().st_size, "url": f"/media/{rel}"})
        return {"media": out}

    @app.get("/media/{rel_path:path}")
    def media_file(rel_path: str):
        root = studio.settings.data_dir.resolve()
        target = (root / rel_path).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            raise HTTPException(404, "Not found")
        if not _allowed_media(root, target):
            raise HTTPException(404, "Not found")
        return FileResponse(target)

    # ---- tools --------------------------------------------------------
    # ---------- mode actions (chat chips) ----------
    def _paid_step(provider, operation, estimate, approval_id, note, request_text):
        """Return an approval_required response, or None when approval_id is granted."""
        if studio.settings.provider_mode != "live":
            raise HTTPException(400, "Switch Settings > Provider mode to live (and add API keys) to run paid tools.")
        bound_note = f"{note} {_input_tag(provider, operation, request_text)}"
        if not approval_id:
            row = studio.gate.request_spend(provider=provider, operation=operation, amount_usd=estimate,
                                            note=bound_note)
            return {"status": "approval_required", "approval": _approval_view(row)}
        row = studio.db.get_approval(approval_id)
        if not row or row["status"] != "granted" or row["kind"] != "spend" \
                or row["provider"] != provider or row["operation"] != operation or row["note"] != bound_note \
                or float(row["amount_usd"] or 0) < float(estimate):
            raise HTTPException(400, "Approval does not match this request")
        return None

    def _call(name, body):
        func = TOOL_REGISTRY.get(name)
        if func is None:
            raise HTTPException(404, f"Tool '{name}' is not installed")
        return func(studio, body)

    @app.post("/api/modes/{mode}")
    def run_mode(mode: str, body: dict = Body(default={})):
        text = str(body.get("prompt") or "").strip()
        approval_id = str(body.get("approval_id") or "")
        if not text:
            raise HTTPException(400, "Empty request")
        try:
            if mode in ("image", "video", "research", "code"):
                from tmi.tools import capabilities
                intent = {"code": "code_fix"}.get(mode, mode)
                skip = mode == "code" and text.lower().startswith(("/workspace", "/test"))
                cap = None if skip else capabilities.check(text, None, studio.settings, intents=[intent])
                if cap is not None and not cap["ok"]:
                    return {"ok": False, "text": cap["message"], "missing": cap["missing"]}
            if mode == "terminal":
                shell = "powershell"
                for prefix, sh in (("cmd:", "cmd"), ("bash:", "bash"), ("ps:", "powershell")):
                    if text.lower().startswith(prefix):
                        shell, text = sh, text[len(prefix):].strip()
                        break
                rec = _call("terminal_propose", {"command": text, "shell": shell})
                if not rec.get("ok"):
                    return {"ok": False, "text": "Error: " + str(rec.get("error"))}
                return _clean(studio, {"terminal": rec["command"]})
            if mode == "image":
                image_provider = "openai" if studio.settings.key_set("OPENAI_API_KEY") else "gemini"
                est = _call("image_estimate_cost", {"provider": image_provider, "n": 1})["estimated_usd"]
                gate_resp = _paid_step(image_provider, "image_generate", est, approval_id,
                                       f"Generate 1 image with {image_provider}: {text[:80]}", text)
                if gate_resp:
                    return gate_resp
                result = _call("image_generate", {"prompt": text, "provider": image_provider,
                                                  "approval_id": approval_id})
                root = studio.settings.data_dir.resolve()
                result["urls"] = ["/media/" + p.relative_to(root).as_posix()
                                  for raw in result.get("paths", [])
                                  if (p := Path(raw).resolve()).is_relative_to(root) and _allowed_media(root, p)]
                return _clean(studio, result)
            if mode == "video":
                video_provider = "runway" if studio.settings.key_set("RUNWAY_API_KEY") else "kling"
                est = _call("video_estimate_cost", {"provider": video_provider})["estimated_usd"]
                gate_resp = _paid_step(video_provider, "text_to_video", est, approval_id,
                                       f"Generate 5s video with {video_provider}: {text[:80]}", text)
                if gate_resp:
                    return gate_resp
                return _clean(studio, _call("video_text_to_video", {"prompt": text, "provider": video_provider,
                                                            "approval_id": approval_id}))
            from tmi import providers as prov
            code_provider = "openai" if studio.settings.key_set("OPENAI_API_KEY") else \
                ("gemini" if studio.settings.key_set("GEMINI_API_KEY") else "openai")
            local_llm = prov.use_ollama_directly(studio.settings, code_provider)
            from tmi.tools import web_research
            research_tool = web_research._wr()
            search_provider = research_tool.search_provider
            research_llm = research_tool.llm_provider
            local_research_llm = prov.use_ollama_directly(studio.settings, research_llm)
            if mode == "research" and local_research_llm:
                # Only the search API is paid; the summary uses local Ollama at $0.
                gate_resp = _paid_step(search_provider, "search", 0.02, approval_id,
                                       f"Web search (summary by local Ollama, free): {text[:80]}", text)
                if gate_resp:
                    return gate_resp
                return _clean(studio, _call("web_answer", {"question": text, "search_approval_id": approval_id,
                                                          "llm_approval_id": ""}))
            if mode == "research":
                parent_note = f"Web search + AI summary with sources: {text[:80]}"
                gate_resp = _paid_step("research", "web_answer", 0.05, approval_id,
                                       parent_note, text)
                if gate_resp:
                    return gate_resp
                # Claim the parent once before issuing two provider-specific approvals.
                with composite_approval_lock:
                    parent = studio.db.get_approval(approval_id)
                    expected = f"{parent_note} {_input_tag('research', 'web_answer', text)}"
                    if not parent or parent["status"] != "granted" or parent["note"] != expected:
                        raise HTTPException(400, "Research approval was already used")
                    studio.db.set_approval_status(approval_id, "consumed")
                    s_row = studio.gate.request_spend(provider=search_provider, operation="search", amount_usd=0.02,
                                                      note=f"Part of approval {approval_id}")
                    l_row = studio.gate.request_spend(provider=research_llm, operation="web_answer", amount_usd=0.03,
                                                      note=f"Part of approval {approval_id}")
                    studio.gate.grant(s_row["id"])
                    studio.gate.grant(l_row["id"])
                try:
                    return _clean(studio, _call("web_answer", {"question": text,
                                                              "search_approval_id": s_row["id"],
                                                              "llm_approval_id": l_row["id"]}))
                finally:
                    for child in (s_row, l_row):
                        current = studio.db.get_approval(child["id"])
                        if current and current["status"] == "granted":
                            studio.gate.deny(child["id"])
            if mode == "code":
                if text.lower().startswith("/workspace "):
                    return _call("code_register_workspace", {"root": text[11:].strip().strip('"')})
                if text.lower().startswith("/test"):
                    return _clean(studio, _call("code_run_tests", {"command": text[5:].strip() or "pytest -q"}))
                if local_llm:
                    return _clean(studio, _call("code_propose_fix", {"issue_text": text, "approval_id": ""}))
                gate_resp = _paid_step(code_provider, "code_propose_fix", 0.05, approval_id,
                                       f"Propose a code fix with {code_provider}: {text[:80]}", text)
                if gate_resp:
                    return gate_resp
                return _clean(studio, _call("code_propose_fix", {"issue_text": text, "approval_id": approval_id}))
            if mode == "browser":
                low = text.lower()
                # Fast paths: "login site" / "open site" / a bare URL (one token, no further steps).
                for prefix in ("login ", "log in ", "sign in "):
                    rest = text[len(prefix):].strip()
                    if low.startswith(prefix) and rest and len(rest.split()) == 1:
                        return _clean(studio, _call("browser_login_assist", {"site_url": rest}))
                target = text
                for prefix in ("open ", "go to ", "goto "):
                    if low.startswith(prefix):
                        target = text[len(prefix):].strip()
                        break
                if target and len(target.split()) == 1 and "," not in target and (
                        target != text or "." in target or "://" in target):
                    return _clean(studio, _call("browser_open", {"url": target}))
                # Anything else: a multi-step task run by the LLM browser agent as a background job.
                from tmi.tools import browser_agent
                agent = studio.active_agent()
                max_steps = max(1, min(int(body.get("max_steps") or browser_agent.DEFAULT_MAX_STEPS), 60))
                cap = browser_agent.task_cap_usd(studio, agent, max_steps)
                if prov.use_ollama_directly(studio.settings, agent["provider"]):
                    job_id = browser_agent.enqueue_task(studio, text, "", max_steps=max_steps, agent_id=agent["id"])
                    return {"status": "queued", "job_id": job_id, "kind": "browser_task", "provider": "ollama"}
                if studio.settings.provider_mode == "live" and not approval_id:
                    key = "OPENAI_API_KEY" if agent["provider"] == "openai" else "GEMINI_API_KEY"
                    if not studio.settings.key_set(key):
                        raise HTTPException(400, f"Add {key} in Settings before running browser tasks.")
                    if cap > studio.settings.budget_usd - studio.db.spent_usd():
                        raise HTTPException(400, "This browser task cap exceeds the remaining budget.")
                gate_resp = _paid_step(agent["provider"], "browser_task", cap, approval_id,
                                       f"Browser task (up to {max_steps} AI steps with {agent['name']}): {text[:80]}", text)
                if gate_resp:
                    return gate_resp
                job_id = browser_agent.enqueue_task(studio, text, approval_id, max_steps=max_steps,
                                                    agent_id=agent["id"])
                return {"status": "queued", "job_id": job_id, "kind": "browser_task"}
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(400, redact(str(exc), studio.settings.secret_values()))
        raise HTTPException(404, f"Unknown mode '{mode}'")

    # ---------- browser user-input handoff (passwords / OTP / CAPTCHA) ----------
    @app.get("/api/handoff")
    def handoff_list():
        try:
            from tmi.tools import browser_control
        except Exception:
            return {"requests": []}
        return {"requests": browser_control.get_pending_requests()}

    @app.post("/api/handoff/{request_id}")
    def handoff_submit(request_id: str, body: dict = Body(default={})):
        from tmi.tools import browser_control
        if not browser_control.submit_user_input(request_id, str(body.get("value", ""))):
            raise HTTPException(404, "Request expired or unknown")
        return {"ok": True}

    @app.post("/api/handoff/{request_id}/cancel")
    def handoff_cancel(request_id: str):
        from tmi.tools import browser_control
        return {"ok": browser_control.cancel_user_input(request_id)}

    @app.get("/api/tools")
    def tools():
        return {"tools": sorted(TOOL_REGISTRY), "specs": TOOL_SPECS}

    @app.post("/api/tools/{name}")
    def run_tool(name: str, body: dict = Body(default={})):
        func = TOOL_REGISTRY.get(name)
        if func is None:
            raise HTTPException(404, f"Tool '{name}' is not installed")
        try:
            result = func(studio, body)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(400, _clean(studio, f"{type(exc).__name__}: {exc}"))
        return _clean(studio, result if isinstance(result, dict) else {"result": result})

    # ---- voice (mic + speaker) ----------------------------------------
    app.state.voice_transport = None   # tests inject a fake HTTP transport
    app.state.voice_options = {}       # tests inject local_runner / sapi_runner / sapi_check

    def _voice_upload_dir() -> Path:
        d = studio.settings.data_dir / "media" / "voice" / "uploads"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _media_url_for(path) -> str | None:
        root = studio.settings.data_dir.resolve()
        try:
            p = Path(str(path)).resolve()
            return "/media/" + p.relative_to(root).as_posix() if p.is_relative_to(root) else None
        except (OSError, ValueError):
            return None

    def _voice_paid_provider(kind: str) -> str | None:
        if studio.settings.provider_mode != "live":
            return None
        order = (("openai", "OPENAI_API_KEY"), ("gemini", "GEMINI_API_KEY")) if kind == "stt" else \
            (("elevenlabs", "ELEVENLABS_API_KEY"), ("openai", "OPENAI_API_KEY"))
        return next((p for p, key in order if studio.settings.key_set(key)), None)

    def _voice_opts(names) -> dict:
        return {k: v for k, v in (app.state.voice_options or {}).items() if k in names}

    def _input_tag(*parts: str) -> str:
        digest = hashlib.sha256("\x00".join(parts).encode("utf-8")).hexdigest()
        return f"[input:{digest}]"

    def _require_input_approval(approval_id: str, provider: str, operation: str, tag: str) -> None:
        row = studio.db.get_approval(approval_id) if approval_id else None
        if not row or row["status"] != "granted" or row["kind"] != "spend" or row["provider"] != provider \
                or row["operation"] != operation or not str(row.get("note") or "").endswith(tag):
            raise HTTPException(400, "Approval does not match this request; request a new approval")

    @app.post("/api/voice/transcribe")
    async def voice_transcribe(file: UploadFile | None = File(default=None), upload_id: str = "",
                               approval_id: str = "", language: str = ""):
        from tmi.tools import voice

        if file is not None:
            suffix = Path(file.filename or "speech.webm").suffix.lower()
            if suffix not in voice.AUDIO_MIME:
                raise HTTPException(400, "Unsupported audio type")
            upload_id = secrets.token_hex(8)
            dest = _voice_upload_dir() / f"{upload_id}{suffix}"
            try:
                with dest.open("wb") as handle:
                    copied = 0
                    while chunk := await file.read(1024 * 1024):
                        copied += len(chunk)
                        if copied > voice.MAX_AUDIO_BYTES:
                            raise HTTPException(413, "Audio exceeds the 100 MB limit")
                        handle.write(chunk)
            except Exception:
                dest.unlink(missing_ok=True)
                raise
        if not upload_id.isalnum():
            raise HTTPException(400, "Upload audio first")
        found = [p for p in _voice_upload_dir().glob(f"{upload_id}.*")]
        if not found:
            raise HTTPException(404, "Unknown upload")
        provider = _voice_paid_provider("stt")
        with found[0].open("rb") as handle:
            audio_hash = hashlib.file_digest(handle, "sha256").hexdigest()
        tag = _input_tag("transcribe", provider or "local", audio_hash, language)
        if provider and not approval_id:
            est = voice.estimate_cost(studio.settings, "transcribe", provider)
            row = studio.gate.request_spend(provider=provider, operation="transcribe", amount_usd=est,
                                            note=f"Transcribe a voice message {tag}")
            return {"status": "approval_required", "approval": _approval_view(row), "upload_id": upload_id}
        if approval_id:
            if not provider:
                raise HTTPException(400, "No paid transcription provider is configured")
            _require_input_approval(approval_id, provider, "transcribe", tag)
        try:
            res = voice.transcribe(studio.settings, studio.gate, app.state.voice_transport,
                                   audio_path=str(found[0]), language=language or None,
                                   provider=provider if (provider and approval_id) else "local",
                                   approval_id=approval_id, **_voice_opts({"local_runner"}))
        except Exception as exc:  # noqa: BLE001
            msg = str(exc)
            if "faster-whisper" in msg or "not installed" in msg:
                msg = "No free speech-to-text installed (pip install faster-whisper) and no paid key set."
            raise HTTPException(400, _clean(studio, msg))
        return _clean(studio, {"status": "ok", "text": res.get("text", ""), "language": res.get("language"),
                               "provider": res.get("provider")})

    @app.post("/api/voice/speak")
    def voice_speak(body: dict = Body(...)):
        from tmi.tools import voice

        text = str(body.get("text") or "").strip()[:4000]
        if not text:
            raise HTTPException(400, "Nothing to speak")
        approval_id = str(body.get("approval_id") or "")
        provider = _voice_paid_provider("tts")
        tag = _input_tag("speak", provider or "sapi", text)
        if provider and not approval_id:
            est = voice.estimate_cost(studio.settings, "speak", provider, text)
            row = studio.gate.request_spend(provider=provider, operation="tts", amount_usd=est,
                                            note=f"Read a reply aloud ({len(text)} chars) {tag}")
            return {"status": "approval_required", "approval": _approval_view(row)}
        if approval_id:
            if not provider:
                raise HTTPException(400, "No paid speech provider is configured")
            _require_input_approval(approval_id, provider, "tts", tag)
        try:
            res = voice.speak(studio.settings, studio.gate, app.state.voice_transport, text=text,
                              provider=provider if (provider and approval_id) else "sapi",
                              approval_id=approval_id, **_voice_opts({"sapi_runner", "sapi_check"}))
        except Exception as exc:  # noqa: BLE001
            msg = str(exc)
            if "sapi" in msg.lower():
                msg = ("Free voice (Windows SAPI) reads English only. Add ELEVENLABS_API_KEY or OPENAI_API_KEY "
                       "for Telugu speech.")
            raise HTTPException(400, _clean(studio, msg))
        url = _media_url_for(res["path"])
        if not url:
            raise HTTPException(500, "Audio was saved outside the media folder")
        return {"status": "ok", "url": url, "provider": res.get("provider")}

    # ---- vision (Image mode "describe") --------------------------------
    @app.post("/api/vision")
    def vision_describe(body: dict = Body(...)):
        from tmi.tools import vision
        from tmi.chat_files import list_chat_files

        rel = str(body.get("path") or "")
        question = str(body.get("question") or "Describe this image.").strip()
        conv_id = str(body.get("conversation_id") or "")
        agent = agent_or_active(body.get("agent_id"))
        conversation(agent["id"], conv_id)
        root = studio.settings.data_dir.resolve()
        target = (root / rel).resolve() if not Path(rel).is_absolute() else Path(rel).resolve()
        allowed = {Path(item["path"]).resolve() for item in list_chat_files(studio, agent["id"], conv_id)
                   if item.get("kind") == "image"}
        if target not in allowed:
            raise HTTPException(400, "Pick an image attached to this chat")
        approval_id = str(body.get("approval_id") or "")
        cloud = auto_agent._vision_cloud(studio)
        with target.open("rb") as handle:
            image_hash = hashlib.file_digest(handle, "sha256").hexdigest()
        tag = _input_tag("vision_analyze", cloud or "ollama", image_hash, question)
        if cloud and not approval_id:
            row = studio.gate.request_spend(provider=cloud, operation="vision_analyze",
                                            amount_usd=vision.estimate_cost(studio.settings, cloud, 1),
                                            note=f"Describe an image: {question[:80]} {tag}")
            return {"status": "approval_required", "approval": _approval_view(row)}
        if approval_id:
            if not cloud:
                raise HTTPException(400, "No paid vision provider is configured")
            _require_input_approval(approval_id, cloud, "vision_analyze", tag)
        try:
            res = vision.analyze_image(studio.settings, studio.gate, getattr(studio, "transport", None),
                                       image_paths=[str(target)], question=question,
                                       provider=cloud if (cloud and approval_id) else "ollama",
                                       approval_id=approval_id)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(400, _clean(studio, str(exc)))
        return _clean(studio, {"text": res.get("text", ""), "provider": res.get("provider"),
                               "notice": res.get("fallback_notice", "")})

    # ---- memory ---------------------------------------------------------
    @app.get("/api/memory")
    def memory_list(q: str = ""):
        store = auto_agent.memory_store_for(studio)
        return {"enabled": auto_agent.memory_enabled(studio), "memories": store.list(q.strip() or None)}

    @app.post("/api/memory")
    def memory_add(body: dict = Body(...)):
        from tmi.memory.unified import MemoryRefused as MemError
        try:
            return auto_agent.memory_store_for(studio).add(str(body.get("text") or ""),
                                                           str(body.get("category") or "fact"),
                                                           pinned=bool(body.get("pinned")))
        except MemError as exc:
            raise HTTPException(400, str(exc))

    @app.patch("/api/memory/{memory_id}")
    def memory_update(memory_id: str, body: dict = Body(...)):
        from tmi.memory.unified import MemoryRefused as MemError
        try:
            return auto_agent.memory_store_for(studio).update(
                memory_id, text=body.get("text"), category=body.get("category"),
                pinned=None if body.get("pinned") is None else bool(body["pinned"]))
        except MemError as exc:
            raise HTTPException(400, str(exc))

    @app.delete("/api/memory/{memory_id}")
    def memory_delete(memory_id: str):
        return {"ok": auto_agent.memory_store_for(studio).delete(memory_id)}

    @app.post("/api/memory/settings")
    def memory_settings(body: dict = Body(...)):
        if not isinstance(body.get("enabled"), bool):
            raise HTTPException(400, "enabled must be true or false")
        auto_agent.set_memory_enabled(studio, body["enabled"])
        return {"enabled": auto_agent.memory_enabled(studio)}

    # ---- schedules --------------------------------------------------------
    from tmi import scheduler as sched_mod

    sched = sched_mod.Scheduler(studio.settings.data_dir, lambda s: auto_agent.run_scheduled(studio, s))
    app.state.scheduler = sched
    sched_mod.set_default(sched)
    app.router.on_startup.append(sched.start)
    app.router.on_shutdown.append(sched.stop)

    @app.get("/api/schedules")
    def schedules_list():
        return {"schedules": _clean(studio, sched.store.list())}

    @app.post("/api/schedules")
    def schedules_create(body: dict = Body(...)):
        try:
            if "enabled" in body and not isinstance(body["enabled"], bool):
                raise HTTPException(400, "enabled must be true or false")
            return sched.store.create(str(body.get("name") or ""), str(body.get("prompt") or ""),
                                      str(body.get("schedule") or ""), float(body.get("max_cost_usd") or 0),
                                      bool(body.get("enabled", True)))
        except (TypeError, ValueError) as exc:
            raise HTTPException(400, str(exc))

    @app.patch("/api/schedules/{sid}")
    def schedules_update(sid: str, body: dict = Body(...)):
        try:
            return sched.store.update(sid, **{k: body[k] for k in sched_mod.ScheduleStore.EDITABLE if k in body})
        except KeyError:
            raise HTTPException(404, "Unknown schedule")
        except (TypeError, ValueError) as exc:
            raise HTTPException(400, str(exc))

    @app.delete("/api/schedules/{sid}")
    def schedules_delete(sid: str):
        if not sched.store.delete(sid):
            raise HTTPException(404, "Unknown schedule")
        return {"ok": True}

    @app.post("/api/schedules/{sid}/run")
    def schedules_run(sid: str):
        try:
            return {"ok": sched.run_now(sid)}
        except KeyError:
            raise HTTPException(404, "Unknown schedule")

    # ---- desktop control (owner-only switch; never an agent tool) -------
    @app.get("/api/desktop/session")
    def desktop_session():
        from tmi.tools import desktop_control
        return {"allow": desktop_control.get_controller().allow_session,
                "available": auto_agent.desktop_available()}

    @app.post("/api/desktop/session")
    def desktop_session_set(body: dict = Body(...)):
        from tmi.tools import desktop_control
        if not isinstance(body.get("allow"), bool):
            raise HTTPException(400, "allow must be true or false")
        desktop_control.get_controller().set_allow_session(body["allow"])
        return desktop_session()

    # ---- static UI ----------------------------------------------------
    @app.get("/")
    def index():
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        return FileResponse(STATIC_DIR / "brand" / "favicon.ico", media_type="image/x-icon")

    app.include_router(__import__("tmi.web.routes_diagnostics", fromlist=["router"]).router)
    app.include_router(importlib.import_module("tmi.observability.health_api").create_router(app))
    app.include_router(__import__("tmi.web.routes_update", fromlist=["router"]).router)
    # React UI (built from frontend/ into tmi/web/dist). The legacy UI stays at "/" (and "/?legacy=1").
    if DIST_DIR.is_dir():
        app.mount("/app", StaticFiles(directory=DIST_DIR, html=True), name="app")
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app
