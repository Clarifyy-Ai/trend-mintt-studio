"""MCP (Model Context Protocol) connectors: client + registry.

Minimal, dependency-free client (JSON-RPC 2.0):
- stdio: spawn `command args...`, newline-delimited JSON over stdin/stdout, stderr -> redacted log.
- http (Streamable HTTP): POST JSON to the URL, reply is JSON or an SSE stream; Mcp-Session-Id kept.

Registry: <data_dir>/connectors.json holds names, commands/URLs, enabled flag, per-tool policy
("ask" default | "auto" | "off") and a cache of advertised tools. Secrets never go there: connectors
reference .env entries named MCP_* (env var -> .env key; bearer token -> .env key).
"""

from __future__ import annotations

import atexit
import json
import os
import queue
import re
import shutil
import subprocess
import threading
import urllib.error
import urllib.request
from pathlib import Path

from tmi.redact import redact

PROTOCOL_VERSION = "2025-06-18"
CALL_TIMEOUT = 60.0
INIT_TIMEOUT = 20.0
POLICIES = ("ask", "auto", "off")
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,23}$")
SECRET_RE = re.compile(r"^MCP_[A-Z0-9_]{1,60}$")
ENV_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,80}$")
MAX_TOOLS = 40
DESC_LIMIT = 200

# Well-known servers suggested in the UI and by capability checks.
SUGGESTIONS = {
    "github": ("GitHub", "GitHub's official MCP server (http: https://api.githubcopilot.com/mcp/ with a GitHub token, "
                         "or stdio: docker run -i --rm -e GITHUB_PERSONAL_ACCESS_TOKEN ghcr.io/github/github-mcp-server)"),
    "email": ("Gmail", "a Gmail MCP server (stdio: npx -y @gongrzhe/server-gmail-autoauth-mcp)"),
    "drive": ("Google Drive", "the Google Drive MCP server (stdio: npx -y @modelcontextprotocol/server-gdrive)"),
    "calendar": ("Google Calendar", "a Google Calendar MCP server (stdio: npx -y @cocal/google-calendar-mcp)"),
    "whatsapp": ("WhatsApp", "a WhatsApp MCP server (e.g. the community whatsapp-mcp server, stdio)"),
    "filesystem": ("Filesystem", "the filesystem MCP server (stdio: npx -y @modelcontextprotocol/server-filesystem <folder>)"),
}


class MCPError(RuntimeError):
    pass


