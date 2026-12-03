"""In-app "Check for updates" (local/network folder only, user-initiated)."""
from __future__ import annotations

from fastapi import APIRouter, Body, HTTPException

from tmi import updater

router = APIRouter(prefix="/api/update")


@router.get("")
def check_updates():
    return updater.check()


@router.post("/download")
def download_update():
    try:
        info = updater.check()
        return updater.download_release(info)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.post("/launch")
def launch_update(body: dict = Body(...)):
    try:
        return updater.launch(str(body.get("file", "")))
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
