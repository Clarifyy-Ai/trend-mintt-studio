"""Image generation tools (OpenAI Images API, Gemini image models).

Every paid HTTP call runs inside Gate.run_paid, which checks provider mode,
a granted spend approval and the budget before any socket is opened, and
records the spend in the ledger afterwards. Request shapes follow the vendor
docs as known at authoring time; they are not verified against the live APIs
by the test suite (tests use fake transports).
"""

from __future__ import annotations

import base64
import json
import os
import uuid
from datetime import datetime
from pathlib import Path

from tmi.errors import MissingCredential, ProviderError, ProviderModeError
from tmi.http_client import HttpResponse, decode_json, urllib_transport
from tmi.redact import redact

# ---- configurable constants (override via settings.models / env) -------------
OPENAI_IMAGE_MODEL_DEFAULT = "gpt-image-2.5-flare"
OPENAI_IMAGE_MODEL_ENV = "TMI_OPENAI_IMAGE_MODEL"
OPENAI_GENERATE_URL = "https://api.openai.com/v1/images/generations"
OPENAI_EDIT_URL = "https://api.openai.com/v1/images/edits"
GEMINI_IMAGE_MODEL_ENV = "TMI_GEMINI_IMAGE_MODEL"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
OPENAI_SIZES = ("1024x1024", "1536x1024", "1024x1536", "auto")
# Local safety caps per image (not invoices). Overridable via TMI_ESTIMATE_<NAME>_USD.
ESTIMATE_DEFAULTS = {"openai_image": 0.07, "gemini_image": 0.08}
MAX_N = 4
MAX_REFERENCE_BYTES = 25 * 1024 * 1024
IMAGE_INPUT_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}


def _gemini_default_model() -> str:
    try:
        from tmi.catalog import PROVIDERS
        return PROVIDERS["gemini_image"]["model"]
    except Exception:  # pragma: no cover - catalog always present in app
        return "gemini-2.5-flash-image"


# ---- shared helpers (also used by video_gen) ----------------------------------
def require_live(settings) -> None:
    if settings.provider_mode != "live":
        raise ProviderModeError(f"Provider mode is '{settings.provider_mode}'. No request was sent.")


def require_key(settings, name: str) -> str:
    value = settings.key(name)
    if not value:
        raise MissingCredential(f"{name} is empty. No request was sent.")
    return value


def fail_on_http_error(settings, response: HttpResponse, label: str) -> None:
    if response.status < 400:
        return
    if label.startswith("OpenAI image"):
        try:
            error = json.loads(response.body or b"{}").get("error") or {}
        except (ValueError, TypeError):
            error = {}
        if error.get("param") == "model" or (error.get("code") == "invalid_value" and "model" in str(error.get("message", "")).lower()):
            raise ProviderError("OpenAI image model is unavailable. Open Settings > Providers, check image models, and choose a listed model. No image was saved.")
        if response.status == 429 and error.get("code") == "credit_balance_exhausted":
            raise ProviderError("OpenAI API credits are unavailable. Check the account billing balance. No image was saved.")
    snippet = (response.body or b"")[:400].decode("utf-8", errors="replace")
    raise ProviderError(redact(f"{label} HTTP {response.status}: {snippet}", settings.secret_values()))


def setting_value(settings, name: str, env_name: str, default: str) -> str:
    value = (getattr(settings, "models", {}) or {}).get(name) or os.environ.get(env_name) or default
    return str(value).strip() or default


def _openai_image_model(settings) -> str:
    model = setting_value(settings, "openai_image", OPENAI_IMAGE_MODEL_ENV, OPENAI_IMAGE_MODEL_DEFAULT)
    if model == "gpt-image-1":
        raise ProviderError("gpt-image-1 was retired. Open Settings > Providers and choose a listed image model. No paid request was sent.")
    return model


def estimate(settings, name: str, default: float) -> float:
    value = (getattr(settings, "estimates", {}) or {}).get(name)
    if value is not None:
        return float(value)
    raw = os.environ.get(f"TMI_ESTIMATE_{name.upper()}_USD")
    try:
        return float(raw) if raw else float(default)
    except ValueError:
        return float(default)