# ---------------------------------------------------------------- transports
class StdioSession:
    def __init__(self, command: str, args: list[str], env: dict[str, str], log_path: Path | None,
                 secrets: list[str], cwd: str | None = None):
        exe = shutil.which(command) or command
        # A connector receives only runtime variables plus the secrets the owner
        # explicitly mapped to it. Provider keys from the parent process are
        # never inherited implicitly by an arbitrary MCP subprocess.
        runtime_keys = ("PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "TEMP", "TMP",
                        "USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA", "LANG", "LC_ALL")
        full_env = {key: value for key in runtime_keys if (value := os.environ.get(key)) is not None}
        full_env.update(env)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            self.proc = subprocess.Popen([exe, *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, env=full_env, cwd=cwd, creationflags=flags)
        except OSError as exc:
            raise MCPError(f"Could not start '{command}': {exc.strerror or exc}") from None
        self.secrets, self.log_path = secrets, log_path
        self._q: queue.Queue = queue.Queue()
        self._id = 0
        self._lock = threading.Lock()
        threading.Thread(target=self._read_out, daemon=True).start()
        threading.Thread(target=self._read_err, daemon=True).start()

    def _read_out(self):
        for raw in iter(self.proc.stdout.readline, b""):
            line = raw.decode("utf-8", "replace").strip()
            if not line:
                continue
            try:
                self._q.put(json.loads(line))
            except ValueError:
                self._log("[stdout] " + line)
        self._q.put(None)

    def _read_err(self):
        for raw in iter(self.proc.stderr.readline, b""):
            self._log(raw.decode("utf-8", "replace").rstrip())

    def _log(self, text: str):
        if not self.log_path or not text:
            return
        try:
            with open(self.log_path, "a", encoding="utf-8") as fh:
                fh.write(redact(text, self.secrets)[:2000] + "\n")
        except OSError:
            pass

    def _send(self, msg: dict):
        try:
            self.proc.stdin.write((json.dumps(msg) + "\n").encode("utf-8"))
            self.proc.stdin.flush()
        except (OSError, ValueError):
            raise MCPError("The MCP server process has exited") from None

    def notify(self, method: str, params: dict | None = None):
        self._send({"jsonrpc": "2.0", "method": method, **({"params": params} if params else {})})

    def request(self, method: str, params: dict | None, timeout: float) -> dict:
        with self._lock:
            self._id += 1
            rid = self._id
            self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})
            while True:
                try:
                    msg = self._q.get(timeout=timeout)
                except queue.Empty:
                    raise MCPError(f"MCP server timed out on {method}") from None
                if msg is None:
                    self._q.put(None)
                    raise MCPError("The MCP server process exited (see connector log)")
                if "method" in msg and "id" in msg:  # server->client request (ping etc.)
                    self._send({"jsonrpc": "2.0", "id": msg["id"], "result": {}})
                    continue
                if msg.get("id") != rid:
                    continue
                if "error" in msg:
                    raise MCPError(str((msg["error"] or {}).get("message") or msg["error"]))
                return msg.get("result") or {}

    def close(self):
        proc = self.proc
        try:
            proc.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)

    @property
    def alive(self) -> bool:
        return self.proc.poll() is None


def urllib_transport(url: str, headers: dict, body: bytes, timeout: float) -> tuple[int, dict, str]:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - owner-configured URL
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in (exc.headers or {}).items()}, exc.read().decode("utf-8", "replace")
    except (urllib.error.URLError, OSError) as exc:
        raise MCPError(f"Could not reach MCP server: {getattr(exc, 'reason', exc)}") from None


class HttpSession:
    def __init__(self, url: str, token: str = "", transport=None):
        if not re.match(r"^https?://", url or ""):
            raise MCPError("HTTP connectors need an http(s):// URL")
        self.url, self.token, self.transport = url, token, transport or urllib_transport
        self.session_id = ""
        self._id = 0
        self._lock = threading.Lock()
        self.alive = True

    def _post(self, msg: dict, timeout: float) -> tuple[int, dict, str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                   "MCP-Protocol-Version": PROTOCOL_VERSION}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        status, rh, text = self.transport(self.url, headers, json.dumps(msg).encode("utf-8"), timeout)
        if rh.get("mcp-session-id"):
            self.session_id = rh["mcp-session-id"]
        if status in (401, 403):
            raise MCPError(f"MCP server refused the token (HTTP {status})")
        if status >= 400:
            raise MCPError(f"MCP server error HTTP {status}")
        return status, rh, text

    def notify(self, method: str, params: dict | None = None):
        self._post({"jsonrpc": "2.0", "method": method, **({"params": params} if params else {})}, 10)

    def request(self, method: str, params: dict | None, timeout: float) -> dict:
        with self._lock:
            self._id += 1
            rid = self._id
            _, rh, text = self._post({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}, timeout)
        messages = []
        if "text/event-stream" in rh.get("content-type", ""):
            for block in text.replace("\r\n", "\n").split("\n\n"):
                data = "\n".join(l[5:].lstrip() for l in block.split("\n") if l.startswith("data:"))
                if data:
                    try:
                        messages.append(json.loads(data))
                    except ValueError:
                        pass
        else:
            try:
                parsed = json.loads(text) if text.strip() else []
            except ValueError:
                raise MCPError("MCP server sent an invalid reply") from None
            messages = parsed if isinstance(parsed, list) else [parsed]
        for msg in messages:
            if isinstance(msg, dict) and msg.get("id") == rid:
                if "error" in msg:
                    raise MCPError(str((msg["error"] or {}).get("message") or msg["error"]))
                return msg.get("result") or {}
        raise MCPError(f"No reply to {method} from MCP server")

    def close(self):
        self.alive = False


