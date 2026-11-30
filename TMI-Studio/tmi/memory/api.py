"""FastAPI router for memory. Mount with app.include_router(create_router())."""

from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .store import MemoryStore, default_store


class FactIn(BaseModel):
    text: str
    category: str = "fact"
    pinned: bool = False
    scope: str = "owner"
    source: str | None = None


class FactPatch(BaseModel):
    text: str | None = None
    category: str | None = None
    pinned: bool | None = None


class ProfileIn(BaseModel):
    key: str
    value: Any = None


class SettingsIn(BaseModel):
    enabled: bool | None = None
    share_with_teammates: bool | None = None


class WorkstreamIn(BaseModel):
    title: str
    status: str = "active"


class WorkstreamPatch(BaseModel):
    title: str | None = None
    status: str | None = None
    add_decision: str | None = None
    next_steps: list[str] | None = None
    link_kind: str | None = None
    link_id: str | None = None


class JournalIn(BaseModel):
    entry: str
    day: str | None = None


def _refuse_secret(text: str) -> None:
    """Owner/agent writes refuse secret-shaped text outright (stored rows are also redacted)."""
    from tmi.memory_store import secret_reason

    reason = secret_reason(str(text or ""))
    if reason:
        raise HTTPException(400, f"refused to store secret: {reason}")


def create_router(get_store: Callable[[], MemoryStore] = default_store, prefix: str = "/memory") -> APIRouter:
    r = APIRouter(prefix=prefix, tags=["memory"])

    @r.get("/settings")
    def settings():
        return get_store().get_settings()

    @r.patch("/settings")
    def patch_settings(body: SettingsIn):
        return get_store().update_settings(**body.model_dump())

    @r.get("/profile")
    def profile():
        return get_store().get_profile()

    @r.put("/profile")
    def put_profile(body: ProfileIn):
        try:
            return get_store().set_profile(body.key, body.value)
        except ValueError as e:
            raise HTTPException(400, str(e))

    @r.delete("/profile/{key}")
    def del_profile(key: str):
        if not get_store().delete_profile(key):
            raise HTTPException(404, "not found")
        return {"ok": True}

    @r.get("/facts")
    def facts(category: str | None = None, scope: str | None = None, limit: int = 200):
        return get_store().list_facts(category=category, scope=scope, limit=limit)

    @r.post("/facts")
    def add_fact(body: FactIn):
        _refuse_secret(body.text)
        try:
            f = get_store().add_fact(body.text, body.category, source=body.source, scope=body.scope, pinned=body.pinned)
        except ValueError as e:
            raise HTTPException(400, str(e))
        if f is None:
            raise HTTPException(409, "memory is disabled")
        return f

    @r.patch("/facts/{fid}")
    def patch_fact(fid: str, body: FactPatch):
        if body.text is not None:
            _refuse_secret(body.text)
        f = get_store().update_fact(fid, **body.model_dump())
        if not f:
            raise HTTPException(404, "not found")
        return f

    @r.delete("/facts/{fid}")
    def del_fact(fid: str):
        if not get_store().delete_fact(fid):
            raise HTTPException(404, "not found")
        return {"ok": True}

    @r.get("/recall")
    def recall(q: str, limit: int = 8):
        return get_store().recall(q, limit=limit)

    @r.get("/journal")
    def journal(limit: int = 30):
        return get_store().journal_list(limit)

    @r.post("/journal")
    def journal_add(body: JournalIn):
        return get_store().journal_add(body.entry, body.day)

    @r.post("/journal/{day}/summarize")
    def journal_sum(day: str):
        return get_store().summarize_day(day)

    @r.get("/workstreams")
    def workstreams(status: str | None = None):
        return get_store().list_workstreams(status)

    @r.post("/workstreams")
    def ws_create(body: WorkstreamIn):
        try:
            return get_store().create_workstream(body.title, status=body.status)
        except ValueError as e:
            raise HTTPException(400, str(e))

    @r.patch("/workstreams/{wid}")
    def ws_patch(wid: str, body: WorkstreamPatch):
        d = body.model_dump()
        link = (d.pop("link_kind"), d.pop("link_id"))
        try:
            ws = get_store().update_workstream(wid, link=link if all(link) else None, **d)
        except ValueError as e:
            raise HTTPException(400, str(e))
        if not ws:
            raise HTTPException(404, "not found")
        return ws

    @r.delete("/workstreams/{wid}")
    def ws_del(wid: str):
        if not get_store().delete_workstream(wid):
            raise HTTPException(404, "not found")
        return {"ok": True}

    @r.get("/transcripts/search")
    def tsearch(q: str, limit: int = 20):
        return get_store().search_transcripts(q, limit)

    @r.get("/transcripts/{conversation_id}")
    def transcript(conversation_id: str):
        return get_store().get_transcript(conversation_id)

    @r.get("/export")
    def export():
        return get_store().export()

    return r
