"""Health dashboard data: one cheap, read-only, free check per component.

Components: providers, ollama, mcp, browser, desktop, scheduler (routines worker + legacy
schedules), queue, voice, storage (disk free + SQLite quick_check), database
(schema versions, integrity, backup age), errors (recent structured-log
errors). Every probe runs with a timeout and can never raise into the caller. The whole result is
sanitized before it leaves: values under secret-looking keys are withheld and every string is
scrubbed of known secret values, so no API key or token can appear in the response.
"""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Callable

from tmi.redact import redact

from .logging import known_secrets, recent_errors, scrub

Probe = Callable[[], dict]
STATUSES = ("ok", "degraded", "down", "unknown", "disabled")
PROBE_TIMEOUT = 4.0
CRITICAL = {"storage", "scheduler"}
_SECRET_KEY = re.compile(r"(secret|password|passwd|token|api[_-]?key|credential|private[_-]?key|authorization|cookie)",
                         re.IGNORECASE)
WITHHELD = "[withheld]"


def sanitize(value: Any, secrets: list[str] | None = None) -> Any:
    """Withhold secret-looking keys, then scrub known secret values and token patterns."""
    secrets = known_secrets() if secrets is None else secrets

    def strip(v):
        if isinstance(v, dict):
            return {str(k): (WITHHELD if _SECRET_KEY.search(str(k)) and not isinstance(x, bool) else strip(x))
                    for k, x in v.items()}
        if isinstance(v, (list, tuple, set)):
            return [strip(x) for x in v]
        if isinstance(v, str):
            return redact(v, secrets)
        return v
    return scrub(strip(value), secrets)


def _run_with_timeout(fn: Probe, timeout: float) -> dict:
    box: dict = {}

    def target():
        try:
            box["res"] = fn()
        except Exception as e:  # noqa: BLE001
            box["err"] = e
    t = threading.Thread(target=target, name="health-probe", daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        return {"status": "unknown", "detail": f"check timed out after {timeout:g}s"}
    if "err" in box:
        e = box["err"]
        return {"status": "unknown", "detail": f"check failed: {type(e).__name__}: {e}"[:300]}
    res = box.get("res")
    if not isinstance(res, dict):
        return {"status": "unknown", "detail": "check returned no data"}
    if res.get("status") not in STATUSES:
        res = {**res, "status": "unknown"}
    return res


class HealthService:
    def __init__(self, probes: dict[str, Probe] | None = None, *, timeout: float = PROBE_TIMEOUT):
        self.probes: dict[str, Probe] = dict(probes or {})
        self.timeout = timeout

    def component(self, name: str) -> dict:
        if name not in self.probes:
            raise KeyError(name)
        started = time.monotonic()
        res = _run_with_timeout(self.probes[name], self.timeout)
        res["checked_ms"] = int((time.monotonic() - started) * 1000)
        return sanitize(res)

    def collect(self, only: list[str] | None = None) -> dict:
        names = [n for n in self.probes if not only or n in only]
        results: dict[str, dict] = {}
        threads = []
        for n in names:  # probes run in parallel; each has its own timeout
            t = threading.Thread(target=lambda n=n: results.__setitem__(n, self.component(n)), daemon=True)
            threads.append(t)
            t.start()
        for t in threads:
            t.join(self.timeout + 1)
        for n in names:
            results.setdefault(n, {"status": "unknown", "detail": "check timed out"})
        statuses = {n: r.get("status") for n, r in results.items()}
        if any(statuses.get(n) == "down" for n in CRITICAL):
            overall = "down"
        elif any(s in ("down", "degraded") for s in statuses.values()):
            overall = "degraded"
        else:
            overall = "ok"
        return sanitize({"status": overall, "ok": overall == "ok", "generated_at": time.time(),
                         "summary": statuses, "components": {n: results[n] for n in names}})


# ------------------------------------------------------------------ probes ---
def storage_probe(data_dir: Path | str, *, min_free_gb: float = 2.0, max_dbs: int = 12) -> Probe:
    def probe() -> dict:
        base = Path(data_dir)
        du = shutil.disk_usage(base if base.exists() else base.anchor or ".")
        free_gb = du.free / 1024 ** 3
        dbs = []
        candidates = sorted({*base.glob("*.db"), *base.glob("*/*.db")})[:max_dbs] if base.exists() else []
        for p in candidates:
            item = {"file": p.relative_to(base).as_posix(), "size_mb": round(p.stat().st_size / 1024 ** 2, 2)}
            try:
                con = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True, timeout=2)
                try:
                    row = con.execute("PRAGMA quick_check").fetchone()
                finally:
                    con.close()
                item["integrity"] = "ok" if row and row[0] == "ok" else f"problem: {row[0] if row else '?'}"[:200]
            except sqlite3.Error as e:
                item["integrity"] = f"unreadable: {e}"[:200]
            dbs.append(item)
        bad = [d for d in dbs if d["integrity"] != "ok"]
        status = "down" if free_gb < 0.5 else ("degraded" if bad or free_gb < min_free_gb else "ok")
        return {"status": status, "data_dir": str(base), "disk_free_gb": round(free_gb, 2),
                "disk_total_gb": round(du.total / 1024 ** 3, 2),
                "disk_used_percent": round(100 * (du.total - du.free) / du.total, 1) if du.total else None,
                "databases": dbs,
                "detail": "; ".join(f"{d['file']}: {d['integrity']}" for d in bad) or
                          (f"low disk space ({free_gb:.1f} GB free)" if free_gb < min_free_gb else "")}
    return probe