class Client:
    """One initialized MCP session (stdio or http)."""

    def __init__(self, session):
        self.session = session
        result = session.request("initialize", {
            "protocolVersion": PROTOCOL_VERSION, "capabilities": {},
            "clientInfo": {"name": "tmi-studio", "version": "1.0"}}, INIT_TIMEOUT)
        self.server_info = result.get("serverInfo") or {}
        session.notify("notifications/initialized")

    def list_tools(self) -> list[dict]:
        tools, cursor = [], None
        for _ in range(10):
            result = self.session.request("tools/list", {"cursor": cursor} if cursor else {}, INIT_TIMEOUT)
            tools += [t for t in result.get("tools") or [] if isinstance(t, dict) and t.get("name")]
            cursor = result.get("nextCursor")
            if not cursor:
                break
        return tools

    def call_tool(self, name: str, arguments: dict, timeout: float = CALL_TIMEOUT) -> dict:
        return self.session.request("tools/call", {"name": name, "arguments": arguments or {}}, timeout)

    def close(self):
        self.session.close()


# ---------------------------------------------------------------- registry
def _path(settings) -> Path:
    return Path(settings.data_dir) / "connectors.json"


def load(settings) -> list[dict]:
    try:
        data = json.loads(_path(settings).read_text(encoding="utf-8"))
        return [c for c in data.get("connectors", []) if isinstance(c, dict) and c.get("name")]
    except (OSError, ValueError):
        return []


def save(settings, connectors: list[dict]) -> None:
    path = _path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"connectors": connectors}, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def get(settings, name: str) -> dict | None:
    return next((c for c in load(settings) if c["name"] == name), None)


def secret_key_for(name: str, var: str) -> str:
    return "MCP_" + re.sub(r"[^A-Z0-9]", "_", f"{name}_{var}".upper())[:60]


def normalize(body: dict) -> dict:
    """Validate an add/update body into a connector record (no secret values)."""
    name = str(body.get("name") or "").strip().lower()
    if not NAME_RE.match(name):
        raise ValueError("Name: 1-24 chars, lowercase letters, digits, - or _")
    kind = body.get("type")
    if kind not in ("stdio", "http"):
        raise ValueError("type must be stdio or http")
    rec = {"name": name, "type": kind, "enabled": bool(body.get("enabled", True)),
           "policies": {}, "tools": [], "default_policy": "ask"}
    if kind == "stdio":
        command = str(body.get("command") or "").strip()
        if not command:
            raise ValueError("command is required for stdio connectors")
        args = body.get("args") or []
        if isinstance(args, str):
            args = [a for a in args.split("\n") if a.strip()] if "\n" in args else args.split()
        env = body.get("env") or {}
        for var, ref in env.items():
            if not ENV_RE.match(str(var)) or not SECRET_RE.match(str(ref)):
                raise ValueError("env maps VARIABLE -> MCP_* key name in .env")
        rec.update(command=command, args=[str(a) for a in args][:40], env={str(k): str(v) for k, v in env.items()})
    else:
        url = str(body.get("url") or "").strip()
        if not re.match(r"^https?://", url):
            raise ValueError("url must start with http:// or https://")
        token_key = str(body.get("token_key") or "").strip()
        if token_key and not SECRET_RE.match(token_key):
            raise ValueError("token_key must be an MCP_* key name in .env")
        rec.update(url=url, token_key=token_key)
    return rec


def command_line(rec: dict) -> str:
    """The exact command line a stdio connector would spawn (shown to the owner for approval)."""
    if rec.get("type") != "stdio":
        return ""
    return subprocess.list2cmdline([str(rec.get("command") or ""), *[str(a) for a in rec.get("args") or []]])


