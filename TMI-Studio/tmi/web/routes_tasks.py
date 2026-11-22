"""Task record endpoints: GET /api/tasks, GET /api/tasks/{id} (read-only, redacted at write time)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

router = APIRouter()


def _store(request: Request):
    from tmi import task_records

    studio = request.app.state.studio
    return task_records.store_for(studio.settings.data_dir)


@router.get("/api/tasks")
def list_tasks(request: Request, limit: int = 50):
    return {"tasks": _store(request).list(max(1, min(int(limit), 500)))}


@router.get("/api/tasks/{task_id}")
def get_task(task_id: str, request: Request):
    rec = _store(request).get(task_id)
    if rec is None:
        raise HTTPException(404, "Unknown task")
    return rec
