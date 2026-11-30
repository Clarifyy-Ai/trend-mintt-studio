"""/api/v1/orchestrator: agents CRUD, tasks, approvals passthrough, deliverables, SSE events.

Contract: docs/API_ORCHESTRATOR.md. Sits behind the server's local-session guard. The
orchestrator instance is ``app.state.orchestrator`` (tests may replace its llm_factory).
"""

from __future__ import annotations

import json
import time

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import StreamingResponse

PREFIX = "/api/v1/orchestrator"


def build_router(app, studio) -> APIRouter:
    from tmi.orchestrator import assess, get_orchestrator
    from tmi.orchestrator.engine import IDLE
    from tmi.orchestrator.tools import describe

    app.state.orchestrator = get_orchestrator(studio)
    r = APIRouter(prefix=PREFIX, tags=["orchestrator"])

    def orch():
        return app.state.orchestrator

    def task_or_404(task_id: str):
        task = orch().get(task_id)
        if task is None:
            raise HTTPException(404, "Unknown task")
        return task

    def guarded(fn, *a, **kw):
        try:
            return fn(*a, **kw)
        except KeyError:
            raise HTTPException(404, "Not found")
        except PermissionError as exc:
            raise HTTPException(403, str(exc))
        except RuntimeError as exc:
            raise HTTPException(409, str(exc))
        except ValueError as exc:
            raise HTTPException(400, str(exc))

    # ---------------------------------------------------------------- agents
    @r.get("/agents")
    def agents():
        return {"agents": orch().registry.list()}

    @r.get("/agents/{agent_id}")
    def agent(agent_id: str):
        a = orch().registry.get(agent_id)
        if a is None:
            raise HTTPException(404, "Unknown agent")
        return a

    @r.post("/agents", status_code=201)
    def create_agent(body: dict = Body(...)):
        return guarded(orch().registry.create, body)

    @r.patch("/agents/{agent_id}")
    def update_agent(agent_id: str, body: dict = Body(...)):
        return guarded(orch().registry.update, agent_id, body)

    @r.delete("/agents/{agent_id}")
    def delete_agent(agent_id: str):
        return {"deleted": guarded(orch().registry.delete, agent_id)}

    @r.get("/tools")
    def tools():
        return {"tools": describe(orch().tools())}

    # ---------------------------------------------------------------- tasks
    @r.post("/tasks", status_code=201)
    def create_task(body: dict = Body(...)):
        o = orch()
        task = guarded(o.create_task, str(body.get("request") or ""), mode=str(body.get("mode") or "auto"),
                       agent_id=str(body.get("agent_id") or ""), limits=body.get("limits") or None,
                       require_plan_approval=bool(body.get("require_plan_approval")),
                       conv_id=str(body.get("conv_id") or ""), parent_id=body.get("parent_id") or None)
        return o.start(task["id"])

    @r.get("/tasks")
    def list_tasks(status: str | None = None, limit: int = 50):
        return {"tasks": orch().list(status or None, max(1, min(int(limit), 500)))}

    @r.get("/tasks/{task_id}")
    def get_task(task_id: str):
        task_or_404(task_id)
        orch().sync_external(task_id)
        return orch().view(task_id)

    for action in ("cancel", "pause", "resume", "retry"):
        def make(action=action):
            def handler(task_id: str):
                task_or_404(task_id)
                return guarded(getattr(orch(), action), task_id)
            handler.__name__ = f"task_{action}"
            return handler
        r.add_api_route(f"/tasks/{{task_id}}/{action}", make(), methods=["POST"])

    @r.post("/tasks/{task_id}/plan/approve")
    def approve_plan(task_id: str, body: dict = Body(...)):
        task_or_404(task_id)
        decision = str(body.get("decision") or "")
        if decision not in ("approve", "deny"):
            raise HTTPException(400, "decision must be approve or deny")
        return guarded(orch().approve_plan, task_id, decision)

    @r.get("/tasks/{task_id}/approvals")
    def approvals(task_id: str):
        task_or_404(task_id)
        orch().sync_external(task_id)
        return {"approvals": orch().approvals(task_id)}

    @r.post("/tasks/{task_id}/approvals/{subtask_id}")
    def resolve(task_id: str, subtask_id: str, body: dict = Body(...)):
        task_or_404(task_id)
        return guarded(orch().resolve_approval, task_id, subtask_id, str(body.get("decision") or ""),
                       body.get("value"))

    @r.get("/tasks/{task_id}/deliverables")
    def task_deliverables(task_id: str):
        task_or_404(task_id)
        return {"deliverables": orch().deliverables(task_id)}

    @r.get("/deliverables")
    def deliverables(limit: int = 50):
        return {"deliverables": orch().deliverables(None, max(1, min(int(limit), 500)))}

    @r.get("/tasks/{task_id}/events/log")
    def events_log(task_id: str, after: int = 0):
        task_or_404(task_id)
        return {"events": orch().store.events(task_id, after)}

    @r.get("/tasks/{task_id}/events")
    def events(task_id: str, request: Request, after: int = 0, max_seconds: float = 1800.0):
        task_or_404(task_id)
        try:
            after = max(after, int(request.headers.get("last-event-id") or 0))
        except ValueError:
            pass

        def gen():
            o = orch()
            seq = after
            started = last_beat = time.monotonic()
            idle_since = None
            while True:
                o.sync_external(task_id)
                for ev in o.store.events(task_id, seq):
                    seq = ev["seq"]
                    yield f"id: {seq}\nevent: {ev['type']}\ndata: {json.dumps(ev, ensure_ascii=False, default=str)}\n\n"
                task = o.get(task_id)
                status = task["status"]
                busy = o._driver_alive(task_id)
                if status in IDLE and not busy:
                    # one extra pass so events written just before settling are flushed
                    if idle_since is not None:
                        yield f"event: done\ndata: {json.dumps({'status': status})}\n\n"
                        return
                    idle_since = time.monotonic()
                    continue
                idle_since = None
                now = time.monotonic()
                if now - started > max_seconds:
                    yield f"event: done\ndata: {json.dumps({'status': status, 'timeout': True})}\n\n"
                    return
                if now - last_beat > 15:
                    last_beat = now
                    yield ": keep-alive\n\n"
                time.sleep(0.1)

        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    # ---------------------------------------------------------------- chat escalation
    @r.post("/route")
    def route(body: dict = Body(...)):
        text = str(body.get("text") or "")
        out = assess(text)
        if out["mode"] == "orchestrator" and body.get("create"):
            o = orch()
            task = guarded(o.create_task, text, mode="orchestrate", conv_id=str(body.get("conv_id") or ""))
            out["task"] = o.start(task["id"])
        return out

    return r