def command_fingerprint(rec: dict) -> str:
    import hashlib
    raw = json.dumps([str(rec.get("command") or ""), [str(a) for a in rec.get("args") or []]])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def command_approved(rec: dict) -> bool:
    """SECURITY_AUDIT S4: a stdio connector only spawns after the owner approved this exact command line."""
    return rec.get("type") != "stdio" or rec.get("approved_command") == command_fingerprint(rec)


def approve_command(rec: dict, shown: str | None = None) -> dict:
    """Record owner approval. ``shown`` (when given) must equal :func:`command_line` exactly."""
    if rec.get("type") != "stdio":
        return rec
    if shown is not None and shown != command_line(rec):
        raise ValueError("The approved command line does not match this connector's command")
    import time as _time
    rec["approved_command"] = command_fingerprint(rec)
    rec["approved_at"] = _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime())
    return rec


def public(rec: dict, settings) -> dict:
    """Safe view for the UI: references and whether each secret is set, never values."""
    secrets = getattr(settings, "connector_secrets", {}) or {}
    out = {k: v for k, v in rec.items() if k not in ("env", "token_key", "approved_command")}
    if rec["type"] == "stdio":
        out["command_line"] = command_line(rec)
        out["command_approved"] = command_approved(rec)
        out["env"] = [{"var": var, "key": key, "set": bool(secrets.get(key))} for var, key in (rec.get("env") or {}).items()]
    else:
        key = rec.get("token_key") or ""
        out["token"] = {"key": key, "set": bool(secrets.get(key))} if key else None
    return out


def auto_allowed(rec: dict, tool: str) -> bool:
    """'auto' runs without a card only when set explicitly for this tool, or via the connector default for a
    tool the server annotates read-only (SECURITY_AUDIT S4/S9). The policy engine still runs first."""
    if policy(rec, tool) != "auto":
        return False
    if (rec.get("policies") or {}).get(tool) == "auto":
        return True
    info = next((t for t in rec.get("tools") or [] if t.get("name") == tool), {})
    return bool(info.get("read_only"))


def policy(rec: dict, tool: str) -> str:
    p = (rec.get("policies") or {}).get(tool) or rec.get("default_policy") or "ask"
    return p if p in POLICIES else "ask"


# ---------------------------------------------------------------- manager
class Manager:
    def __init__(self):
        self.clients: dict[tuple, Client] = {}
        self.lock = threading.Lock()
        self.http_transport = None  # tests inject a fake

    def _open(self, settings, rec: dict) -> Client:
        secrets = getattr(settings, "connector_secrets", {}) or {}
        all_secrets = list(settings.secret_values()) if hasattr(settings, "secret_values") else []
        if rec["type"] == "stdio":
            if not command_approved(rec):
                raise MCPError(f"Connector {rec['name']}: approve its exact command line in Settings > Connectors "
                               "before it can run")
            env = {var: secrets.get(key, "") for var, key in (rec.get("env") or {}).items()}
            log = Path(settings.data_dir) / "logs"
            log.mkdir(parents=True, exist_ok=True)
            session = StdioSession(rec["command"], rec.get("args") or [], env, log / f"mcp-{rec['name']}.log",
                                   all_secrets)
        else:
            session = HttpSession(rec["url"], secrets.get(rec.get("token_key") or "", ""), self.http_transport)
        try:
            return Client(session)
        except Exception:
            session.close()
            raise

    def client(self, settings, rec: dict) -> Client:
        key = (str(settings.data_dir), rec["name"], json.dumps({k: rec.get(k) for k in ("type", "command", "args", "env", "url", "token_key")}, sort_keys=True))
        with self.lock:
            c = self.clients.get(key)
            if c and c.session.alive:
                return c
            for k in [k for k in self.clients if k[:2] == key[:2]]:
                self.clients.pop(k).close()
            c = self._open(settings, rec)
            self.clients[key] = c
            return c

    def drop(self, data_dir, name: str | None = None):
        with self.lock:
            for k in [k for k in self.clients if k[0] == str(data_dir) and (name is None or k[1] == name)]:
                try:
                    self.clients.pop(k).close()
                except Exception:  # noqa: BLE001
                    pass

    def shutdown(self):
        with self.lock:
            for c in self.clients.values():
                try:
                    c.close()
                except Exception:  # noqa: BLE001
                    pass
            self.clients.clear()


