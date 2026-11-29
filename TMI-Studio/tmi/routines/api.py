"""FastAPI routers: /routines (authenticated owner API) and /hooks/{id}/{secret} (public webhook)."""

from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from .engine import RoutineEngine, RoutineError, default_engine


class RoutineIn(BaseModel):
    name: str
    trigger: Any
    action: dict
    budget_inr: float = 0.0
    missed_policy: str = "skip"
    overlap: str = "skip"
    enabled: bool = True


class RoutinePatch(BaseModel):
    name: str | None = None
    trigger: Any = None
    action: dict | None = None
    budget_inr: float | None = None
    missed_policy: str | None = None
    overlap: str | None = None
    enabled: bool | None = None


class PreviewIn(BaseModel):
    trigger: Any
    n: int = 5


class EventIn(BaseModel):
    event: str
    payload: dict = {}


def _err(e: RoutineError):
    return HTTPException(getattr(e, "status_code", 400), str(e))


def create_router(get_engine: Callable[[], RoutineEngine] = default_engine, prefix: str = "/routines") -> APIRouter:
    r = APIRouter(prefix=prefix, tags=["routines"])

    @r.get("")
    def list_():
        return get_engine().list()

    @r.post("")
    def create(body: RoutineIn):
        try:
            return get_engine().create(body.name, body.trigger, body.action, budget_inr=body.budget_inr,
                                       missed_policy=body.missed_policy, overlap=body.overlap, enabled=body.enabled)
        except (RoutineError, ValueError) as e:
            raise HTTPException(400, str(e))

    @r.post("/preview")
    def preview(body: PreviewIn):
        try:
            return {"next": get_engine().preview(body.trigger, body.n)}
        except (RoutineError, ValueError) as e:
            raise HTTPException(400, str(e))

    @r.get("/approvals")
    def approvals(status: str | None = "pending"):
        return get_engine().list_approvals(status)

    @r.post("/approvals/{aid}/approve")
    def approve(aid: str):
        try:
            return get_engine().approve(aid)
        except RoutineError as e:
            raise _err(e)

    @r.post("/approvals/{aid}/reject")
    @r.post("/approvals/{aid}/deny")  # alias used by the unified approvals UI
    def reject(aid: str):
        try:
            return get_engine().reject(aid)
        except RoutineError as e:
            raise _err(e)

    @r.post("/events")
    def event(body: EventIn):
        return get_engine().emit_event(body.event, body.payload)

    @r.get("/{rid}")
    def get(rid: str, reveal_secret: bool = False):
        x = get_engine().get(rid, reveal_secret=reveal_secret)
        if not x:
            raise HTTPException(404, "not found")
        return x

    @r.patch("/{rid}")
    def patch(rid: str, body: RoutinePatch):
        try:
            return get_engine().update(rid, **body.model_dump())
        except (RoutineError, ValueError) as e:
            raise HTTPException(404 if "unknown" in str(e) else 400, str(e))

    @r.delete("/{rid}")
    def delete(rid: str):
        if not get_engine().delete(rid):
            raise HTTPException(404, "not found")
        return {"ok": True}

    @r.post("/{rid}/run")
    def run_now(rid: str, payload: dict | None = None):
        try:
            return get_engine().fire(rid, payload or {}, reason="run_now")
        except RoutineError as e:
            raise HTTPException(404, str(e))

    @r.post("/{rid}/pause")
    def pause(rid: str):
        try:
            return get_engine().pause(rid)
        except RoutineError as e:
            raise HTTPException(404, str(e))

    @r.post("/{rid}/resume")
    def resume(rid: str):
        try:
            return get_engine().resume(rid)
        except RoutineError as e:
            raise HTTPException(404, str(e))

    @r.get("/{rid}/history")
    def history(rid: str):
        return get_engine().history(rid)

    return r


def create_webhook_router(get_engine: Callable[[], RoutineEngine] = default_engine) -> APIRouter:
    """Public, unauthenticated route; the secret in the path (plus optional HMAC) authorizes it."""
    r = APIRouter(tags=["routines"])

    @r.post("/hooks/{rid}/{secret}")
    async def hook(rid: str, secret: str, request: Request):
        body = await request.body()
        try:
            entry = get_engine().handle_webhook(rid, secret, body, request.headers.get("x-signature-256"))
        except RoutineError as e:
            raise _err(e)
        return {"ok": True, "run_id": entry.get("run_id"), "status": entry.get("status")}

    return r
