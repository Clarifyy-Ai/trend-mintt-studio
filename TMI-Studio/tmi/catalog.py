"""Provider endpoints and model ids checked against official docs on 2026-11-20.

Prices marked sourced were copied from those pages. Other USD figures are local
safety caps in config.DEFAULT_ESTIMATES, not vendor invoices. If a live call
rejects a model id, the desk surfaces the error and does not invent media.
"""

from __future__ import annotations

VERIFIED_ON = "2026-11-20"

PROVIDERS = {
    "ollama_chat": {
        "paid": False,
        "manual_fallback": "Install Ollama (winget install Ollama.Ollama) and run `ollama pull qwen2.5:7b`; it runs locally at no cost.",
        "docs": "https://github.com/ollama/ollama/blob/main/docs/api.md",
        "model": "qwen2.5:7b",
        "endpoint": "POST http://127.0.0.1:11434/api/chat",
        "notes": "Local model server used as a fallback. No API key, no vendor charge; calls are recorded at $0.",
    },
    "openai_chat": {
        "paid": True,
        "manual_fallback": "Save the reply as a text file and import it, or keep the mock template.",
        "docs": "https://developers.openai.com/api/docs/models/gpt-6.2-astra",
        "model": "gpt-6.2-astra",
        "endpoint": "POST https://api.openai.com/v1/chat/completions",
        "notes": (
            "Chat Completions is listed as supported for gpt-6.2-astra. "
            "Page pricing on 2026-11-20: input $8 / 1M text tokens, output $40 / 1M. "
            "Cache, long-context, and batch multipliers are not applied to the estimate. "
            "gpt-5 and gpt-4.1 were listed as deprecated on the deprecations page."
        ),
        "input_usd_per_million": 8.0,
        "output_usd_per_million": 40.0,
    },
    "gemini_chat": {
        "paid": True,
        "manual_fallback": "Paste a Gemini reply into the agent as a note. The desk will not invent one.",
        "docs": "https://ai.google.dev/gemini-api/docs/deprecations",
        "model": "gemini-3.8-flash",
        "endpoint": "POST https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash:generateContent",
        "notes": (
            "gemini-3.8-flash is listed on the Gemini deprecations page (retrieved 2026-11-20) "
            "with release 2026-09-02 and no shutdown date. The generateContent method is the "
            "documented Gemini text method (https://ai.google.dev/api/generate-content). "
            "Confirm the id with GET https://generativelanguage.googleapis.com/v1beta/models "
            "before spending."
        ),
    },
    "gemini_image": {
        "paid": True,
        "manual_fallback": "Import stills with tmi import --kind visual and a licence you read yourself.",
        "docs": "https://aistudio.google.com/docs/image-generation",
        "model": "gemini-nano-banana-2.1",
        "endpoint": "POST https://generativelanguage.googleapis.com/v1beta/models/gemini-nano-banana-2.1:generateContent",
        "notes": (
            "Imagen models were shut down on 2026-08-17. The image guide names "
            "gemini-nano-banana-2.1 as the replacement. Generated frames are illustrations, "
            "not photographs of the place."
        ),
    },
    "gemini_video": {
        "paid": True,
        "manual_fallback": "Import a clip with tmi import --kind clip. Veo ids are shut down and are not called.",
        "docs": "https://aistudio.google.com/docs/omni",
        "model": "gemini-omni-1.2-flash",
        "endpoint": "POST https://generativelanguage.googleapis.com/v1beta/interactions",
        "notes": (
            "Veo 3.1 preview ids were shut down on 2026-10-22. The Omni guide shows "
            "interactions.create(model='gemini-omni-1.2-flash', input=...). "
            "This client sends that JSON body. If Google changes the REST shape, the call "
            "fails visibly. No video bytes are synthesised locally to hide the failure."
        ),
    },
    "eleven_tts": {
        "paid": True,
        "manual_fallback": "Import narration WAV/MP3 with tmi import --kind narration.",
        "docs": "https://elevenlabs.io/docs/api-reference/text-to-speech/convert-with-timestamps",
        "model": "eleven_v4",
        "endpoint": "POST https://api.elevenlabs.io/v1/text-to-speech/{voice_id}/with-timestamps",
        "notes": (
            "Timestamps come from this endpoint (character alignment). "
            "Owner-approved default: Bharadwaj voice RoLT1qx7XJRXxWSIG5hS using eleven_v4. "
            "A 30-second paid preview must be approved before long-form generation."
        ),
    },
    "eleven_music": {
        "paid": True,
        "manual_fallback": "Import a music bed with tmi import --kind music and the licence text.",
        "docs": "https://elevenlabs.io/docs/api-reference/music/compose",
        "model": "music_v2_5",
        "endpoint": "POST https://api.elevenlabs.io/v1/music",
        "notes": (
            "music_v1 is deprecated (removal 2027-01-31). Default model_id in this client is "
            "music_v2_5. force_instrumental is sent true for beds. The compose endpoint returns "
            "audio, not word timestamps. TTS with-timestamps is the timestamp path this desk uses."
        ),
    },
    "eleven_sfx": {
        "paid": True,
        "manual_fallback": "Import an effect with tmi import --kind sfx.",
        "docs": "https://elevenlabs.io/docs/api-reference/text-to-sound-effects/convert",
        "model": "eleven_text_to_sound_v3",
        "endpoint": "POST https://api.elevenlabs.io/v1/sound-generation",
        "notes": (
            "eleven_text_to_sound_v2 is deprecated (removal 2027-03-01). "
            "The sound-generation reference does not document word timestamps. Duration is 0.5–30s."
        ),
    },
    "tavily": {
        "paid": True,
        "manual_fallback": "Import research notes with tmi source add. Empty notes stay unverified.",
        "docs": "https://docs.tavily.com/documentation/api-reference/endpoint/search",
        "model": "",
        "endpoint": "POST https://api.tavily.com/search",
        "notes": "Authorization: Bearer. Results are stored as returned. No extra hits are added.",
    },
    "serper": {
        "paid": True,
        "manual_fallback": "Import a search export with tmi source add.",
        "docs": "https://serper.dev",
        "model": "",
        "endpoint": "POST https://google.serper.dev/search",
        "notes": (
            "Header X-API-KEY. /search and /images are the vendor routes. "
            "A non-200 response is stored as an error, not as empty 'facts'."
        ),
    },
    "wikimedia": {
        "paid": False,
        "manual_fallback": "Download a Commons file yourself and import it with the licence from its file page.",
        "docs": "https://commons.wikimedia.org/wiki/Commons:API/MediaWiki",
        "model": "",
        "endpoint": "GET https://commons.wikimedia.org/w/api.php",
        "notes": (
            "Action API. Licence text is taken from extmetadata when present. "
            "A missing licence stays null. The desk does not assume Creative Commons."
        ),
    },
    "kling": {
        "paid": True,
        "manual_fallback": "Import a clip with tmi import --kind clip.",
        "docs": "https://kling.ai/document-api/api/video/4-0/text-to-video.md",
        "model": "kling-4.0",
        "endpoint": "POST https://api-singapore.klingai.com/text-to-video/kling-4.0",
        "notes": (
            "Official API exists. Task polling is GET /tasks?task_ids=. "
            "This client submits and returns the task id. It does not invent an MP4 if polling fails."
        ),
    },
    "runway": {
        "paid": True,
        "manual_fallback": "Import a clip with tmi import --kind clip.",
        "docs": "https://docs.dev.runwayml.com/api.md",
        "model": "gen4.5",
        "endpoint": "POST https://api.dev.runwayml.com/v1/text_to_video",
        "notes": (
            "Header X-Runway-Version: 2024-11-06 is required. "
            "gen4.5 text-to-video uses promptText, ratio 1280:720 or 720:1280, duration 2–10. "
            "Poll GET /v1/tasks/{id}. Credit cost is not in the API file, so the USD figure is a local cap."
        ),
    },
    "youtube": {
        "paid": False,
        "manual_fallback": "Upload in YouTube Studio and set the video to Private yourself.",
        "docs": "https://developers.google.com/youtube/v3/docs/videos/insert",
        "model": "",
        "endpoint": "POST https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
        "notes": (
            "videos.insert privacyStatus defaults to public if omitted. "
            "This desk only sends the literal private, and only from tmi youtube-upload "
            "when --privacy private is present. Scope: https://www.googleapis.com/auth/youtube.upload."
        ),
    },
}


OPENAI_TEXT_PRICES = {
    # Standard API prices in USD per million text tokens. Keep this small and
    # explicit; unknown models use the configured default's conservative rate.
    "gpt-4.1-nano": (0.10, 0.40),
    "gpt-5-nano": (0.05, 0.40),
    "gpt-6-luna": (0.10, 0.50),
}


def openai_estimate_usd(prompt_tokens: int, completion_tokens: int, model: str = "") -> float:
    spec = PROVIDERS["openai_chat"]
    input_rate, output_rate = OPENAI_TEXT_PRICES.get(
        model, (spec["input_usd_per_million"], spec["output_usd_per_million"]))
    return (
        prompt_tokens / 1_000_000 * input_rate
        + completion_tokens / 1_000_000 * output_rate
    )


def rough_tokens(text: str) -> int:
    return max(1, len(text) // 4)
