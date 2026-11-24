"""Image understanding: ask a question about local images.

Cloud first (OpenAI chat with image_url data URIs, or Gemini inline_data),
each paid call inside Gate.run_paid. On missing key / 401 / 403 / 429 / 5xx /
timeout / network error it falls back to a local Ollama vision model ($0,
Gate.run_free) with a notice, using the same rules as providers.llm_text.
Images are restricted to the data dir or explicitly allowed attachment paths,
capped at MAX_IMAGES, and downscaled with Pillow before upload.
"""

from __future__ import annotations

import base64
import io
import json
import os
from pathlib import Path

from tmi import providers as P
from tmi.errors import ProviderError
from tmi.http_client import decode_json, urllib_transport
from tmi.tools.image_gen import ctx_parts, estimate, fail_on_http_error, require_key, require_live, setting_value

OPENAI_VISION_MODEL_DEFAULT = "gpt-4.1-mini"
OPENAI_VISION_MODEL_ENV = "TMI_OPENAI_VISION_MODEL"
GEMINI_VISION_MODEL_DEFAULT = "gemini-2.5-flash"
GEMINI_VISION_MODEL_ENV = "TMI_GEMINI_VISION_MODEL"
OLLAMA_VISION_MODEL_ENV = "TMI_OLLAMA_VISION_MODEL"
OLLAMA_VISION_CANDIDATES = ("llava", "qwen2.5vl")
OPENAI_URL = "https://api.openai.com/v1/chat/completions"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
MAX_IMAGES = 5
MAX_SIDE = 1568
JPEG_QUALITY = 85
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
ESTIMATE_DEFAULTS = {"openai_vision": 0.02, "gemini_vision": 0.01}  # per image, local safety cap
OCR_PROMPT = ("Extract all text visible in this image exactly as written, preserving line breaks and reading "
              "order. Output only the extracted text; if there is none, output nothing.")


class VisionError(ValueError):
    pass


# ---- input validation / preparation -----------------------------------------------
def _within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def validate_paths(settings, image_paths, allowed_paths=None) -> list[Path]:
    """Resolve and check: 1..MAX_IMAGES existing image files under data_dir or explicitly allowed."""
    if isinstance(image_paths, (str, Path)):
        image_paths = [image_paths]
    paths = list(image_paths or [])
    if not paths:
        raise VisionError("No images given.")
    if len(paths) > MAX_IMAGES:
        raise VisionError(f"At most {MAX_IMAGES} images per request (got {len(paths)}).")
    data_root = Path(settings.data_dir).resolve()
    allowed = {Path(p).resolve() for p in (allowed_paths or [])}
    out = []
    for raw in paths:
        path = Path(raw).resolve()
        if path.suffix.lower() not in IMAGE_SUFFIXES:
            raise VisionError(f"Not an image file: {path.name}")
        if not (path in allowed or _within(path, data_root)):
            raise VisionError(f"Image is outside the allowed folders: {path}")
        if not path.is_file():
            raise VisionError(f"Image not found: {path}")
        out.append(path)
    return out


def prepare_image(path: Path) -> tuple[bytes, str]:
    """Return (bytes, mime). Images larger than MAX_SIDE are resized and re-encoded as JPEG q85."""
    from PIL import Image

    with Image.open(path) as img:
        img.load()
        if max(img.size) <= MAX_SIDE:
            mime = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp", "GIF": "image/gif"}.get(img.format)
            if mime:
                return path.read_bytes(), mime
        img.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=JPEG_QUALITY)
        return buf.getvalue(), "image/jpeg"


def estimate_cost(settings, provider: str, n_images: int = 1) -> float:
    name = "gemini_vision" if provider == "gemini" else "openai_vision"
    return round(estimate(settings, name, ESTIMATE_DEFAULTS[name]) * max(1, int(n_images)), 6)


# ---- providers -------------------------------------------------------------------------
def _openai(settings, gate, transport, images, question, model, approval_id, episode_id):
    require_live(settings)
    require_key(settings, "OPENAI_API_KEY")
    model = model or setting_value(settings, "openai_vision", OPENAI_VISION_MODEL_ENV, OPENAI_VISION_MODEL_DEFAULT)
    content = [{"type": "text", "text": question}]
    for data, mime in images:
        content.append({"type": "image_url",
                        "image_url": {"url": f"data:{mime};base64,{base64.b64encode(data).decode()}"}})
    body = {"model": model, "messages": [{"role": "user", "content": content}]}
    cost = estimate_cost(settings, "openai", len(images))

    def call():
        headers = {"Authorization": "Bearer " + settings.key("OPENAI_API_KEY"), "Content-Type": "application/json"}
        response = transport("POST", OPENAI_URL, headers, json.dumps(body).encode(), 120)
        fail_on_http_error(settings, response, "OpenAI vision")
        data = decode_json(response)
        try:
            text = data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError):
            raise ProviderError("OpenAI vision returned no answer.")
        return {"text": text, "provider": "openai", "model": model, "usage": data.get("usage") or {},
                "estimated_usd": cost, "actual_usd": None}

    return gate.run_paid(provider="openai", operation="vision_analyze", estimate_usd=cost,
                         approval_id=approval_id, episode_id=episode_id, call=call)


