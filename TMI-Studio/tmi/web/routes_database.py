"""/api/v1/database: status, backups, restore (two-step with a confirmation token), maintenance.

All routes sit behind the server's local-session guard (owner only). A restore is never done on a
single request: the first POST returns a short-lived, single-use confirmation token bound to that backup;
the second POST with the token verifies the backup, makes a pre-restore safety backup and restores.
The daily backup thread (tmi.db_core.backup.BackupScheduler) starts with the app (TMI_AUTO_BACKUP=0 off).
"""

from __future__ import annotations

import hmac
import secrets
import threading
import time

from fastapi import APIRouter, Body, HTTPException
from starlette.concurrency import run_in_threadpool

from tmi.db_core import backup as bk

PREFIX = "/api/v1/database"
CONFIRM_TTL = 300.0


def build_router(app, studio) -> APIRouter:
    r = APIRouter(prefix=PREFIX, tags=["database"])
    data_dir = studio.settings.data_dir
    secret_values = getattr(studio.settings, "secret_values", lambda: [])
    scheduler = bk.BackupScheduler(data_dir, secrets=secret_values, settings=studio.settings)
    app.state.backup_scheduler = scheduler
    app.router.on_startup.append(scheduler.start)
    app.router.on_shutdown.append(scheduler.stop)
    tokens: dict[str, tuple[str, float]] = {}  # token -> (backup name, expiry)
    lock = threading.Lock()
    op_lock = threading.Lock()  # one backup/restore/maintenance at a time

    def _bad(e: Exception, code: int = 400):
        raise HTTPException(code, str(e)[:500])

    @r.get("/status")
    def status(integrity: str = "quick"):
        if integrity not in ("none", "quick", "full"):
            raise HTTPException(400, "integrity must be none, quick or full")
        out = bk.status(data_dir, integrity=integrity)
        out["scheduler"] = scheduler.info()
        return out

    @r.get("/backups")
    def backups():
        return {"backups": bk.list_backups(data_dir)}

    @r.post("/backup")
    async def backup_now(body: dict = Body(default={})):
        note = str((body or {}).get("note") or "")[:200]

        def run():
            with op_lock:
                return bk.create_backup(data_dir, kind="manual", secrets=secret_values(), settings=studio.settings,
                                        note=note)
        return await run_in_threadpool(run)

    @r.get("/backups/{name}/verify")
    async def verify(name: str):
        try:
            path = bk.resolve_backup(data_dir, name)
        except bk.BackupError as e:
            raise HTTPException(404, str(e))
        res = await run_in_threadpool(bk.verify_backup, path)
        res.pop("manifest", None)
        return res

    @r.post("/restore")
    async def restore(body: dict = Body(...)):
        name = str((body or {}).get("backup") or "")
        try:
            bk.resolve_backup(data_dir, name)
        except bk.BackupError as e:
            raise HTTPException(404, str(e))
        token = str((body or {}).get("confirm_token") or "")
        now = time.monotonic()
        with lock:
            for t, (_n, exp) in list(tokens.items()):
                if exp < now:
                    tokens.pop(t, None)
            if not token:
                new = secrets.token_urlsafe(24)
                tokens[new] = (name, now + CONFIRM_TTL)
                return {"confirm_required": True, "confirm_token": new, "expires_in": int(CONFIRM_TTL),
                        "backup": name,
                        "warning": "Restoring replaces the current databases and JSON stores with this backup. "
                                   "A pre-restore safety backup is made first. Send the same request with "
                                   "confirm_token to proceed; restart the app afterwards."}
            match = next((t for t in tokens if hmac.compare_digest(t, token)), None)
            if match is None or tokens[match][0] != name:
                raise HTTPException(403, "invalid or expired confirmation token")
            tokens.pop(match, None)  # single use

        def run():
            with op_lock:
                return bk.restore_backup(data_dir, name, secrets=secret_values(), settings=studio.settings)
        try:
            return await run_in_threadpool(run)
        except bk.BackupError as e:
            _bad(e, 409)

    @r.post("/maintenance")
    async def maintenance(body: dict = Body(default={})):
        body = body or {}
        vacuum = body.get("vacuum", False)
        if not isinstance(vacuum, bool):
            raise HTTPException(400, "vacuum must be true or false")
        integrity = body.get("integrity", "quick")
        if integrity not in ("quick", "full"):
            raise HTTPException(400, "integrity must be quick or full")

        def run():
            with op_lock:
                out = bk.maintenance(data_dir, vacuum=vacuum)
                out["integrity"] = bk.integrity_check(data_dir, full=integrity == "full")
                return out
        return await run_in_threadpool(run)

    return r


__all__ = ["PREFIX", "build_router"]
