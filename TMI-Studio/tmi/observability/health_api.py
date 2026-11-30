"""Health dashboard API (/api/v1/health) and the app wiring for routines, skills and logging.

``create_router(app)`` is included once by tmi.web.server. Besides the health routes it registers
startup/shutdown hooks that:
  * configure structured JSON logging with rotation (<data_dir>/logs/tmi.jsonl) and register the
    Studio's secret values for redaction;
  * bind the routines runner to the Studio (routines start real agent/orchestrator jobs), point the
    v1 skills registry at the built-in skills/ folder, and subscribe routines to the event bus;
  * on shutdown, gracefully stop the routines engine, the shared background worker and logging.
All routes sit behind the server's local-session guard (owner only).
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from .health import HealthService, default_probes

log = logging.getLogger("tmi.observability.health")
PREFIX = "/api/v1/health"


def _data_dir(app) -> Path:
    studio = getattr(app.state, "studio", None)
    d = getattr(getattr(studio, "settings", None), "data_dir", None)
    if d:
        return Path(d)
    from tmi.paths import data_dir
    return data_dir()


def build_service(app) -> HealthService:
    studio = getattr(app.state, "studio", None)
    v1 = getattr(app.state, "v1", None)
    return HealthService(default_probes(
        settings=getattr(studio, "settings", None), data_dir=_data_dir(app),
        get_engine=(lambda: getattr(v1, "routines", None)) if v1 is not None else None,
        get_legacy=lambda: getattr(app.state, "scheduler", None), v1=v1, studio=studio))


def wire(app) -> dict:
    """Startup wiring (idempotent). Returns what was wired, for logs and tests."""
    done: dict[str, Any] = {}
    studio = getattr(app.state, "studio", None)
    v1 = getattr(app.state, "v1", None)
    try:
        from . import logging as olog
        olog.configure(_data_dir(app))
        if studio is not None and hasattr(studio.settings, "secret_values"):
            olog.register_secret_provider(studio.settings.secret_values)
        done["logging"] = True
    except Exception:  # noqa: BLE001
        log.exception("logging setup failed")
    skills = getattr(v1, "skills", None)
    if skills is not None and getattr(skills, "builtin_dir", None) is None:
        from tmi.skills import builtin_skills_dir
        skills.builtin_dir = builtin_skills_dir()
        done["builtin_skills"] = str(skills.builtin_dir or "")
    if studio is not None:
        from tmi.routines.runner import bind_studio
        bind_studio(studio, skills=(lambda: skills) if skills is not None else None)
        done["runner_bound"] = True
    routines = getattr(v1, "routines", None)
    bus = getattr(v1, "bus", None)
    if routines is not None and bus is not None and getattr(routines, "_bus_unsub", None) is None:
        routines.attach_bus(bus)
        done["bus_attached"] = True
    if getattr(app.state, "health", None) is None:
        app.state.health = build_service(app)
    return done


def shutdown(app) -> None:
    """Graceful: routines finish in-flight runs, the shared worker exits, logs are flushed."""
    v1 = getattr(app.state, "v1", None)
    routines = getattr(v1, "routines", None)
    try:
        if routines is not None:
            routines.stop(timeout=10)
        from tmi.routines.worker import default_worker
        default_worker().stop(timeout=10)
    except Exception:  # noqa: BLE001
        log.exception("routines shutdown failed")
    try:
        from . import logging as olog
        olog.shutdown()
    except Exception:  # noqa: BLE001
        pass


def create_router(app=None, *, service: HealthService | None = None, prefix: str = PREFIX) -> APIRouter:
    r = APIRouter(prefix=prefix, tags=["health"])

    def svc(request: Request) -> HealthService:
        s = service or getattr(request.app.state, "health", None)
        if s is None:
            s = request.app.state.health = build_service(request.app)
        return s

    @r.get("")
    async def health(request: Request, only: str | None = None):
        names = [x.strip() for x in only.split(",")] if only else None
        return await run_in_threadpool(svc(request).collect, names)

    @r.get("/components")
    def components(request: Request):
        return {"components": sorted(svc(request).probes)}

    @r.get("/{component}")
    async def component(component: str, request: Request):
        s = svc(request)
        if component not in s.probes:
            raise HTTPException(404, "unknown component")
        return await run_in_threadpool(s.component, component)

    if app is not None:
        app.router.on_startup.append(lambda: wire(app))
        app.router.on_shutdown.append(lambda: shutdown(app))
    return r


__all__ = ["create_router", "wire", "shutdown", "build_service", "PREFIX"]