def database_probe(data_dir: Path | str, *, max_backup_age_h: float = 72.0) -> Probe:
    """Schema versions vs this build, quick_check of each database, and the age of the newest backup."""
    def probe() -> dict:
        from datetime import datetime, timezone
        from tmi.db_core import backup as bk
        st = bk.status(data_dir, integrity="quick")
        problems, notes = [], []
        for d in st["databases"]:
            if not d.get("exists"):
                continue
            if d.get("integrity", "ok") != "ok":
                problems.append(f"{d['file']}: {d['integrity']}")
            for comp, v in (d.get("components") or {}).items():
                if v.get("state") == "ahead":
                    problems.append(f"{d['file']}: {comp} v{v['version']} is newer than this build (v{v['head']})")
        latest = st["backups"]["latest"]
        has_data = any(d.get("exists") for d in st["databases"])
        age_h = None
        if latest:
            age_h = (datetime.now(timezone.utc) - datetime.fromisoformat(latest["created_at"])).total_seconds() / 3600
            if age_h > max_backup_age_h:
                problems.append(f"newest backup is {age_h:.0f} h old")
        elif has_data:
            notes.append("no backup yet (the daily backup runs about 10 minutes after start)")
        return {"status": "degraded" if problems else "ok", "engine": f"SQLite {st['sqlite_version']}",
                "databases": [{"file": d["file"], "size_bytes": d.get("size_bytes", 0),
                               "integrity": d.get("integrity", "") , "components": d.get("components", {})}
                              for d in st["databases"] if d.get("exists")],
                "backups": st["backups"]["count"], "last_backup": latest["name"] if latest else None,
                "last_backup_age_hours": round(age_h, 1) if age_h is not None else None,
                "detail": "; ".join(problems + notes)}
    return probe


def errors_probe(log_dir: Path | str | None = None, limit: int = 20) -> Probe:
    def probe() -> dict:
        errs = recent_errors(log_dir, limit=limit)
        recent = [e for e in errs if _age_seconds(e.get("ts")) < 3600]
        return {"status": "degraded" if recent else "ok", "count": len(errs), "last_hour": len(recent),
                "items": errs}
    return probe


def _age_seconds(ts) -> float:
    try:
        from datetime import datetime, timezone
        return (datetime.now(timezone.utc) - datetime.fromisoformat(str(ts).replace("Z", "+00:00"))).total_seconds()
    except Exception:  # noqa: BLE001
        return float("inf")


def modules_probe(mods: dict[str, str], *, required_any: bool = False) -> Probe:
    """Availability of optional Python packages (find_spec only; nothing is imported or run)."""
    def probe() -> dict:
        found = {label: importlib.util.find_spec(mod) is not None for label, mod in mods.items()}
        any_ok = any(found.values())
        status = "ok" if any_ok else ("down" if required_any else "disabled")
        return {"status": status, "engines": found}
    return probe


def providers_probe(settings) -> Probe:
    def probe() -> dict:
        from tmi import diagnostics
        rows = diagnostics.provider_rows(settings, None)
        out = [{"id": r["id"], "name": r["name"], "auth": r["auth"],
                "keys_set": sum(1 for v in (r.get("keys") or {}).values() if v), "keys_needed": len(r.get("keys") or {}),
                "last_ok": r.get("last_ok"), "last_error": r.get("last_error") or ""} for r in rows]
        configured = [r for r in out if r["auth"] in ("set", "not_required")]
        failing = [r for r in out if r["last_error"]]
        return {"status": "degraded" if failing else "ok", "mode": getattr(settings, "provider_mode", ""),
                "configured": len(configured), "providers": out,
                "detail": "no paid provider configured; free/local only" if len(configured) <= 1 else ""}
    return probe


def ollama_probe(settings) -> Probe:
    def probe() -> dict:
        from tmi import providers as prov
        st = prov.ollama_status(settings)
        status = "ok" if st.get("running") and st.get("model_installed") else ("degraded" if st.get("running") else "down")
        return {"status": status, "running": bool(st.get("running")), "model": st.get("model", ""),
                "model_installed": bool(st.get("model_installed")), "models": len(st.get("models") or []),
                "detail": str(st.get("detail") or "")[:200]}
    return probe


def mcp_probe(settings) -> Probe:
    def probe() -> dict:
        from tmi import mcp_client
        recs = mcp_client.load(settings)
        servers = []
        for rec in recs:
            pub = mcp_client.public(rec, settings)
            servers.append({"name": pub.get("name"), "type": pub.get("type"),
                            "enabled": pub.get("enabled", True), "tools": len(pub.get("tools") or [])})
        return {"status": "ok" if servers else "disabled", "count": len(servers), "servers": servers}
    return probe


