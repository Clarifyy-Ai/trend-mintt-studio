"""First-run status, the user guide, and the logs folder."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from tmi import product

router = APIRouter()


def _db(request_app):
    return request_app.state.studio.db


@router.get("/api/product/status")
def product_status(request: Request):
    db = _db(request.app)
    status = product.read_status(db)
    from tmi.observability.logging import current_log_dir

    log_dir = current_log_dir()
    if log_dir is not None:
        status["log_dir"] = str(log_dir)
    return status


@router.post("/api/product/onboarding/complete")
def product_onboarding_complete(request: Request):
    return product.complete_onboarding(_db(request.app))


@router.post("/api/product/self-test")
def product_self_test(request: Request):
    return product.self_test(_db(request.app))


@router.get("/api/guide")
def product_guide():
    return {"markdown": product.guide_markdown()}


@router.post("/api/support/open-logs")
def product_open_logs(request: Request):
    from pathlib import Path

    from tmi.observability.logging import current_log_dir

    status = product.read_status(_db(request.app))
    folder = Path(current_log_dir() or status["log_dir"])
    try:
        opened = product.open_logs_folder(folder)
    except OSError as exc:
        raise HTTPException(400, f"Could not open the logs folder ({type(exc).__name__})") from None
    return {"path": opened}