def _gemini(settings, gate, transport, images, question, model, approval_id, episode_id):
    require_live(settings)
    require_key(settings, "GEMINI_API_KEY")
    model = model or setting_value(settings, "gemini_vision", GEMINI_VISION_MODEL_ENV, GEMINI_VISION_MODEL_DEFAULT)
    parts: list[dict] = [{"text": question}]
    for data, mime in images:
        parts.append({"inline_data": {"mime_type": mime, "data": base64.b64encode(data).decode()}})
    body = {"contents": [{"role": "user", "parts": parts}]}
    cost = estimate_cost(settings, "gemini", len(images))

    def call():
        headers = {"x-goog-api-key": settings.key("GEMINI_API_KEY"), "Content-Type": "application/json"}
        response = transport("POST", GEMINI_URL.format(model=model), headers, json.dumps(body).encode(), 120)
        fail_on_http_error(settings, response, "Gemini vision")
        data = decode_json(response)
        texts = [p.get("text", "") for c in data.get("candidates") or []
                 for p in (c.get("content") or {}).get("parts") or [] if isinstance(p, dict)]
        if not texts:
            raise ProviderError("Gemini vision returned no answer.")
        return {"text": "".join(texts), "provider": "gemini", "model": model,
                "usage": data.get("usageMetadata") or {}, "estimated_usd": cost, "actual_usd": None}

    return gate.run_paid(provider="gemini", operation="vision_analyze", estimate_usd=cost,
                         approval_id=approval_id, episode_id=episode_id, call=call)


def ollama_vision_model(settings, transport=None) -> str:
    """Configured or first installed candidate vision model per /api/tags; raises if none installed."""
    try:
        info = P.ollama_list_model_info(settings, transport)
    except Exception as exc:  # noqa: BLE001
        raise ProviderError(f"Ollama is not reachable ({type(exc).__name__}); no local vision model.") from exc
    installed = [i["name"] for i in info]
    wanted = (getattr(settings, "models", {}) or {}).get("ollama_vision") or os.environ.get(OLLAMA_VISION_MODEL_ENV)
    if wanted:
        for name in installed:
            if name == wanted or name == wanted + ":latest" or (":" not in wanted and name.startswith(wanted + ":")):
                return name
        raise ProviderError(f"No Ollama vision model installed (looked for {wanted}). "
                            f"Install one, e.g. `ollama pull {wanted}`.")
    # Prefer what Ollama itself reports ("capabilities" in /api/tags, else /api/show); name match only when unreported.
    caps = {}
    for item in info:
        caps[item["name"]] = item["capabilities"] if item["capabilities"] is not None             else P.ollama_model_capabilities(settings, item["name"], transport)
    for name in installed:
        if caps.get(name) is not None and "vision" in caps[name]:
            return name
    for cand in OLLAMA_VISION_CANDIDATES:
        for name in installed:
            if caps.get(name) is None and (name == cand or name == cand + ":latest" or name.startswith(cand + ":")):
                return name
    raise ProviderError(f"No Ollama vision model installed (looked for a model with the 'vision' capability or "
                        f"{', '.join(OLLAMA_VISION_CANDIDATES)}). Install one, e.g. `ollama pull llava`.")


def _ollama(settings, gate, transport, images, question, episode_id):
    model = ollama_vision_model(settings, transport)
    messages = [{"role": "user", "content": question,
                 "images": [base64.b64encode(data).decode() for data, _ in images]}]
    result = P.ollama_chat(settings, transport, messages=messages, model=model, gate=gate,
                           episode_id=episode_id, operation="vision_analyze")
    return {"text": result["text"], "provider": P.OLLAMA, "model": result.get("model", model),
            "usage": result.get("usage") or {}, "estimated_usd": 0.0, "actual_usd": 0.0}