MANAGER = Manager()
atexit.register(MANAGER.shutdown)


def refresh_tools(settings, name: str) -> list[dict]:
    """Connect, list tools, cache names/descriptions/schemas in connectors.json."""
    connectors = load(settings)
    rec = next((c for c in connectors if c["name"] == name), None)
    if rec is None:
        raise ValueError("Unknown connector")
    try:
        tools = MANAGER.client(settings, rec).list_tools()
    except MCPError:
        MANAGER.drop(settings.data_dir, name)
        raise
    rec["tools"] = [{"name": str(t["name"])[:64], "description": str(t.get("description") or "")[:DESC_LIMIT * 2],
                     "inputSchema": t.get("inputSchema") or {"type": "object", "properties": {}},
                     "read_only": bool((t.get("annotations") or {}).get("readOnlyHint"))}
                    for t in tools[:200]]
    save(settings, connectors)
    return rec["tools"]


def call(settings, name: str, tool: str, arguments: dict) -> dict:
    """Run a tool and flatten the MCP result into {result} or {error}."""
    rec = get(settings, name)
    if rec is None or not rec.get("enabled"):
        return {"error": f"Connector {name} is not enabled"}
    if policy(rec, tool) == "off":
        return {"error": f"Tool {tool} is turned off for {name}"}
    try:
        res = MANAGER.client(settings, rec).call_tool(tool, arguments)
    except MCPError as exc:
        MANAGER.drop(settings.data_dir, name)
        return {"error": str(exc)}
    parts = []
    for item in res.get("content") or []:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "text":
            parts.append(str(item.get("text") or ""))
        elif item.get("type") == "resource":
            r = item.get("resource") or {}
            parts.append(str(r.get("text") or r.get("uri") or "[resource]"))
        else:
            parts.append(f"[{item.get('type')} content omitted]")
    if not parts and res.get("structuredContent") is not None:
        parts.append(json.dumps(res["structuredContent"], ensure_ascii=False, default=str))
    text = "\n".join(parts) or "(no content)"
    return {"error": text} if res.get("isError") else {"result": text}


def tool_name(connector: str, tool: str) -> str:
    return ("mcp__" + connector + "__" + re.sub(r"[^A-Za-z0-9_-]", "_", tool))[:64]


def exposed_tools(settings) -> list[tuple[dict, dict]]:
    """(connector, tool) pairs the model may see: enabled connectors, policy != off, capped."""
    out = []
    for rec in load(settings):
        if not rec.get("enabled"):
            continue
        for t in rec.get("tools") or []:
            if policy(rec, t["name"]) != "off":
                out.append((rec, t))
    return out[:MAX_TOOLS]


def compact_schema(schema: dict) -> tuple[dict, list]:
    props = {}
    for key, val in list(((schema or {}).get("properties") or {}).items())[:30]:
        val = dict(val) if isinstance(val, dict) else {"type": "string"}
        if isinstance(val.get("description"), str) and len(val["description"]) > 120:
            val["description"] = val["description"][:117] + "..."
        props[key] = val
    required = [r for r in (schema or {}).get("required") or [] if r in props]
    return props, required


MATCH = {
    "email": ("gmail", "mail", "email"),
    "whatsapp": ("whatsapp",),
    "calendar": ("calendar",),
    "drive": ("drive", "gdrive"),
    "github": ("github", "pull_request", "issue"),
}


def has_capability(settings, intent: str) -> bool:
    words = MATCH.get(intent)
    if not words or settings is None or not hasattr(settings, "data_dir"):
        return False
    for rec, t in exposed_tools(settings):
        hay = (rec["name"] + " " + t["name"]).lower()
        if any(w in hay for w in words):
            return True
    return False
