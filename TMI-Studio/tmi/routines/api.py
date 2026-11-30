"""FastAPI routers: /routines (authenticated owner API) and /hooks/{id}/{secret} (public webhook)."""

from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from .engine import RoutineEngine, RoutineError, default_engine


class RoutineIn(BaseModel):
    name: str
    trigger: Any
    action: dict
    budget_inr: float = 0.0
    missed_policy: str = "skip"
    overlap: str = "skip"
    enabled: bool = True
    condition: str | None = None
    retries: int = 0
    retry_backoff_seconds: float = 5.0
    timeout_seconds: float = 1800.0
    rate_limit: dict | None = None
    validate_: dict | None = Field(default=None, alias="validate")

    model_config = {"populate_by_name": True}


class RoutinePatch(BaseModel):
    name: str | None = None
    trigger: Any = None
    action: dict | None = None
    budget_inr: float | None = None
    missed_policy: str | None = None
    overlap: str | None = None
    enabled: bool | None = None
    condition: str | None = None
    retries: int | None = None
    retry_backoff_seconds: float | None = None
    timeout_seconds: float | None = None
    rate_limit: dict | None = None
    validate_: dict | None = Field(default=None, alias="validate")

    model_config = {"populate_by_name": True}


class PreviewIn(BaseModel):
    trigger: Any
    n: int = 5


class EventIn(BaseModel):
    event: str
    payload: dict = {}
    idempotency_key: str | None = None


class ConditionIn(BaseModel):
    condition: str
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
                                       missed_policy=body.missed_policy, overlap=body.overlap, enabled=body.enabled,
                                       condition=body.condition, retries=body.retries,
                                       retry_backoff_seconds=body.retry_backoff_seconds,
                                       timeout_seconds=body.timeout_seconds, rate_limit=body.rate_limit,
                                       validate=body.validate_)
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
        return get_engine().emit_event(body.event, body.payload, idempotency_key=body.idempotency_key)

    @r.get("/status")
    def status():
        return get_engine().status()

    @r.post("/poll-files")
    def poll_files():
        """Check watched folders now (the background worker also polls every few seconds)."""
        return get_engine().poll_files()

    @r.post("/conditions/test")
    def test_condition(body: ConditionIn):
        from .conditions import ConditionError, evaluate
        try:
            return {"ok": True, "result": evaluate(body.condition, {"payload": body.payload, "trigger": {}})}
        except ConditionError as e:
            return {"ok": False, "error": str(e)}

    @r.get("/{rid}")
    def get(rid: str, reveal_secret: bool = False):
        x = get_engine().get(rid, reveal_secret=reveal_secret)
        if not x:
            raise HTTPException(404, "not found")
        return x

    @r.patch("/{rid}")
    def patch(rid: str, body: RoutinePatch):
        try:
            fields = body.model_dump(exclude_unset=True)
            if "validate_" in fields:
                fields["validate"] = fields.pop("validate_")
            return get_engine().update(rid, **fields)
        except (RoutineError, ValueError) as e:
            raise HTTPException(404 if "unknown" in str(e) else 400, str(e))

    @r.delete("/{rid}")
    def delete(rid: str):
        if not get_engine().delete(rid):
            raise HTTPException(404, "not found")
        return {"ok": True}

    @r.post("/{rid}/run")
    def run_now(rid: str, request: Request, payload: dict | None = None, check_condition: bool = False):
        key = request.headers.get("idempotency-key")
        try:
            return get_engine().fire(rid, payload or {}, reason="run_now", check_condition=check_condition,
                                     idempotency_key=f"run_now:{key}" if key else None)
        except RoutineError as e:
            raise HTTPException(404, str(e))

    @r.post("/{rid}/enable")
    def enable(rid: str):
        try:
            return get_engine().enable(rid)
        except RoutineError as e:
            raise HTTPException(404, str(e))

    @r.post("/{rid}/disable")
    def disable(rid: str):
        try:
            return get_engine().disable(rid)
        except RoutineError as e:
            raise HTTPException(404, str(e))

    @r.post("/{rid}/rotate-secret")
    def rotate_secret(rid: str):
        try:
            return get_engine().rotate_secret(rid)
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
            entry = get_engine().handle_webhook(rid, secret, body, request.headers.get("x-signature-256"),
                                                headers=dict(request.headers))
        except RoutineError as e:
            raise _err(e)
        return {"ok": True, "run_id": entry.get("run_id"), "status": entry.get("status"),
                "duplicate": bool(entry.get("duplicate"))}

    return r
