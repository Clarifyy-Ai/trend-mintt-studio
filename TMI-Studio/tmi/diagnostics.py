"""Connection diagnostics: runtimes, ports, provider/connector status. Never returns secret values."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

RUN_TIMEOUT = 8

# name -> fixed argv (argv[0] resolved via shutil.which)
RUNTIME_COMMANDS = {
    "node": ["node", "--version"],
    "npm": ["npm", "--version"],
    "docker": ["docker", "--version"],
    "python": ["python", "--version"],
    "ffmpeg": ["ffmpeg", "-version"],
    "ffprobe": ["ffprobe", "-version"],
    "git": ["git", "--version"],
}
ISCC_PATHS = [r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe", r"C:\Program Files\Inno Setup 6\ISCC.exe"]
IMPORT_RUNTIMES = {"pywinauto": "pywinauto", "faster-whisper": "faster_whisper"}

PROVIDERS = [
    # id, name, key env names, runtime, one-line fix
    ("openai", "OpenAI", ["OPENAI_API_KEY"], None, "Add OPENAI_API_KEY in Settings > API keys."),
    ("gemini", "Gemini", ["GEMINI_API_KEY"], None, "Add GEMINI_API_KEY in Settings > API keys."),
    ("ollama", "Ollama", [], "ollama", "Install Ollama, run `ollama serve`, then `ollama pull` your model."),
    ("tavily", "Tavily", ["TAVILY_API_KEY"], None, "Add TAVILY_API_KEY in Settings > API keys."),
    ("serper", "Serper", ["SERPER_API_KEY"], None, "Add SERPER_API_KEY in Settings > API keys."),
    ("elevenlabs", "ElevenLabs", ["ELEVENLABS_API_KEY"], None, "Add ELEVENLABS_API_KEY in Settings > API keys."),
    ("runway", "Runway", ["RUNWAY_API_KEY"], None, "Add RUNWAY_API_KEY in Settings > API keys."),
    ("kling", "Kling", ["KLING_API_KEY", "KLING_ACCESS_KEY", "KLING_SECRET_KEY"], None,
     "Add KLING_ACCESS_KEY + KLING_SECRET_KEY (or KLING_API_KEY) in Settings."),
    ("youtube", "YouTube", ["YOUTUBE_CLIENT_SECRETS", "YOUTUBE_API_KEY"], None,
     "Add YouTube OAuth client secrets / API key in Settings."),
]
READONLY_CHECKS = {"openai", "gemini", "elevenlabs"}  # free model-list GETs in provider_diagnostics


def _first_line(text: str) -> str:
    text = (text or "").strip()
    return text.splitlines()[0][:120] if text else ""


def run_version(argv: list[str], runner=subprocess.run, which=shutil.which) -> dict:
    exe = which(argv[0])
    if not exe:
        return {"available": False, "version": "", "detail": "not found on PATH"}
    kwargs = {"capture_output": True, "text": True, "timeout": RUN_TIMEOUT}
    if getattr(subprocess, "CREATE_NO_WINDOW", 0):
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    try:
        r = runner([exe, *argv[1:]], **kwargs)
    except subprocess.TimeoutExpired:
        return {"available": False, "version": "", "detail": "timed out"}
    except OSError as e:
        return {"available": False, "version": "", "detail": type(e).__name__}
    ok = r.returncode == 0
    return {"available": ok, "version": _first_line(r.stdout or r.stderr) if ok else "",
            "detail": "" if ok else f"exit code {r.returncode}"}


def _playwright_chromium() -> dict:
    base = os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or str(Path(os.environ.get("LOCALAPPDATA", "")) / "ms-playwright")
    try:
        found = any(p.name.startswith("chromium") for p in Path(base).iterdir())
    except OSError:
        found = False
    if found:
        detail = ""
    elif getattr(sys, "frozen", False):
        detail = "Chromium downloads on first browser use"
    else:
        detail = "run: playwright install chromium"
    return {"available": found, "version": "", "detail": detail}


def detect_runtimes(runner=subprocess.run, which=shutil.which, find_spec=importlib.util.find_spec) -> dict:
    out = {name: run_version(argv, runner, which) for name, argv in RUNTIME_COMMANDS.items()}
    if not out["python"]["available"]:
        out["python"] = {"available": True, "version": f"Python {sys.version.split()[0]} (app)", "detail": ""}
    out["playwright-chromium"] = _playwright_chromium()
    iscc = which("ISCC") or next((p for p in ISCC_PATHS if os.path.exists(p)), None)
    out["inno-setup"] = {"available": bool(iscc), "version": "", "detail": "" if iscc else "Inno Setup 6 not found"}
    for label, mod in IMPORT_RUNTIMES.items():
        try:
            ok = find_spec(mod) is not None
        except (ImportError, ValueError):
            ok = False
        out[label] = {"available": ok, "version": "", "detail": "" if ok else f"pip install {label}"}
    return out


def port_in_use(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((host, port)) == 0


def check_ports(app_port: int | None, probe=port_in_use) -> list[dict]:
    rows = []
    if app_port:
        rows.append({"port": app_port, "service": "TMI Studio (this app)", "in_use": probe(app_port),
                     "note": "Expected in use by this app."})
    used = probe(11434)
    rows.append({"port": 11434, "service": "Ollama", "in_use": used,
                 "note": "Something is listening (Ollama expected)." if used else "Nothing listening; run `ollama serve`."})
    return rows


# ------------------------------------------------------------ status store
def _store_path(settings) -> Path:
    return Path(settings.data_dir) / "diagnostics_status.json"


def load_status(settings) -> dict:
    try:
        return json.loads(_store_path(settings).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def record(settings, key: str, ok: bool, detail: str = "") -> None:
    data = load_status(settings)
    ent = data.setdefault(key, {})
    if ok:
        ent["last_ok"] = time.time()
    else:
        ent["last_error"] = str(detail)[:200]
        ent["last_error_at"] = time.time()
    try:
        p = _store_path(settings)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data), encoding="utf-8")
    except OSError:
        pass


def _scrub(settings, text: str) -> str:
    text = str(text or "")
    try:
        for v in settings.secret_values():
            if v and len(v) >= 4:
                text = text.replace(v, "***")
    except Exception:  # noqa: BLE001
        pass
    return text[:200]


# ------------------------------------------------------------ providers
def _key_set(settings, name: str) -> bool:
    try:
        return bool(settings.key(name))
    except Exception:  # noqa: BLE001
        return False


def provider_rows(settings, ollama_up: bool | None = None) -> list[dict]:
    status = load_status(settings)
    rows = []
    for pid, name, keys, runtime, fix in PROVIDERS:
        keys_state = {k: _key_set(settings, k) for k in keys}
        auth = "not_required" if not keys else ("set" if any(keys_state.values()) else "missing")
        st = status.get(f"provider:{pid}", {})
        runtime_ok = None if runtime is None else ollama_up
        stale_err = st.get("last_error") and not st.get("last_ok", 0) > st.get("last_error_at", 0)
        rows.append({
            "id": pid, "kind": "provider", "name": name,
            "enabled": auth != "missing" and runtime_ok is not False,
            "runtime": runtime or "none (cloud API)", "runtime_available": runtime_ok,
            "auth": auth, "keys": keys_state,
            "last_ok": st.get("last_ok"), "last_error": st.get("last_error"),
            "fix": fix if (auth == "missing" or runtime_ok is False or stale_err) else "",
        })
    return rows


def ollama_tags(settings, transport=None) -> tuple[bool, str]:
    url = (getattr(settings, "ollama_url", "") or "http://127.0.0.1:11434").rstrip("/") + "/api/tags"
    try:
        if transport is not None:
            status = getattr(transport("GET", url, {}, None, 5), "status", 0)
        else:
            import urllib.request
            with urllib.request.urlopen(url, timeout=5) as resp:  # noqa: S310 - configured local URL
                status = resp.status
        return status == 200, "Ollama responded." if status == 200 else f"HTTP {status}"
    except Exception as e:  # noqa: BLE001
        return False, f"Ollama not reachable ({type(e).__name__})"


def test_provider(settings, pid: str, transport=None, http_check=None) -> dict:
    spec = next((p for p in PROVIDERS if p[0] == pid), None)
    if spec is None:
        raise ValueError("Unknown provider")
    _, _name, keys, _runtime, fix = spec
    if pid == "ollama":
        ok, detail = ollama_tags(settings, transport)
    elif not any(_key_set(settings, k) for k in keys):
        ok, detail = False, "API key not set."
    elif pid in READONLY_CHECKS and transport is not None:
        from tmi import provider_diagnostics
        res = (http_check or provider_diagnostics.check_provider)(settings, transport, pid)
        ok, detail = bool(res.get("connected")), str(res.get("detail") or "")
    else:
        ok, detail = True, "Key present (no free online check available)."
    detail = _scrub(settings, detail)
    record(settings, f"provider:{pid}", ok, detail)
    return {"id": pid, "ok": ok, "detail": detail, "fix": "" if ok else fix}


# ------------------------------------------------------------ MCP
def _connector_runtime(rec: dict) -> str:
    if rec.get("type") == "http":
        return "http"
    cmd = Path(str(rec.get("command") or "")).name.lower()
    for ext in (".exe", ".cmd", ".bat"):
        cmd = cmd.removesuffix(ext)
    return cmd or "?"


def connector_rows(settings, runtimes: dict, which=shutil.which) -> list[dict]:
    from tmi import mcp_client
    status = load_status(settings)
    rows = []
    for rec in mcp_client.load(settings):
        pub = mcp_client.public(rec, settings)
        rt = _connector_runtime(rec)
        node_like = rt in ("npx", "npm", "node")
        if rt == "http":
            rt_ok = True
        elif node_like:
            rt_ok = bool(runtimes.get("node", {}).get("available")) or bool(which(rec.get("command") or ""))
        elif rt == "docker":
            rt_ok = bool(runtimes.get("docker", {}).get("available"))
        else:
            rt_ok = bool(which(rec.get("command") or ""))
        secrets = pub.get("env") or ([pub["token"]] if pub.get("token") else [])
        auth = "not_required" if not secrets else ("set" if all(s["set"] for s in secrets) else "missing")
        st = status.get(f"mcp:{rec['name']}", {})
        fix = ""
        if not rt_ok:
            fix = "Install Node.js LTS from nodejs.org." if node_like else f"Install {rt} or fix the command path."
        elif auth == "missing":
            fix = "Set the missing MCP_* keys in Settings > Connectors."
        elif st.get("last_error") and not st.get("last_ok", 0) > st.get("last_error_at", 0):
            fix = f"Check logs/mcp-{rec['name']}.log, then Test again."
        rows.append({"id": rec["name"], "kind": "mcp", "name": rec["name"], "enabled": bool(rec.get("enabled", True)),
                     "runtime": rt, "runtime_available": rt_ok, "auth": auth,
                     "keys": {s["key"]: s["set"] for s in secrets},
                     "tools": len(rec.get("tools") or []),
                     "last_ok": st.get("last_ok"), "last_error": st.get("last_error"), "fix": fix})
    return rows


def test_connector(settings, name: str, client_factory=None) -> dict:
    from tmi import mcp_client
    rec = mcp_client.get(settings, name)
    if rec is None:
        raise ValueError("Unknown connector")
    try:
        client = (client_factory or mcp_client.MANAGER.client)(settings, rec)
        tools = client.list_tools()
        ok, detail = True, f"{len(tools)} tools listed."
    except Exception as e:  # noqa: BLE001
        try:
            mcp_client.MANAGER.drop(settings.data_dir, name)
        except Exception:  # noqa: BLE001
            pass
        ok, detail = False, _scrub(settings, f"{type(e).__name__}: {e}")
    record(settings, f"mcp:{name}", ok, detail)
    return {"id": name, "ok": ok, "detail": detail,
            "fix": "" if ok else f"Check command/URL, runtime and keys; see logs/mcp-{name}.log."}


def report(settings, app_port: int | None = None, runtimes: dict | None = None, probe=port_in_use) -> dict:
    runtimes = runtimes if runtimes is not None else detect_runtimes()
    ports = check_ports(app_port, probe)
    ollama_up = next((p["in_use"] for p in ports if p["port"] == 11434), None)
    return {"runtimes": runtimes, "ports": ports,
            "providers": provider_rows(settings, ollama_up),
            "connectors": connector_rows(settings, runtimes)}