# ---- public API -----------------------------------------------------------------------------
def analyze_image(settings, gate, transport=None, *, image_paths, question: str, provider: str = "auto",
                  model: str = "", approval_id: str = "", episode_id: str = "", allowed_paths=None) -> dict:
    """Answer `question` about up to 5 local images. Returns {text, provider, model, fallback_notice, images, ...}."""
    transport = transport or urllib_transport
    if not question or not str(question).strip():
        raise VisionError("question is empty")
    provider = (provider or "auto").lower()
    if provider not in ("auto", "openai", "gemini", P.OLLAMA):
        raise VisionError("provider must be auto, openai, gemini or ollama")
    paths = validate_paths(settings, image_paths, allowed_paths)
    images = [prepare_image(p) for p in paths]
    if provider == "auto":
        provider = "gemini" if (P.cloud_key_set(settings, "gemini") and not P.cloud_key_set(settings, "openai")) \
            else "openai"
    notice = ""
    if provider != P.OLLAMA and not (P.fallback_enabled(settings) and not P.cloud_key_set(settings, provider)):
        try:
            fn = _gemini if provider == "gemini" else _openai
            result = fn(settings, gate, transport, images, question, model, approval_id, episode_id)
            result["fallback_notice"] = ""
            result["images"] = [str(p) for p in paths]
            return result
        except Exception as exc:  # noqa: BLE001
            reason = P.fallback_reason(exc)
            if not reason or not P.fallback_enabled(settings):
                raise
            notice = P.fallback_notice(provider, reason)
    elif provider != P.OLLAMA:
        notice = P.fallback_notice(provider, "no key")
    result = _ollama(settings, gate, transport, images, question, episode_id)
    result["fallback_notice"] = notice
    result["images"] = [str(p) for p in paths]
    return result


def ocr(settings, gate, transport=None, *, image_path, provider: str = "auto", approval_id: str = "",
        episode_id: str = "", allowed_paths=None) -> dict:
    return analyze_image(settings, gate, transport, image_paths=[image_path], question=OCR_PROMPT,
                         provider=provider, approval_id=approval_id, episode_id=episode_id,
                         allowed_paths=allowed_paths)


def screenshot_and_ask(settings, gate, transport=None, *, question: str, provider: str = "auto",
                       approval_id: str = "", episode_id: str = "") -> dict:
    """Screenshot the TM Browser page and ask about it. Returns {"available": False, ...} if unavailable."""
    try:
        from tmi.tools.browser_control import get_session
        shot = get_session().screenshot()
        path = shot["path"]
    except Exception as exc:  # noqa: BLE001 - browser module optional
        return {"available": False, "text": "", "detail": f"TM Browser screenshot unavailable: {exc}"}
    result = analyze_image(settings, gate, transport, image_paths=[path], question=question, provider=provider,
                           approval_id=approval_id, episode_id=episode_id, allowed_paths=[path])
    result["available"] = True
    result["screenshot"] = path
    return result


# ---- tool handlers --------------------------------------------------------------------------
def _ctx_allowed(ctx, args) -> list:
    extra = ctx.get("allowed_paths") if isinstance(ctx, dict) else getattr(ctx, "allowed_paths", None)
    return list(extra or [])  # never from model-supplied args


def _handle_analyze(ctx, args: dict) -> dict:
    settings, gate, transport = ctx_parts(ctx)
    return analyze_image(settings, gate, transport, image_paths=args["image_paths"], question=args["question"],
                         provider=args.get("provider", "auto"), model=args.get("model", ""),
                         approval_id=args.get("approval_id", ""), episode_id=args.get("episode_id", ""),
                         allowed_paths=_ctx_allowed(ctx, args))


def _handle_ocr(ctx, args: dict) -> dict:
    settings, gate, transport = ctx_parts(ctx)
    return ocr(settings, gate, transport, image_path=args["image_path"], provider=args.get("provider", "auto"),
               approval_id=args.get("approval_id", ""), episode_id=args.get("episode_id", ""),
               allowed_paths=_ctx_allowed(ctx, args))


_COMMON = {
    "provider": {"type": "string", "enum": ["auto", "openai", "gemini", "ollama"], "default": "auto"},
    "approval_id": {"type": "string", "description": "Granted spend approval id (cloud providers). Ollama is free."},
    "episode_id": {"type": "string"},
}

TOOLS = [
    {
        "name": "vision_analyze",
        "description": (f"Answer a question about up to {MAX_IMAGES} local images (data dir or chat attachments). "
                        "Cloud is paid (needs approval); falls back to a local Ollama vision model for free."),
        "parameters": {
            "type": "object",
            "properties": {
                "image_paths": {"type": "array", "items": {"type": "string"}, "maxItems": MAX_IMAGES},
                "question": {"type": "string"},
                "model": {"type": "string"},
                **_COMMON,
            },
            "required": ["image_paths", "question"],
        },
        "handler": _handle_analyze,
    },
    {
        "name": "vision_ocr",
        "description": "Extract the text visible in one local image (OCR via a vision model).",
        "parameters": {
            "type": "object",
            "properties": {"image_path": {"type": "string"}, **_COMMON},
            "required": ["image_path"],
        },
        "handler": _handle_ocr,
    },
]
