"""Video generation tools: Runway and Kling (async task -> poll -> download mp4),
plus a free local FFmpeg Ken Burns slideshow fallback.

Only the task-creation POST is billed, so only it runs inside Gate.run_paid
(mode + granted approval + budget checks, then a ledger entry). Polling and
download are free GETs performed after the gate closes, so a long poll never
holds the gate lock. Endpoint shapes are from vendor docs as known at
authoring time and are not verified live by the tests.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

from tmi.errors import MissingCredential, ProviderError, RenderError
from tmi.http_client import decode_json, urllib_transport
from tmi.tools.image_gen import (
    ctx_parts, estimate, fail_on_http_error, media_dir, mime_for, new_stem, require_key, require_live,
    setting_value, validate_reference_image, write_metadata,
)

# ---- configurable constants -----------------------------------------------------
RUNWAY_BASE = "https://api.dev.runwayml.com/v1"
RUNWAY_VERSION = "2024-11-06"
RUNWAY_T2V_MODEL_DEFAULT = "gen4.5"
RUNWAY_I2V_MODEL_DEFAULT = "gen4_turbo"
KLING_BASE = "https://api-singapore.klingai.com"
KLING_T2V_PATH = "/v1/videos/text2video"
KLING_I2V_PATH = "/v1/videos/image2video"
KLING_MODEL_DEFAULT = "kling-v2-1"
ESTIMATE_DEFAULTS = {"runway": 0.80, "kling": 0.80}
DEFAULT_TIMEOUT_S = 900.0
DEFAULT_POLL_S = 5.0


class VideoCancelled(ProviderError):
    pass


def estimate_cost(settings, provider: str) -> float:
    return estimate(settings, provider, ESTIMATE_DEFAULTS[provider])


# ---- provider adapters ----------------------------------------------------------
def _runway_headers(settings) -> dict:
    return {"Authorization": "Bearer " + settings.key("RUNWAY_API_KEY"), "Content-Type": "application/json",
            "X-Runway-Version": RUNWAY_VERSION}


def _kling_base() -> str:
    return (os.environ.get("TMI_KLING_BASE_URL") or KLING_BASE).strip().rstrip("/") or KLING_BASE


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def kling_jwt(access_key: str, secret_key: str, now: float | None = None, ttl_s: int = 1800) -> str:
    """HS256 JWT per Kling docs: {iss: access_key, exp: now+1800, nbf: now-5}, signed with the secret key."""
    now = int(time.time() if now is None else now)
    header = _b64url(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    payload = _b64url(json.dumps({"iss": access_key, "exp": now + ttl_s, "nbf": now - 5},
                                 separators=(",", ":")).encode())
    signing_input = f"{header}.{payload}".encode("ascii")
    signature = _b64url(hmac.new(secret_key.encode(), signing_input, hashlib.sha256).digest())
    return f"{header}.{payload}.{signature}"


def _kling_require(settings) -> None:
    if settings.key("KLING_ACCESS_KEY") and settings.key("KLING_SECRET_KEY"):
        return
    if settings.key("KLING_API_KEY"):
        return
    raise MissingCredential("KLING_ACCESS_KEY and KLING_SECRET_KEY (or legacy KLING_API_KEY) are empty. "
                            "No request was sent.")


def _kling_headers(settings) -> dict:
    access, secret = settings.key("KLING_ACCESS_KEY"), settings.key("KLING_SECRET_KEY")
    token = kling_jwt(access, secret) if access and secret else settings.key("KLING_API_KEY")
    return {"Authorization": "Bearer " + token, "Content-Type": "application/json"}


def _data_uri(path: Path) -> str:
    return f"data:{mime_for(path)};base64," + base64.b64encode(path.read_bytes()).decode()


def _create_request(settings, provider: str, mode: str, prompt: str, image: Path | None, duration: int, ratio: str):
    if provider == "runway":
        require_key(settings, "RUNWAY_API_KEY")
        if mode == "text":
            model = setting_value(settings, "runway_t2v", "TMI_RUNWAY_T2V_MODEL", RUNWAY_T2V_MODEL_DEFAULT)
            body = {"model": model, "promptText": prompt, "ratio": ratio, "duration": duration}
            return f"{RUNWAY_BASE}/text_to_video", body, model
        model = setting_value(settings, "runway_i2v", "TMI_RUNWAY_I2V_MODEL", RUNWAY_I2V_MODEL_DEFAULT)
        body = {"model": model, "promptImage": _data_uri(image), "ratio": ratio, "duration": duration}
        if prompt:
            body["promptText"] = prompt
        return f"{RUNWAY_BASE}/image_to_video", body, model
    if provider == "kling":
        _kling_require(settings)
        model = setting_value(settings, "kling_video", "TMI_KLING_MODEL", KLING_MODEL_DEFAULT)
        aspect = {"1280:720": "16:9", "720:1280": "9:16"}.get(ratio, ratio)
        body = {"model_name": model, "prompt": prompt, "duration": str(duration), "aspect_ratio": aspect}
        if mode == "text":
            return _kling_base() + KLING_T2V_PATH, body, model
        body["image"] = base64.b64encode(image.read_bytes()).decode()
        body.pop("aspect_ratio")
        if not prompt:
            body.pop("prompt")
        return _kling_base() + KLING_I2V_PATH, body, model
    raise ValueError("provider must be 'runway' or 'kling'")


def _task_id(provider: str, data: dict) -> str | None:
    if provider == "runway":
        return data.get("id")
    inner = data.get("data") or {}
    return inner.get("task_id") or inner.get("id")


def _status_url(provider: str, mode: str, task_id: str) -> str:
    if provider == "runway":
        return f"{RUNWAY_BASE}/tasks/{task_id}"
    return _kling_base() + (KLING_T2V_PATH if mode == "text" else KLING_I2V_PATH) + f"/{task_id}"


def _parse_status(provider: str, data: dict) -> tuple[str, str | None, str]:
    """Return (state in pending|succeeded|failed, video_url, message)."""
    if provider == "runway":
        status = str(data.get("status") or "").upper()
        if status == "SUCCEEDED":
            output = data.get("output") or []
            return "succeeded", (output[0] if output else None), status
        if status in ("FAILED", "CANCELLED", "CANCELED"):
            return "failed", None, str(data.get("failure") or data.get("failureCode") or status)
        return "pending", None, status
    inner = data.get("data") or {}
    status = str(inner.get("task_status") or inner.get("status") or "").lower()
    if status in ("succeed", "succeeded", "success"):
        videos = (inner.get("task_result") or {}).get("videos") or []
        return "succeeded", (videos[0].get("url") if videos else None), status
    if status in ("failed", "fail"):
        return "failed", None, str(inner.get("task_status_msg") or status)
    return "pending", None, status


def _cancel_remote(settings, transport, provider: str, task_id: str) -> None:
    if provider != "runway":
        return  # Kling exposes no documented cancel endpoint; the task is abandoned locally.
    try:
        transport("DELETE", f"{RUNWAY_BASE}/tasks/{task_id}", _runway_headers(settings), None, 30)
    except Exception:
        pass


def _probe(path: Path) -> dict | None:
    if not shutil.which("ffprobe"):
        return None
    from tmi.video_qc import inspect_video
    return inspect_video(path, require_audio=False)


def _run_video(settings, gate, transport, *, provider: str, mode: str, prompt: str, image_path: str | None,
               duration: int, ratio: str, approval_id: str, episode_id: str, timeout_s: float,
               poll_interval_s: float, cancel_event: threading.Event | None, allowed_paths=None,
               sleep=time.sleep) -> dict:
    transport = transport or urllib_transport
    provider = (provider or "runway").lower()
    require_live(settings)
    image = None
    if mode == "image":
        image = validate_reference_image(settings, image_path or "", allowed_paths)
    elif not (prompt or "").strip():
        raise ValueError("prompt is empty")
    duration = int(duration)
    if duration < 2 or duration > 10:
        raise ValueError("duration must be 2..10 seconds")
    url, body, model = _create_request(settings, provider, mode, prompt, image, duration, ratio)
    headers_fn = _runway_headers if provider == "runway" else _kling_headers
    cost = estimate_cost(settings, provider)

    def create():
        response = transport("POST", url, headers_fn(settings), json.dumps(body).encode(), 60)
        fail_on_http_error(settings, response, f"{provider} create")
        data = decode_json(response)
        task_id = _task_id(provider, data)
        if not task_id:
            raise ProviderError(f"{provider} response had no task id. No video was invented.")
        return {"task_id": task_id, "actual_usd": None}

    created = gate.run_paid(provider=provider, operation=f"{mode}_to_video", estimate_usd=cost,
                            approval_id=approval_id, episode_id=episode_id, call=create)
    task_id = created["task_id"]

    deadline = time.monotonic() + float(timeout_s)
    video_url = None
    polls = 0
    while True:
        if cancel_event is not None and cancel_event.is_set():
            _cancel_remote(settings, transport, provider, task_id)
            raise VideoCancelled(f"{provider} task {task_id} cancelled by user. Spend for creation was recorded.")
        response = transport("GET", _status_url(provider, mode, task_id), headers_fn(settings), None, 60)
        polls += 1
        fail_on_http_error(settings, response, f"{provider} status")
        state, video_url, message = _parse_status(provider, decode_json(response))
        if state == "succeeded":
            if not video_url:
                raise ProviderError(f"{provider} task {task_id} succeeded without a video URL.")
            break
        if state == "failed":
            raise ProviderError(f"{provider} task {task_id} failed: {message}")
        if time.monotonic() >= deadline:
            _cancel_remote(settings, transport, provider, task_id)
            raise ProviderError(f"{provider} task {task_id} timed out after {timeout_s:.0f}s (last status {message}).")
        sleep(poll_interval_s)

    download = transport("GET", video_url, {}, None, 300)  # signed URL; never send our key elsewhere
    fail_on_http_error(settings, download, f"{provider} download")
    if not download.body:
        raise ProviderError(f"{provider} download for task {task_id} was empty.")
    dest = media_dir(settings, "videos") / f"{new_stem(provider)}.mp4"
    dest.write_bytes(download.body)
    qc = _probe(dest)
    meta = {"provider": provider, "operation": f"{mode}_to_video", "model": model, "prompt": prompt,
            "source_image": str(image) if image else None, "duration": duration, "ratio": ratio,
            "task_id": task_id, "polls": polls, "estimated_usd": cost, "path": str(dest),
            "bytes": len(download.body), "qc": qc, "qc_passed": (qc or {}).get("passed"),
            "created": datetime.now().isoformat(timespec="seconds")}
    meta["metadata_path"] = str(write_metadata(dest, meta))
    if qc is not None and not qc.get("passed"):
        failures = "; ".join(f"{c['id']}: {c['detail']}" for c in qc["checks"] if not c["passed"])
        raise ProviderError(f"Downloaded video failed ffprobe QC ({failures}). File kept at {dest}.")
    return meta


def text_to_video(settings, gate, transport=None, *, prompt: str, provider: str = "runway", duration: int = 5,
                  ratio: str = "1280:720", approval_id: str = "", episode_id: str = "",
                  timeout_s: float = DEFAULT_TIMEOUT_S, poll_interval_s: float = DEFAULT_POLL_S,
                  cancel_event: threading.Event | None = None, sleep=time.sleep) -> dict:
    return _run_video(settings, gate, transport, provider=provider, mode="text", prompt=prompt, image_path=None,
                      duration=duration, ratio=ratio, approval_id=approval_id, episode_id=episode_id,
                      timeout_s=timeout_s, poll_interval_s=poll_interval_s, cancel_event=cancel_event, sleep=sleep)


def image_to_video(settings, gate, transport=None, *, image_path: str, prompt: str = "", provider: str = "runway",
                   duration: int = 5, ratio: str = "1280:720", approval_id: str = "", episode_id: str = "",
                   timeout_s: float = DEFAULT_TIMEOUT_S, poll_interval_s: float = DEFAULT_POLL_S,
                   cancel_event: threading.Event | None = None, allowed_paths=None, sleep=time.sleep) -> dict:
    return _run_video(settings, gate, transport, provider=provider, mode="image", prompt=prompt,
                      image_path=image_path, duration=duration, ratio=ratio, approval_id=approval_id,
                      episode_id=episode_id, timeout_s=timeout_s, poll_interval_s=poll_interval_s,
                      cancel_event=cancel_event, allowed_paths=allowed_paths, sleep=sleep)


# ---- free local fallback ------------------------------------------------------------
def slideshow_video(settings, images: list[str], duration: float = 3.0, audio: str | None = None,
                    size: str = "1280x720", fps: int = 25, dest: str | None = None) -> dict:
    """Ken Burns slideshow via FFmpeg. No paid API, no gate."""
    if not shutil.which("ffmpeg"):
        raise RenderError("ffmpeg is not available on PATH")
    paths = [Path(p) for p in images or []]
    if not paths:
        raise ValueError("images is empty")
    missing = [str(p) for p in paths if not p.is_file()]
    if missing:
        raise ValueError(f"images not found: {missing}")
    if audio and not Path(audio).is_file():
        raise ValueError(f"audio not found: {audio}")
    duration = float(duration)
    if duration <= 0 or duration > 60:
        raise ValueError("duration per image must be in (0, 60] seconds")
    w, h = (int(x) for x in size.lower().split("x"))
    frames = max(1, int(round(duration * fps)))
    out = Path(dest) if dest else media_dir(settings, "videos") / f"{new_stem('slideshow')}.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)

    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-y", "-v", "error"]
    for p in paths:
        cmd += ["-i", os.fspath(p)]
    if audio:
        cmd += ["-i", os.fspath(audio)]
    chains = []
    for i in range(len(paths)):
        zoom = "min(zoom+0.0015,1.25)" if i % 2 == 0 else "if(eq(on,0),1.25,max(zoom-0.0015,1.0))"
        chains.append(
            f"[{i}:v]scale={w * 2}:{h * 2}:force_original_aspect_ratio=increase,crop={w * 2}:{h * 2},"
            f"zoompan=z='{zoom}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={w}x{h}:fps={fps},"
            f"setsar=1,format=yuv420p[v{i}]"
        )
    concat = "".join(f"[v{i}]" for i in range(len(paths))) + f"concat=n={len(paths)}:v=1:a=0[vout]"
    cmd += ["-filter_complex", ";".join(chains + [concat]), "-map", "[vout]"]
    if audio:
        cmd += ["-map", f"{len(paths)}:a:0", "-c:a", "aac", "-shortest"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", str(fps), "-movflags", "+faststart", os.fspath(out)]
    kwargs: dict = {"capture_output": True, "timeout": max(120, len(paths) * duration * 10)}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        result = subprocess.run(cmd, **kwargs)
    except subprocess.TimeoutExpired as exc:
        raise RenderError("ffmpeg slideshow timed out") from exc
    if result.returncode != 0:
        raise RenderError("ffmpeg slideshow failed: " + result.stderr.decode("utf-8", errors="replace")[-500:])
    qc = _probe(out)
    meta = {"provider": "local_ffmpeg", "operation": "slideshow", "images": [str(p) for p in paths],
            "audio": audio, "duration_per_image": duration, "size": size, "fps": fps, "path": str(out),
            "estimated_usd": 0.0, "qc": qc, "qc_passed": (qc or {}).get("passed"),
            "created": datetime.now().isoformat(timespec="seconds")}
    meta["metadata_path"] = str(write_metadata(out, meta))
    return meta


# ---- tool registry ----------------------------------------------------------------
def _handle_t2v(ctx, args):
    settings, gate, transport = ctx_parts(ctx)
    return text_to_video(settings, gate, transport, prompt=args["prompt"], provider=args.get("provider", "runway"),
                         duration=args.get("duration", 5), ratio=args.get("ratio", "1280:720"),
                         approval_id=args.get("approval_id", ""), episode_id=args.get("episode_id", ""),
                         timeout_s=args.get("timeout_s", DEFAULT_TIMEOUT_S),
                         cancel_event=(ctx.get("cancel_event") if isinstance(ctx, dict) else getattr(ctx, "cancel_event", None)))


def _handle_i2v(ctx, args):
    settings, gate, transport = ctx_parts(ctx)
    allowed_paths = ctx.get("allowed_paths") if isinstance(ctx, dict) else getattr(ctx, "allowed_paths", None)
    return image_to_video(settings, gate, transport, image_path=args["image_path"], prompt=args.get("prompt", ""),
                          provider=args.get("provider", "runway"), duration=args.get("duration", 5),
                          ratio=args.get("ratio", "1280:720"), approval_id=args.get("approval_id", ""),
                          episode_id=args.get("episode_id", ""), timeout_s=args.get("timeout_s", DEFAULT_TIMEOUT_S),
                          cancel_event=(ctx.get("cancel_event") if isinstance(ctx, dict) else getattr(ctx, "cancel_event", None)),
                          allowed_paths=allowed_paths)


def _handle_slideshow(ctx, args):
    settings, _, _ = ctx_parts(ctx)
    return slideshow_video(settings, args["images"], duration=args.get("duration", 3.0), audio=args.get("audio"),
                           size=args.get("size", "1280x720"))


def _handle_estimate(ctx, args):
    settings, _, _ = ctx_parts(ctx)
    provider = args.get("provider", "runway")
    return {"provider": provider, "estimated_usd": estimate_cost(settings, provider),
            "note": "Local safety estimate, not a vendor invoice. Request a spend approval for this amount."}


_COMMON = {
    "provider": {"type": "string", "enum": ["runway", "kling"], "default": "runway"},
    "duration": {"type": "integer", "minimum": 2, "maximum": 10, "default": 5},
    "ratio": {"type": "string", "enum": ["1280:720", "720:1280"], "default": "1280:720"},
    "approval_id": {"type": "string", "description": "Granted spend approval id covering the estimate."},
    "episode_id": {"type": "string"},
    "timeout_s": {"type": "number", "default": DEFAULT_TIMEOUT_S},
}

TOOLS = [
    {
        "name": "video_text_to_video",
        "description": "Generate a short video from text via Runway or Kling (paid; needs a granted spend approval). Polls until done and saves the mp4 under data/media/videos/<date>/.",
        "parameters": {"type": "object", "properties": {"prompt": {"type": "string"}, **_COMMON},
                       "required": ["prompt", "approval_id"]},
        "handler": _handle_t2v,
    },
    {
        "name": "video_image_to_video",
        "description": "Animate a local image into a short video via Runway or Kling (paid; needs a granted spend approval).",
        "parameters": {"type": "object",
                       "properties": {"image_path": {"type": "string"}, "prompt": {"type": "string"}, **_COMMON},
                       "required": ["image_path", "approval_id"]},
        "handler": _handle_i2v,
    },
    {
        "name": "video_slideshow",
        "description": "Free local fallback: build a Ken Burns slideshow mp4 from images (optional audio) with FFmpeg.",
        "parameters": {"type": "object", "properties": {
            "images": {"type": "array", "items": {"type": "string"}, "minItems": 1},
            "duration": {"type": "number", "description": "Seconds per image", "default": 3.0},
            "audio": {"type": "string"},
            "size": {"type": "string", "default": "1280x720"},
        }, "required": ["images"]},
        "handler": _handle_slideshow,
    },
    {
        "name": "video_estimate_cost",
        "description": "Free: return the local USD safety estimate for a Runway/Kling video task.",
        "parameters": {"type": "object", "properties": {"provider": _COMMON["provider"]}},
        "handler": _handle_estimate,
    },
]
