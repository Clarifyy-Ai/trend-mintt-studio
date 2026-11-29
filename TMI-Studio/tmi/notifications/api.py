"""FastAPI router: GET /notifications, POST /notifications/{id}/read,
GET/PATCH /notifications/preferences, POST /push/register (spec route table)."""

from __future__ import annotations

from typing import Callable

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .store import NotificationCenter, default_center


class PushIn(BaseModel):
    token: str
    platform: str
    label: str = ""


class NotifyIn(BaseModel):
    event: str = "general"
    title: str
    body: str = ""
    level: str = "info"
    data: dict | None = None


def create_router(get_center: Callable[[], NotificationCenter] = default_center, prefix: str = "") -> APIRouter:
    r = APIRouter(prefix=prefix, tags=["notifications"])

    @r.get("/notifications")
    def list_(unread_only: bool = False, limit: int = 50):
        c = get_center()
        return {"items": c.list(unread_only=unread_only, limit=limit), "unread": c.unread_count()}

    @r.post("/notifications")
    def create(body: NotifyIn):
        return get_center().notify(body.event, body.title, body.body, data=body.data, level=body.level)

    @r.get("/notifications/preferences")
    def prefs():
        return get_center().get_prefs()

    @r.patch("/notifications/preferences")
    def patch_prefs(body: dict):
        try:
            return get_center().update_prefs(body)
        except ValueError as e:
            raise HTTPException(400, str(e))

    @r.post("/notifications/read-all")
    def read_all():
        return {"updated": get_center().mark_all_read()}

    @r.post("/notifications/{nid}/read")
    def read(nid: str):
        c = get_center()
        if not c.get(nid):
            raise HTTPException(404, "not found")
        c.mark_read(nid)
        return {"ok": True}

    @r.delete("/notifications/{nid}")
    def delete(nid: str):
        if not get_center().delete(nid):
            raise HTTPException(404, "not found")
        return {"ok": True}

    @r.post("/push/register")
    def push_register(body: PushIn):
        try:
            return get_center().register_device(body.token, body.platform, label=body.label)
        except ValueError as e:
            raise HTTPException(400, str(e))

    @r.get("/push/devices")
    def push_devices():
        return get_center().devices()

    return r
