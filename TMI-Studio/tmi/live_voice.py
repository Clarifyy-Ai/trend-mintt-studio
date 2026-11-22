"""Approved Bharadwaj narration drafts with exact provider-aligned subtitles."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from pathlib import Path

from tmi.errors import ApprovalRequired, MissingCredential, ProviderModeError
from tmi.media import AudioMastering, master_audio, narration_cues_from_alignment, write_ass, write_srt
from tmi.pipeline import episode_paths, load_episode
from tmi.providers import eleven_tts
from tmi.util import now, read_json, write_json

VOICE_ID = "RoLT1qx7XJRXxWSIG5hS"
MODEL_ID = "eleven_v4"
MAX_CHARACTERS = 10_000
PLAYBACK_SPEED = 1.05


def _approved_text(ctx, episode_id: str, *, approval_required: bool = True) -> tuple[str, str]:
    load_episode(ctx, episode_id)
    root = episode_paths(ctx.settings.data_dir, episode_id)["root"]
    script = root / "script.md"
    plain = root / "script_telugu.txt"
    if not script.is_file() or not plain.is_file():
        raise ValueError("An approved script.md and spoken script_telugu.txt are required before voice generation")
    text = plain.read_text(encoding="utf-8").strip()
    if not re.search(r"[\u0c00-\u0c7f]", text):
        raise ValueError("The spoken script needs Telugu text")
    if len(text) > MAX_CHARACTERS:
        raise ValueError(f"Eleven v4 accepts at most {MAX_CHARACTERS} characters in one request; split and review the narration")
    digest = hashlib.sha256(script.read_bytes() + b"\0" + text.encode("utf-8")).hexdigest()
    if approval_required:
        grant = ctx.gate.content_granted(episode_id, "script")
        if not grant or f"script_sha256={digest}" not in grant["note"]:
            raise ApprovalRequired("Approve the current script text for narration before requesting paid voice")
    return text, digest


def approve_script_for_voice(ctx, episode_id: str) -> dict:
    """Record an explicit content approval bound to both script files."""
    text, digest = _approved_text(ctx, episode_id, approval_required=False)
    row = ctx.gate.grant_content(
        episode_id, "script",
        f"script_sha256={digest}; owner reviewed spoken Telugu script for Bharadwaj narration",
    )
    return {"approval_id": row["id"], "characters": len(text), "script_sha256": digest}


def promote_reviewed_script_draft(ctx, episode_id: str) -> dict:
    """Explicitly promote a reviewed model draft, then bind voice approval to it."""
    load_episode(ctx, episode_id)
    root = episode_paths(ctx.settings.data_dir, episode_id)["root"]
    draft = root / "drafts" / "script"
    status = read_json(draft / "draft_status.json", default={}) or {}
    if status.get("status") != "needs_review" or status.get("approval_reasons"):
        raise ValueError("Script draft has unresolved review problems; revise it before promotion")
    source = draft / "script.md"
    spoken = draft / "script_telugu.txt"
    if not source.is_file() or not spoken.is_file():
        raise ValueError("Script draft is missing markdown or spoken Telugu text")
    text = spoken.read_text(encoding="utf-8").strip()
    if not re.search(r"[\u0c00-\u0c7f]", text) or len(text) > MAX_CHARACTERS:
        raise ValueError("Spoken Telugu text is empty or exceeds the Eleven v4 single-request limit")
    targets = [(source, root / "script.md"), (spoken, root / "script_telugu.txt")]
    previous = {target: target.read_bytes() if target.is_file() else None for _, target in targets}
    staged = []
    try:
        for src, target in targets:
            temp = target.with_name(target.name + ".promoting")
            temp.write_bytes(src.read_bytes())
            staged.append((temp, target))
        for temp, target in staged:
            os.replace(temp, target)
        return approve_script_for_voice(ctx, episode_id)
    except Exception:
        for target, contents in previous.items():
            if contents is None:
                target.unlink(missing_ok=True)
            else:
                target.write_bytes(contents)
        raise
    finally:
        for temp, _ in staged:
            temp.unlink(missing_ok=True)


def _plan(ctx, episode_id: str) -> dict:
    settings = ctx.settings
    if settings.provider_mode != "live" or not settings.allow_live_run:
        raise ProviderModeError("Live voice requires live mode and TMI_ALLOW_LIVE_RUN=1; no request was sent")
    if not settings.key_set("ELEVENLABS_API_KEY"):
        raise MissingCredential("ELEVENLABS_API_KEY is empty; no request was sent")
    if settings.models.get("eleven_tts") != MODEL_ID:
        raise ValueError("This production voice stage requires eleven_v4")
    if settings.key("ELEVENLABS_VOICE_ID") not in ("", VOICE_ID):
        raise ValueError("This production voice stage requires the Bharadwaj voice ID")
    text, digest = _approved_text(ctx, episode_id)
    # Local authorization ceiling, not a vendor quote. The live vendor invoice
    # can vary by account plan and must be checked by the owner before granting.
    estimate = round(max(0.30, 0.30 * math.ceil(len(text) / 1000)), 4)
    return {"text": text, "script_sha256": digest, "characters": len(text),
            "estimate_usd": estimate, "model": MODEL_ID, "voice_id": VOICE_ID}


def request_voice_draft(ctx, episode_id: str, *, conversation_id: str = "") -> dict:
    """Create a spend request; this performs no ElevenLabs call."""
    plan = _plan(ctx, episode_id)
    note = (f"One Bharadwaj eleven_v4 narration; script_sha256={plan['script_sha256']}; "
            f"characters={plan['characters']}; provisional local authorization ceiling, not vendor price")
    if conversation_id:
        note += f"; conversation:{conversation_id}"
    row = ctx.gate.request_spend(
        provider="elevenlabs", operation="tts", amount_usd=plan["estimate_usd"],
        episode_id=episode_id,
        note=note,
    )
    return {"approval_id": row["id"], "estimate_usd": plan["estimate_usd"],
            "characters": plan["characters"], "model": MODEL_ID,
            "voice_id": VOICE_ID, "network_calls": 0}


def cues_from_eleven_alignment(alignment: dict, *, speed: float = PLAYBACK_SPEED) -> list[dict]:
    """Group provider character times into legible cues after atempo scaling."""
    if not isinstance(alignment, dict):
        raise ValueError("ElevenLabs returned no character alignment; subtitles cannot be timed")
    chars = alignment.get("characters") or []
    starts = alignment.get("character_start_times_seconds") or []
    ends = alignment.get("character_end_times_seconds") or []
    if not chars or len(chars) != len(starts) or len(chars) != len(ends):
        raise ValueError("ElevenLabs character alignment is incomplete")
    rows = []
    buffer = []
    cue_start = None
    cue_end = 0.0
    previous = 0.0
    for character, raw_start, raw_end in zip(chars, starts, ends):
        start, end = float(raw_start), float(raw_end)
        if start < previous - 0.02 or end <= start:
            raise ValueError("ElevenLabs character alignment has invalid timing")
        previous = end
        if cue_start is None:
            cue_start = start
        buffer.append(str(character))
        cue_end = end
        content = "".join(buffer).strip()
        boundary = str(character).isspace() or str(character) in ".!?।,;:।\n"
        if content and boundary and (len(content) >= 40 or cue_end - cue_start >= 3.5):
            rows.append({"start_s": cue_start / speed, "end_s": cue_end / speed,
                         "text": content, "timing_kind": "provider_character"})
            buffer, cue_start = [], None
    content = "".join(buffer).strip()
    if content and cue_start is not None:
        rows.append({"start_s": cue_start / speed, "end_s": cue_end / speed,
                     "text": content, "timing_kind": "provider_character"})
    cues = narration_cues_from_alignment(rows)
    if not cues:
        raise ValueError("ElevenLabs alignment contains no spoken text")
    return [{"start_s": cue.start_s, "end_s": cue.end_s, "text": cue.text} for cue in cues]


def draft_voice(ctx, episode_id: str, *, approval_id: str) -> dict:
    """Generate one paid draft, then master audio and export exact timed cues."""
    plan = _plan(ctx, episode_id)
    approval = ctx.db.get_approval(approval_id) if approval_id else None
    if (not approval or approval["status"] != "granted" or approval["kind"] != "spend"
            or approval["episode_id"] != episode_id or approval["provider"] != "elevenlabs"
            or approval["operation"] != "tts" or plan["script_sha256"] not in approval["note"]):
        raise ApprovalRequired("Matching granted voice approval is required; no request was sent")
    root = episode_paths(ctx.settings.data_dir, episode_id)["root"]
    output = root / "drafts" / "voice"
    output.mkdir(parents=True, exist_ok=True)
    raw = output / "narration_raw.mp3"
    result = eleven_tts(
        ctx.settings, ctx.gate, ctx.transport, text=plan["text"], dest=raw,
        approval_id=approval_id, episode_id=episode_id, estimate_usd=plan["estimate_usd"],
    )
    alignment = result.get("alignment")
    if not alignment:
        write_json(output / "draft_status.json", {"status": "needs_alignment", "created_at": now(),
                                               "approved_for_production": False})
        return {"status": "needs_alignment", "raw_audio": str(raw), "approved_for_production": False}
    cues = cues_from_eleven_alignment(alignment)
    measured = master_audio(raw, output / "narration.wav", AudioMastering(playback_speed=PLAYBACK_SPEED))
    write_json(output / "subtitle_cues.json", {"cues": cues, "timing_kind": "provider_alignment"})
    from tmi.media import SubtitleCue

    typed = [SubtitleCue(**row) for row in cues]
    write_srt(typed, output / "subtitles.te.srt")
    write_ass(typed, output / "subtitles.te.ass")
    write_json(output / "draft_status.json", {
        "status": "needs_review", "created_at": now(), "model": MODEL_ID,
        "voice_id": VOICE_ID, "script_sha256": plan["script_sha256"],
        "characters": plan["characters"], "cue_count": len(cues), "audio_qc": measured,
        "playback_speed": PLAYBACK_SPEED, "approved_for_production": False,
    })
    return {"status": "needs_review", "audio": str(output / "narration.wav"),
            "subtitle_cues": str(output / "subtitle_cues.json"), "cue_count": len(cues),
            "approved_for_production": False}
