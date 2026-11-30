"""FastAPI router for the Skills Manager."""

from __future__ import annotations

from typing import Callable

from fastapi import APIRouter, HTTPException
from fastapi.responses import PlainTextResponse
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


class MarkdownIn(BaseModel):
    markdown: str
    install: bool = False


class CreateIn(BaseModel):
    markdown: str | None = None
    name: str | None = None
    description: str | None = None
    body: str | None = None
    meta: dict | None = None


class EditIn(BaseModel):
    markdown: str | None = None
    description: str | None = None
    body: str | None = None
    meta: dict | None = None


class WorkflowIn(BaseModel):
    name: str
    description: str
    steps: list
    approved: bool
    success: bool
    inputs: list | None = None
    tools: list[str] | None = None
    permissions: list[str] | None = None
    output_format: str = ""
    source_run: str = ""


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

    @r.post("")
    def create(body: CreateIn):
        """Owner creates a skill (Markdown, or fields) - installed directly as version 1."""
        reg = get_registry()
        if body.markdown:
            return guard(reg.create_md, body.markdown, install=True)
        if not body.name:
            raise HTTPException(400, "markdown or name/description/body required")
        meta = dict(body.meta or {})
        return guard(lambda: (reg.propose(body.name, body.description or "", body.body or "", None,
                                          triggers=meta.get("triggers"), tools=meta.get("tools"),
                                          proposed_by="owner", extra_meta=meta),
                              reg.approve(body.name, reviewer="owner"))[1])

    @r.get("/index")
    def index(bot: str | None = None):
        return get_registry().index(bot=bot)

    @r.get("/usage")
    def usage_all(limit: int = 50):
        return get_registry().usage(None, limit=limit)

    @r.post("/validate")
    def validate(body: MarkdownIn):
        return get_registry().validate_md(body.markdown)

    @r.post("/import")
    def import_md(body: MarkdownIn):
        """Import a SKILL.md: a draft for review unless install=true."""
        return guard(get_registry().import_md, body.markdown, install=body.install)

    @r.post("/from-workflow")
    def from_workflow(body: WorkflowIn):
        """Save a successful, owner-approved workflow as a draft skill (still needs review)."""
        return guard(get_registry().from_workflow, body.name, body.description, body.steps,
                     approved=body.approved, success=body.success, inputs=body.inputs, tools=body.tools,
                     permissions=body.permissions, output_format=body.output_format,
                     source_run=body.source_run, proposed_by="owner")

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

    @r.put("/{name}")
    def edit(name: str, body: EditIn):
        """Edit: saved as a new version (built-ins get a user override)."""
        return guard(get_registry().edit, name, markdown=body.markdown, description=body.description,
                     body=body.body, meta=body.meta)

    @r.get("/{name}/export")
    def export(name: str):
        text = guard(get_registry().export_md, name)
        return PlainTextResponse(text, media_type="text/markdown; charset=utf-8",
                                 headers={"Content-Disposition": f'attachment; filename="{name}.SKILL.md"'})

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

    @r.get("/{name}/versions/{version}")
    def version(name: str, version: int):
        return guard(get_registry().get_version, name, version)

    @r.post("/{name}/rollback/{version}")
    def rollback(name: str, version: int):
        return guard(get_registry().rollback, name, version)

    @r.post("/{name}/test")
    def test(name: str, body: RunIn | None = None):
        """Dry run: the plan (steps, tools, permissions, approval points). Nothing executes."""
        return guard(get_registry().plan, name, body.inputs if body else {})

    @r.post("/{name}/run")
    @r.post("/{name}/execute")
    def run(name: str, body: RunIn | None = None):
        return guard(get_registry().run, name, body.inputs if body else {})

    @r.get("/{name}/usage")
    def usage(name: str, limit: int = 50):
        return get_registry().usage(name, limit=limit)

    return r
