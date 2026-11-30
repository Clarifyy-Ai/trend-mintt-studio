"""Document intelligence + deliverables endpoints (free, local).

POST /api/documents/upload                      multipart file -> stored under data/documents/uploads + analysis
POST /api/documents/analyze                     {upload_id | deliverable_id | path, full?} -> analysis
POST /api/documents/compare                     {a, b, key_column?} (each an upload_id/deliverable id/path)
POST /api/documents/create                      {format, name, spec} -> validated, versioned deliverable
POST /api/documents/convert                     {source, to, name?} -> new deliverable
GET  /api/documents/deliverables                list deliverables (sidecar records)
GET  /api/documents/deliverables/{id}/download  file download (id resolved inside the store only)

All routes sit under /api, so the server's local-session middleware (cookie or Bearer) guards them.
"""

from __future__ import annotations

import re
import uuid
from pathlib import Path

from fastapi import APIRouter, Body, File, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse

from tmi.documents import compare, convert, creators, readers
from tmi.documents.common import (MAX_READ_BYTES, DocumentError, deliverable_path, list_deliverables,
                                  resolve_input, uploads_root)

_UPLOAD_ID = re.compile(r"^[0-9a-f]{16}$")
_MEDIA = {"pdf": "application/pdf", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
          "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
          "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
          "md": "text/markdown; charset=utf-8", "csv": "text/csv; charset=utf-8", "json": "application/json",
          "txt": "text/plain; charset=utf-8"}


def _safe_name(name: str) -> str:
    base = Path(name or "file").name
    stem = re.sub(r"[^A-Za-z0-9._ -]+", "_", Path(base).stem).strip(" .")[:80] or "file"
    suffix = re.sub(r"[^A-Za-z0-9.]+", "", Path(base).suffix)[:10].lower()
    return stem + suffix


def build_router(app, studio) -> APIRouter:
    router = APIRouter()
    ctx = {"settings": studio.settings}

    def _upload_path(upload_id: str) -> Path:
        if not _UPLOAD_ID.match(upload_id or ""):
            raise HTTPException(400, "Invalid upload id")
        matches = list(uploads_root(ctx).glob(f"{upload_id}_*"))
        if len(matches) != 1:
            raise HTTPException(404, "Upload not found")
        return matches[0]

    def _resolve(ref) -> Path:
        if isinstance(ref, dict):
            if ref.get("upload_id"):
                return _upload_path(str(ref["upload_id"]))
            if ref.get("deliverable_id"):
                return deliverable_path(ctx, str(ref["deliverable_id"]))[0]
            ref = ref.get("path")
        ref = str(ref or "")
        if _UPLOAD_ID.match(ref):
            return _upload_path(ref)
        if "__v" in ref and "/" not in ref and "\\" not in ref:
            return deliverable_path(ctx, ref)[0]
        return resolve_input(ctx, ref)

    def _guard(fn, *args):
        try:
            return fn(*args)
        except DocumentError as exc:
            raise HTTPException(400, str(exc)) from None

    @router.post("/api/documents/upload")
    async def upload(file: UploadFile = File(...)):
        upload_id = uuid.uuid4().hex[:16]
        target = uploads_root(ctx) / f"{upload_id}_{_safe_name(file.filename)}"
        written = 0
        try:
            with open(target, "wb") as out:
                while chunk := await file.read(1 << 20):
                    written += len(chunk)
                    if written > MAX_READ_BYTES:
                        raise HTTPException(413, f"File exceeds the {MAX_READ_BYTES / 1e6:.0f} MB limit")
                    out.write(chunk)
        except HTTPException:
            target.unlink(missing_ok=True)
            raise
        if written == 0:
            target.unlink(missing_ok=True)
            raise HTTPException(400, "Empty file")
        try:
            analysis = await run_in_threadpool(readers.read_document, target)
        except DocumentError as exc:
            return {"upload_id": upload_id, "name": target.name.split("_", 1)[1], "size": written,
                    "analysis": None, "error": str(exc)}
        return {"upload_id": upload_id, "name": target.name.split("_", 1)[1], "size": written,
                "analysis": readers.summarize(analysis)}

    @router.post("/api/documents/analyze")
    def analyze(body: dict = Body(...)):
        path = _guard(_resolve, body)
        result = _guard(readers.read_document, path)
        return result if body.get("full") else readers.summarize(result, int(body.get("max_chars") or 20_000))

    @router.post("/api/documents/compare")
    def compare_docs(body: dict = Body(...)):
        a = _guard(readers.read_document, _guard(_resolve, body.get("a")))
        b = _guard(readers.read_document, _guard(_resolve, body.get("b")))
        key = body.get("key_column")
        return compare.compare_results(a, b, int(key) if key is not None else None)

    @router.post("/api/documents/create")
    def create(body: dict = Body(...)):
        spec = body.get("spec")
        if not isinstance(spec, dict):
            raise HTTPException(400, "spec must be an object")
        rec = _guard(creators.create, ctx, str(body.get("format") or ""), str(body.get("name") or ""), spec)
        rec.pop("path", None)
        rec["download_url"] = f"/api/documents/deliverables/{rec['id']}/download"
        return rec

    @router.post("/api/documents/convert")
    def convert_doc(body: dict = Body(...)):
        source = _guard(_resolve, body.get("source"))
        rec = _guard(convert.convert, ctx, source, str(body.get("to") or ""), str(body.get("name") or ""))
        rec.pop("path", None)
        rec["download_url"] = f"/api/documents/deliverables/{rec['id']}/download"
        return rec

    @router.get("/api/documents/deliverables")
    def deliverables():
        items = list_deliverables(ctx)
        for rec in items:
            rec["download_url"] = f"/api/documents/deliverables/{rec['id']}/download"
        return {"deliverables": items}

    @router.get("/api/documents/deliverables/{deliverable_id}/download")
    def download(deliverable_id: str):
        try:
            path, rec = deliverable_path(ctx, deliverable_id)
        except DocumentError as exc:
            raise HTTPException(404, str(exc)) from None
        return FileResponse(path, filename=rec.get("file") or path.name,
                            media_type=_MEDIA.get(path.suffix.lstrip(".").lower(), "application/octet-stream"))

    return router