def media_dir(settings, kind: str) -> Path:
    folder = Path(settings.data_dir) / "media" / kind / datetime.now().strftime("%Y-%m-%d")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def new_stem(prefix: str) -> str:
    return f"{prefix}_{datetime.now().strftime('%H%M%S')}_{uuid.uuid4().hex[:6]}"


def write_metadata(path: Path, meta: dict) -> Path:
    meta_path = path.with_suffix(".json")
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return meta_path


def ctx_parts(ctx):
    """Accept a context object or dict exposing settings, gate (or db) and optional transport."""
    get = (lambda k: ctx.get(k)) if isinstance(ctx, dict) else (lambda k: getattr(ctx, k, None))
    settings = get("settings")
    gate = get("gate")
    if gate is None and get("db") is not None:
        from tmi.gate import Gate
        gate = Gate(settings, get("db"))
    return settings, gate, get("transport") or urllib_transport


def encode_multipart(fields: list[tuple[str, str]], files: list[tuple[str, str, bytes, str]]) -> tuple[bytes, str]:
    boundary = "tmi" + uuid.uuid4().hex
    out = bytearray()
    for name, value in fields:
        out += f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
    for field, filename, data, ctype in files:
        out += (f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; filename="{filename}"\r\n'
                f"Content-Type: {ctype}\r\n\r\n").encode()
        out += data + b"\r\n"
    out += f"--{boundary}--\r\n".encode()
    return bytes(out), f"multipart/form-data; boundary={boundary}"


def mime_for(path: Path) -> str:
    return {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}.get(path.suffix.lower(), "image/png")


def validate_reference_image(settings, raw_path: str, allowed_paths=None) -> Path:
    """Limit paid image uploads to registered local media or trusted attachments."""
    path = Path(raw_path).resolve()
    root = Path(settings.data_dir).resolve()
    allowed = {Path(item).resolve() for item in (allowed_paths or [])}
    if path.suffix.lower() not in IMAGE_INPUT_SUFFIXES:
        raise ValueError("Unsupported reference image type")
    if not (path.is_relative_to(root) or path in allowed):
        raise ValueError("Reference image is outside the registered data or attachment paths")
    if not path.is_file():
        raise ValueError(f"reference image not found: {path.name}")
    if path.stat().st_size > MAX_REFERENCE_BYTES:
        raise ValueError("Reference image exceeds the 25 MB upload limit")
    return path


def _context_allowed(ctx):
    return ctx.get("allowed_paths") if isinstance(ctx, dict) else getattr(ctx, "allowed_paths", None)


# ---- core -----------------------------------------------------------------------
def estimate_cost(settings, provider: str, n: int = 1) -> float:
    name = "openai_image" if provider == "openai" else "gemini_image"
    return round(estimate(settings, name, ESTIMATE_DEFAULTS[name]) * max(1, int(n)), 6)


def _save_images(settings, blobs: list[bytes], meta: dict) -> dict:
    if not blobs:
        raise ProviderError(f"{meta['provider']} returned no image data. No file was invented.")
    folder = media_dir(settings, "images")
    stem = new_stem(meta["provider"])
    paths, metas = [], []
    for i, blob in enumerate(blobs):
        path = folder / f"{stem}_{i + 1}.png"
        path.write_bytes(blob)
        record = dict(meta, path=str(path), index=i, bytes=len(blob), created=datetime.now().isoformat(timespec="seconds"))
        metas.append(str(write_metadata(path, record)))
        paths.append(str(path))
    return {"paths": paths, "metadata_paths": metas, **meta}


def generate(settings, gate, transport=None, *, prompt: str, size: str = "1024x1024", n: int = 1,
             provider: str = "openai", reference_image: str | None = None, approval_id: str = "",
             episode_id: str = "", allowed_paths=None) -> dict:
    transport = transport or urllib_transport
    if not prompt or not prompt.strip():
        raise ValueError("prompt is empty")
    n = int(n)
    if n < 1 or n > MAX_N:
        raise ValueError(f"n must be 1..{MAX_N}")
    provider = (provider or "openai").lower()
    if provider == "openai" and reference_image:
        return edit(settings, gate, transport, image_path=reference_image, prompt=prompt, size=size, n=n,
                    approval_id=approval_id, episode_id=episode_id, allowed_paths=allowed_paths)
    if provider == "openai":
        return _openai_generate(settings, gate, transport, prompt, size, n, approval_id, episode_id)
    if provider == "gemini":
        return _gemini_generate(settings, gate, transport, prompt, n, reference_image, approval_id,
                                episode_id, allowed_paths)
    raise ValueError("provider must be 'openai' or 'gemini'")


