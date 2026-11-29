"""FastAPI router for the file library."""

from __future__ import annotations

from typing import Callable

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel

from .store import Library, LibraryError, default_library

MAX_UPLOAD_BYTES = 512 * 1024 * 1024


class ItemPatch(BaseModel):
    name: str | None = None
    folder: str | None = None
    tags: list[str] | None = None
    visibility: list[str] | None = None


def _multipart_available() -> bool:
    try:
        import python_multipart  # noqa: F401
        return True
    except ImportError:
        try:
            import multipart  # noqa: F401
            return True
        except ImportError:
            return False


def create_router(get_library: Callable[[], Library] = default_library, prefix: str = "/library") -> APIRouter:
    r = APIRouter(prefix=prefix, tags=["library"])

    @r.get("")
    def list_(folder: str | None = None, tag: str | None = None, mime: str | None = None,
              bot: str | None = None, recursive: bool = False, limit: int = 200):
        try:
            return get_library().list(folder=folder, tag=tag, mime_prefix=mime, bot=bot, recursive=recursive, limit=limit)
        except LibraryError as e:
            raise HTTPException(400, str(e))

    @r.get("/folders")
    def folders():
        return get_library().folders()

    @r.get("/search")
    def search(q: str, bot: str | None = None, limit: int = 50):
        return get_library().search(q, bot=bot, limit=limit)

    if _multipart_available():
        @r.post("")
        async def upload(file: UploadFile = File(...), folder: str = Form("/"), tags: str = Form("")):
            data = await file.read()
            if len(data) > MAX_UPLOAD_BYTES:
                raise HTTPException(413, "file too large")
            try:
                return get_library().add(file.filename or "upload.bin", data, folder=folder, mime=file.content_type,
                                         tags=[t for t in tags.split(",") if t.strip()])
            except LibraryError as e:
                raise HTTPException(400, str(e))

    @r.get("/{item_id}")
    def get(item_id: str):
        it = get_library().get(item_id)
        if not it:
            raise HTTPException(404, "not found")
        return {**it, "versions": get_library().versions(item_id)}

    @r.get("/{item_id}/content")
    def content(item_id: str, version: int | None = None):
        lib = get_library()
        it = lib.get(item_id)
        if not it:
            raise HTTPException(404, "not found")
        try:
            data = lib.read(item_id, version)
        except LibraryError as e:
            raise HTTPException(409 if "checksum" in str(e) else 404, str(e))
        safe = it["name"].replace('"', "")
        return Response(data, media_type=it["mime"], headers={"Content-Disposition": f'inline; filename="{safe}"'})

    @r.get("/{item_id}/thumbnail")
    def thumb(item_id: str):
        png = get_library().thumbnail(item_id)
        if not png:
            raise HTTPException(404, "no thumbnail")
        return Response(png, media_type="image/png")

    @r.patch("/{item_id}")
    def patch(item_id: str, body: ItemPatch):
        try:
            return get_library().update(item_id, **body.model_dump())
        except LibraryError as e:
            raise HTTPException(404 if "unknown" in str(e) else 400, str(e))

    @r.delete("/{item_id}")
    def delete(item_id: str, purge: bool = False):
        if not get_library().delete(item_id, purge=purge):
            raise HTTPException(404, "not found")
        return {"ok": True}

    return r
