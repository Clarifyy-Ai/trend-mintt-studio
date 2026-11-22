"""Connection diagnostics API (cheap read-only checks; no secret values, no paid calls)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from tmi import diagnostics

router = APIRouter(prefix="/api/diagnostics")


def _studio(request: Request):
    return request.app.state.studio


@router.get("")
async def get_report(request: Request):
    runtimes = getattr(request.app.state, "diagnostics_runtimes", None)  # tests inject
    return await run_in_threadpool(diagnostics.report, _studio(request).settings, request.url.port, runtimes)


@router.post("/provider/{pid}/test")
async def test_provider(pid: str, request: Request):
    studio = _studio(request)
    try:
        return await run_in_threadpool(diagnostics.test_provider, studio.settings, pid,
                                       getattr(studio, "transport", None))
    except ValueError as e:
        raise HTTPException(404, str(e)) from None


@router.post("/connector/{name}/test")
async def test_connector(name: str, request: Request):
    factory = getattr(request.app.state, "diagnostics_mcp_factory", None)  # tests inject
    try:
        return await run_in_threadpool(diagnostics.test_connector, _studio(request).settings, name, factory)
    except ValueError as e:
        raise HTTPException(404, str(e)) from None