def _openai_generate(settings, gate, transport, prompt, size, n, approval_id, episode_id):
    require_live(settings)
    require_key(settings, "OPENAI_API_KEY")
    if size not in OPENAI_SIZES:
        raise ValueError(f"size must be one of {OPENAI_SIZES}")
    model = _openai_image_model(settings)
    body = {"model": model, "prompt": prompt, "size": size, "n": n}
    cost = estimate_cost(settings, "openai", n)

    def call():
        headers = {"Authorization": "Bearer " + settings.key("OPENAI_API_KEY"), "Content-Type": "application/json"}
        response = transport("POST", OPENAI_GENERATE_URL, headers, json.dumps(body).encode(), 300)
        fail_on_http_error(settings, response, "OpenAI image")
        data = decode_json(response)
        blobs = [base64.b64decode(item["b64_json"]) for item in data.get("data") or [] if item.get("b64_json")]
        meta = {"provider": "openai", "operation": "generate", "model": model, "prompt": prompt, "size": size,
                "n": n, "estimated_usd": cost, "usage": data.get("usage") or {}}
        result = _save_images(settings, blobs, meta)
        result["actual_usd"] = None
        return result

    return gate.run_paid(provider="openai", operation="image_generate", estimate_usd=cost,
                         approval_id=approval_id, episode_id=episode_id, call=call)


