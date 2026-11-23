"""Timeline editor endpoints (inherit the local-session guard from server.py)."""

from __future__ import annotations

import tempfile
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, Request, UploadFile

from tmi import timeline_editor as tl

router = APIRouter()
JOB_KIND = "timeline_render"
MAX_UPLOAD = 2 * 1024 ** 3


def _studio(request: Request):
    return request.app.state.studio


def _data(request: Request) -> Path:
    return Path(_studio(request).settings.data_dir)


def _guard(fn, *args):
    try:
        return fn(*args)
    except KeyError:
        raise HTTPException(404, "Unknown timeline") from None
    except tl.TimelineError as exc:
        raise HTTPException(400, str(exc)) from None


def _ensure_handler(studio) -> None:
    if JOB_KIND in studio.jobs.handlers:
        return

    def handler(payload: dict) -> dict:
        return tl.render(Path(studio.settings.data_dir), payload["timeline_id"],
                         progress=lambda d, t, m: studio.jobs.report_progress(d, t, m))

    studio.jobs.register(JOB_KIND, handler)


@router.get("/api/timelines")
def list_timelines(request: Request):
    return {"timelines": tl.list_timelines(_data(request)), "luts": tl.luts(),
            "presets": list(tl.OUTPUT_PRESETS), "transitions": list(tl.effects.TRANSITIONS),
            "text_styles": list(tl.effects.TEXT_STYLES),
            "grades": list(getattr(tl.effects, "GRADE_PRESETS", {}))}


@router.post("/api/timelines")
async def create_timeline(request: Request):
    body = await _json(request)
    return tl.create(_data(request), str(body.get("name") or ""))


@router.get("/api/timelines/{tid}")
def get_timeline(tid: str, request: Request):
    doc = _guard(tl.load, _data(request), tid)
    return {**tl.view(doc), "renders": tl.renders(_data(request), tid)}


@router.delete("/api/timelines/{tid}")
def delete_timeline(tid: str, request: Request):
    _guard(tl.delete, _data(request), tid)
    return {"ok": True}


@router.post("/api/timelines/{tid}/ops")
async def timeline_op(tid: str, request: Request):
    body = await _json(request)
    return _guard(tl.mutate, _data(request), tid, body)


@router.post("/api/timelines/{tid}/undo")
def undo(tid: str, request: Request):
    return _guard(tl.mutate, _data(request), tid, {"op": "undo"})


@router.post("/api/timelines/{tid}/redo")
def redo(tid: str, request: Request):
    return _guard(tl.mutate, _data(request), tid, {"op": "redo"})


@router.post("/api/timelines/{tid}/render")
def render(tid: str, request: Request):
    studio = _studio(request)
    doc = _guard(tl.load, _data(request), tid)
    if not doc["state"]["clips"]:
        raise HTTPException(400, "Add at least one clip before rendering")
    _ensure_handler(studio)
    job_id = studio.jobs.enqueue(JOB_KIND, {"timeline_id": tid}, lane="production")
    return {"job_id": job_id}


def _job_view(row: dict) -> dict:
    keys = ("id", "status", "progress_done", "progress_total", "progress_message", "error", "result")
    out = {k: row.get(k) for k in keys}
    if isinstance(out["result"], str):
        import json
        try:
            out["result"] = json.loads(out["result"])
        except ValueError:
            pass
    return out


@router.get("/api/timeline-jobs/{job_id}")
def job_status(job_id: str, request: Request):
    row = _studio(request).db.get_job(job_id)
    if not row or row.get("kind") != JOB_KIND:
        raise HTTPException(404, "Unknown job")
    return _job_view(row)


@router.post("/api/timeline-jobs/{job_id}/cancel")
def job_cancel(job_id: str, request: Request):
    studio = _studio(request)
    row = studio.db.get_job(job_id)
    if not row or row.get("kind") != JOB_KIND:
        raise HTTPException(404, "Unknown job")
    return _job_view(studio.jobs.cancel(job_id))


@router.post("/api/timeline-media")
async def upload(request: Request, file: UploadFile = File(...)):
    """Import a file through the Input Center so it lands inside the data dir."""
    from tmi import input_manager

    name = Path(file.filename or "upload").name
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / name
        size = 0
        with path.open("wb") as fh:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD:
                    raise HTTPException(413, "File too large")
                fh.write(chunk)
        try:
            rec = input_manager.import_input(_studio(request), path)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
    stored = Path(rec["path"]).resolve()
    rel = stored.relative_to(_data(request).resolve()).as_posix()
    return {"path": rel, "name": name, "url": f"/media/{rel}"}


async def _json(request: Request) -> dict:
    try:
        body = await request.json()
    except ValueError:
        body = {}
    if not isinstance(body, dict):
        raise HTTPException(400, "JSON object expected")
    return body
