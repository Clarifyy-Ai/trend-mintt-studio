"""FastAPI router for skills."""

from __future__ import annotations

from typing import Callable

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .registry import SkillError, SkillRegistry, default_registry


class ProposeIn(BaseModel):
    name: str
    description: str
    body: str
    helper_files: dict[str, str] | None = None
    triggers: list[str] | None = None
    tools: list[str] | None = None


class ApproveIn(BaseModel):
    description: str | None = None
    body: str | None = None


class EnableIn(BaseModel):
    enabled: bool
    bot: str | None = None


class RunIn(BaseModel):
    inputs: dict = {}


def create_router(get_registry: Callable[[], SkillRegistry] = default_registry, prefix: str = "/skills") -> APIRouter:
    r = APIRouter(prefix=prefix, tags=["skills"])

    def guard(fn, *a, **kw):
        try:
            return fn(*a, **kw)
        except SkillError as e:
            raise HTTPException(400, str(e))

    @r.get("")
    def list_(bot: str | None = None):
        return get_registry().list(bot=bot)

    @r.get("/index")
    def index(bot: str | None = None):
        return get_registry().index(bot=bot)

    @r.get("/drafts")
    def drafts():
        return get_registry().list_drafts()

    @r.post("/drafts")
    def propose(body: ProposeIn):
        return guard(get_registry().propose, body.name, body.description, body.body, body.helper_files,
                     triggers=body.triggers, tools=body.tools, proposed_by="owner")

    @r.get("/drafts/{name}")
    def draft(name: str):
        return guard(get_registry().get_draft, name)

    @r.post("/drafts/{name}/approve")
    def approve(name: str, body: ApproveIn | None = None):
        return guard(get_registry().approve, name, edits=body.model_dump() if body else None)

    @r.post("/drafts/{name}/reject")
    def reject(name: str):
        if not get_registry().reject(name):
            raise HTTPException(404, "not found")
        return {"ok": True}

    @r.get("/{name}")
    def load(name: str):
        return guard(get_registry().load, name)

    @r.delete("/{name}")
    def delete(name: str):
        if not get_registry().delete(name):
            raise HTTPException(404, "not found or built-in")
        return {"ok": True}

    @r.patch("/{name}/enabled")
    def enable(name: str, body: EnableIn):
        return guard(get_registry().set_enabled, name, body.enabled, bot=body.bot)

    @r.get("/{name}/versions")
    def versions(name: str):
        return get_registry().versions(name)

    @r.post("/{name}/rollback/{version}")
    def rollback(name: str, version: int):
        return guard(get_registry().rollback, name, version)

    @r.post("/{name}/run")
    def run(name: str, body: RunIn | None = None):
        return guard(get_registry().run, name, body.inputs if body else {})

    return r