def _gemini_generate(settings, gate, transport, prompt, n, reference_image, approval_id, episode_id, allowed_paths):
    require_live(settings)
    require_key(settings, "GEMINI_API_KEY")
    model = setting_value(settings, "gemini_image", GEMINI_IMAGE_MODEL_ENV, _gemini_default_model())
    parts: list[dict] = [{"text": prompt}]
    if reference_image:
        ref = validate_reference_image(settings, reference_image, allowed_paths)
        parts.append({"inlineData": {"mimeType": mime_for(ref), "data": base64.b64encode(ref.read_bytes()).decode()}})
    body = {"contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"responseModalities": ["TEXT", "IMAGE"], "candidateCount": n}}
    cost = estimate_cost(settings, "gemini", n)
    url = GEMINI_URL.format(model=model)

    def call():
        headers = {"x-goog-api-key": settings.key("GEMINI_API_KEY"), "Content-Type": "application/json"}
        response = transport("POST", url, headers, json.dumps(body).encode(), 300)
        fail_on_http_error(settings, response, "Gemini image")
        data = decode_json(response)
        blobs = []
        for candidate in data.get("candidates") or []:
            for part in (candidate.get("content") or {}).get("parts") or []:
                inline = part.get("inlineData") or part.get("inline_data") or {}
                if inline.get("data"):
                    blobs.append(base64.b64decode(inline["data"]))
        meta = {"provider": "gemini", "operation": "generate", "model": model, "prompt": prompt, "n": n,
                "reference_image": reference_image, "estimated_usd": cost}
        result = _save_images(settings, blobs, meta)
        result["actual_usd"] = None
        return result

    return gate.run_paid(provider="gemini", operation="image_generate", estimate_usd=cost,
                         approval_id=approval_id, episode_id=episode_id, call=call)


def edit(settings, gate, transport=None, *, image_path: str, prompt: str, size: str = "1024x1024", n: int = 1,
         approval_id: str = "", episode_id: str = "", allowed_paths=None) -> dict:
    """Edit an existing image with the OpenAI Images edits endpoint (multipart)."""
    transport = transport or urllib_transport
    require_live(settings)
    require_key(settings, "OPENAI_API_KEY")
    src = validate_reference_image(settings, image_path, allowed_paths)
    if size not in OPENAI_SIZES:
        raise ValueError(f"size must be one of {OPENAI_SIZES}")
    model = _openai_image_model(settings)
    cost = estimate_cost(settings, "openai", n)
    payload, content_type = encode_multipart(
        [("model", model), ("prompt", prompt), ("size", size), ("n", str(int(n)))],
        [("image[]", src.name, src.read_bytes(), mime_for(src))],
    )

    def call():
        headers = {"Authorization": "Bearer " + settings.key("OPENAI_API_KEY"), "Content-Type": content_type}
        response = transport("POST", OPENAI_EDIT_URL, headers, payload, 300)
        fail_on_http_error(settings, response, "OpenAI image edit")
        data = decode_json(response)
        blobs = [base64.b64decode(item["b64_json"]) for item in data.get("data") or [] if item.get("b64_json")]
        meta = {"provider": "openai", "operation": "edit", "model": model, "prompt": prompt, "size": size,
                "n": int(n), "source_image": str(src), "estimated_usd": cost, "usage": data.get("usage") or {}}
        result = _save_images(settings, blobs, meta)
        result["actual_usd"] = None
        return result

    return gate.run_paid(provider="openai", operation="image_edit", estimate_usd=cost,
                         approval_id=approval_id, episode_id=episode_id, call=call)


# ---- tool registry --------------------------------------------------------------
def _handle_generate(ctx, args: dict) -> dict:
    settings, gate, transport = ctx_parts(ctx)
    return generate(settings, gate, transport, prompt=args["prompt"], size=args.get("size", "1024x1024"),
                    n=args.get("n", 1), provider=args.get("provider", "openai"),
                    reference_image=args.get("reference_image"), approval_id=args.get("approval_id", ""),
                    episode_id=args.get("episode_id", ""), allowed_paths=_context_allowed(ctx))


def _handle_edit(ctx, args: dict) -> dict:
    settings, gate, transport = ctx_parts(ctx)
    return edit(settings, gate, transport, image_path=args["image_path"], prompt=args["prompt"],
                size=args.get("size", "1024x1024"), n=args.get("n", 1),
                approval_id=args.get("approval_id", ""), episode_id=args.get("episode_id", ""),
                allowed_paths=_context_allowed(ctx))


def _handle_estimate(ctx, args: dict) -> dict:
    settings, _, _ = ctx_parts(ctx)
    provider = args.get("provider", "openai")
    return {"provider": provider, "n": args.get("n", 1), "estimated_usd": estimate_cost(settings, provider, args.get("n", 1)),
            "note": "Local safety estimate, not a vendor invoice. Request a spend approval for this amount."}


_APPROVAL = {"type": "string", "description": "Granted spend approval id covering the estimate."}

TOOLS = [
    {
        "name": "image_generate",
        "description": "Generate images (paid; needs a granted spend approval). Saves PNG + metadata JSON under data/media/images/<date>/.",
        "parameters": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string"},
                "size": {"type": "string", "enum": list(OPENAI_SIZES), "default": "1024x1024"},
                "n": {"type": "integer", "minimum": 1, "maximum": MAX_N, "default": 1},
                "provider": {"type": "string", "enum": ["openai", "gemini"], "default": "openai"},
                "reference_image": {"type": "string", "description": "Optional local image path used as reference."},
                "approval_id": _APPROVAL,
                "episode_id": {"type": "string"},
            },
            "required": ["prompt", "approval_id"],
        },
        "handler": _handle_generate,
    },
    {
        "name": "image_edit",
        "description": "Edit a local image with a text prompt via OpenAI (paid; needs a granted spend approval).",
        "parameters": {
            "type": "object",
            "properties": {
                "image_path": {"type": "string"},
                "prompt": {"type": "string"},
                "size": {"type": "string", "enum": list(OPENAI_SIZES), "default": "1024x1024"},
                "n": {"type": "integer", "minimum": 1, "maximum": MAX_N, "default": 1},
                "approval_id": _APPROVAL,
                "episode_id": {"type": "string"},
            },
            "required": ["image_path", "prompt", "approval_id"],
        },
        "handler": _handle_edit,
    },
    {
        "name": "image_estimate_cost",
        "description": "Free: return the local USD safety estimate for an image request (use before requesting approval).",
        "parameters": {
            "type": "object",
            "properties": {
                "provider": {"type": "string", "enum": ["openai", "gemini"], "default": "openai"},
                "n": {"type": "integer", "minimum": 1, "maximum": MAX_N, "default": 1},
            },
        },
        "handler": _handle_estimate,
    },
]