def browser_probe() -> Probe:
    def probe() -> dict:
        has_pw = importlib.util.find_spec("playwright") is not None
        browsers_dir = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or
                            Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ms-playwright")
        installed = sorted(p.name for p in browsers_dir.glob("chromium*")) if browsers_dir.is_dir() else []
        status = "ok" if has_pw and installed else ("degraded" if has_pw else "down")
        return {"status": status, "playwright": has_pw, "chromium_builds": installed[:5],
                "detail": "" if status == "ok" else "run: python -m playwright install chromium"}
    return probe


def desktop_probe() -> Probe:
    def probe() -> dict:
        from tmi import auto_agent
        available = bool(auto_agent.desktop_available())
        allow = None
        try:
            from tmi.tools import desktop_control
            allow = bool(desktop_control.get_controller().allow_session)
        except Exception:  # noqa: BLE001
            pass
        return {"status": "ok" if available else "disabled", "available": available,
                "allowed_this_session": allow}
    return probe


def scheduler_probe(get_engine: Callable[[], Any] | None, get_legacy: Callable[[], Any] | None = None) -> Probe:
    def probe() -> dict:
        from tmi.routines.worker import default_worker
        worker = default_worker().status()
        eng = get_engine() if get_engine else None
        routines = eng.status() if eng is not None else None
        legacy = get_legacy() if get_legacy else None
        legacy_info = None
        if legacy is not None:
            items = legacy.store.list()
            legacy_info = {"schedules": len(items), "enabled": sum(1 for s in items if s.get("enabled")),
                           "registered": bool(getattr(legacy, "_job", None))}
        expected = bool((routines or {}).get("registered") or (legacy_info or {}).get("registered"))
        status = "ok" if worker["alive"] or not expected else "down"
        return {"status": status, "worker": worker, "routines": routines, "legacy_schedules": legacy_info,
                "detail": "" if status == "ok" else "routines worker thread is not running"}
    return probe


def queue_probe(v1_worker=None, v1_jobs=None, studio_jobs=None) -> Probe:
    def probe() -> dict:
        out: dict = {}
        degraded = []
        out["job_system"] = "tmi.jobs.JobRunner (studio.db: interactive + production lanes)"
        if v1_worker is not None:
            threads = getattr(v1_worker, "_threads", [])
            handlers = sorted(getattr(v1_worker, "handlers", {}) or {})
            alive = sum(1 for t in threads if t.is_alive())
            out["v1_worker"] = {"threads_alive": alive, "handlers": handlers, "started": bool(threads)}
            if not handlers:
                out["v1_worker"]["note"] = ("not started: tmi.queue has no handlers; all jobs run on "
                                            "tmi.jobs.JobRunner")
        if v1_jobs is not None:
            try:
                jobs = v1_jobs.list()
                counts: dict[str, int] = {}
                for j in jobs:
                    counts[j.get("status", "?")] = counts.get(j.get("status", "?"), 0) + 1
                out["v1_jobs"] = counts
            except Exception as e:  # noqa: BLE001
                out["v1_jobs"] = {"error": str(e)[:200]}
        if studio_jobs is not None:
            threads = getattr(studio_jobs, "_threads", [])
            alive = sum(1 for t in threads if t.is_alive())
            out["studio_jobs"] = {"threads_alive": alive, "kinds": sorted(getattr(studio_jobs, "handlers", {}) or {})}
            if threads and not alive:
                degraded.append("studio job workers stopped")
        return {"status": "degraded" if degraded else "ok", **out, "detail": "; ".join(degraded)}
    return probe


VOICE_ENGINES = {"faster-whisper (STT)": "faster_whisper", "vosk (STT)": "vosk", "piper (TTS)": "piper",
                 "pyttsx3 (TTS)": "pyttsx3", "edge-tts (TTS)": "edge_tts", "sounddevice (audio)": "sounddevice",
                 "webrtcvad (VAD)": "webrtcvad"}


def default_probes(*, settings=None, data_dir=None, get_engine=None, get_legacy=None, v1=None, studio=None) -> dict:
    probes: dict[str, Probe] = {}
    if settings is not None:
        probes["providers"] = providers_probe(settings)
        probes["ollama"] = ollama_probe(settings)
        probes["mcp"] = mcp_probe(settings)
    probes["browser"] = browser_probe()
    probes["desktop"] = desktop_probe()
    probes["scheduler"] = scheduler_probe(get_engine, get_legacy)
    probes["queue"] = queue_probe(getattr(v1, "worker", None), getattr(v1, "jobs", None),
                                  getattr(studio, "jobs", None))
    probes["voice"] = modules_probe(VOICE_ENGINES)
    if data_dir is not None:
        probes["storage"] = storage_probe(data_dir)
        probes["database"] = database_probe(data_dir)
    probes["errors"] = errors_probe()
    return probes
