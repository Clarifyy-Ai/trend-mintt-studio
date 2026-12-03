"""First-run status, the user guide, and the logs folder."""

from __future__ import annotations

from fastapi import APIRouter, Body, HTTPException, Request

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


@router.get("/api/product/brain")
def product_brain(request: Request):
    from tmi.chat_brain import catalog, public_choice
    studio = request.app.state.studio
    choice = public_choice(studio.settings)
    choice["models"] = catalog()
    return choice


@router.post("/api/product/validate-key")
def product_validate_key(request: Request, body: dict = Body(...)):
    from tmi.chat_brain import KEY_FOR, validate_key
    from tmi.config import save_settings_values
    provider = str(body.get("provider") or "")
    model = str(body.get("model") or "")
    key = str(body.get("api_key") or "")
    studio = request.app.state.studio
    result = validate_key(provider, model, key, studio.transport)
    if not result.get("ok"):
        return result
    env_name = "TMI_OPENAI_MODEL" if provider == "openai" else "TMI_GEMINI_MODEL"
    path = studio.settings.env_file
    save_settings_values(path, {
        KEY_FOR[provider]: key,
        "TMI_CHAT_PROVIDER": provider,
        env_name: model,
        "TMI_PROVIDER_MODE": "live",
    }, studio.settings.vault)
    from tmi.config import load_settings
    studio.settings = load_settings(studio.settings.project_root, env_file=path, data_path=studio.settings.data_dir)
    studio.gate.settings = studio.settings
    result["saved"] = True
    result.pop("api_key", None)
    return result


@router.get("/api/connections")
def product_connections(request: Request):
    from tmi.connections import list_integrations
    return {"integrations": list_integrations(request.app.state.studio.settings)}


@router.post("/api/connections/{item_id}/test")
def product_connection_test(item_id: str, request: Request):
    from tmi.connections import check_integration
    studio = request.app.state.studio
    return check_integration(item_id, studio.settings, studio.transport)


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
