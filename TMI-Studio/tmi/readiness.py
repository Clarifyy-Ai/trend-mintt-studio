"""Local setup checks. These never make network requests or spend API credits."""

from __future__ import annotations

import shutil

from tmi.media import raqm_available
from tmi.paths import brand_logo, font_regular


def readiness(settings) -> dict:
    """Report actual capabilities without treating saved API keys as verified accounts."""
    checks = {
        "ffmpeg": bool(shutil.which("ffmpeg")),
        "ffprobe": bool(shutil.which("ffprobe")),
        "telugu_font": font_regular(settings.project_root).is_file(),
        "telugu_shaping": raqm_available(),
        "brand_logo": brand_logo(settings.project_root) is not None,
        "chat_key_configured": settings.key_set("OPENAI_API_KEY") or settings.key_set("GEMINI_API_KEY"),
        "voice_key_configured": settings.key_set("ELEVENLABS_API_KEY"),
        "research_key_configured": settings.key_set("TAVILY_API_KEY") or settings.key_set("SERPER_API_KEY"),
        "live_mode_enabled": settings.provider_mode == "live" and settings.allow_live_run,
        # This is a code capability, not a user setting. Keep false until a general
        # topic-to-render live workflow is implemented and verified end to end.
        "automatic_live_episode": False,
    }
    local_render = all(checks[name] for name in ("ffmpeg", "ffprobe", "telugu_font", "telugu_shaping", "brand_logo"))
    return {
        "checks": checks,
        "local_publish_render_ready": local_render,
        "automatic_episode_ready": False,
        "network_tests_performed": False,
        "note": "Saved keys are not verified connections. Automatic live episodes are not implemented yet.",
    }
