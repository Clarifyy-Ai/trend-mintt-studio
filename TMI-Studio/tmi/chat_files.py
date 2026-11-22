"""Local, conversation-scoped chat attachments and safe inspection summaries."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path

from PIL import Image

from tmi.util import now, read_json, write_json


ALLOWED = {
    ".png": "image", ".jpg": "image", ".jpeg": "image", ".webp": "image",
    ".wav": "audio", ".mp3": "audio", ".m4a": "audio", ".flac": "audio",
    ".txt": "text", ".md": "text", ".pdf": "document",
}
MAX_BYTES = 512_000_000


def _audio_metadata(path: Path) -> dict:
    """Read local stream metadata without uploading or transcribing the audio."""
    command = ["ffprobe", "-v", "error", "-show_entries",
               "format=duration:stream=codec_type,codec_name,sample_rate,channels",
               "-of", "json", os.fspath(path)]
    kwargs = {"capture_output": True, "check": False, "timeout": 30}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        result = subprocess.run(command, **kwargs)
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        raise ValueError("FFprobe is required to inspect this audio attachment") from exc
    if result.returncode:
        raise ValueError("The selected audio could not be decoded by FFprobe")
    try:
        info = json.loads(result.stdout)
        duration = float((info.get("format") or {}).get("duration") or 0)
        stream = next(s for s in info.get("streams", []) if s.get("codec_type") == "audio")
    except (ValueError, TypeError, StopIteration, KeyError) as exc:
        raise ValueError("The selected file has no readable audio stream") from exc
    if not 0 < duration < 1_000_000:
        raise ValueError("The selected audio has no valid duration")
    return {"duration_s": round(duration, 3), "codec": str(stream.get("codec_name") or "unknown"),
            "sample_rate": int(stream.get("sample_rate") or 0), "channels": int(stream.get("channels") or 0)}


def _folder(ctx, agent_id: str, conversation_id: str | None = None) -> Path:
    if not ctx.db.get_agent(agent_id):
        raise ValueError("Select an existing agent before attaching a file")
    selected = conversation_id or ctx.db.active_conversation_id(agent_id)
    if selected not in {row["id"] for row in ctx.db.conversations(agent_id)}:
        raise ValueError("Conversation is unavailable to this agent")
    return ctx.settings.data_dir / "chat_files" / selected


def attach_chat_file(ctx, agent_id: str, source_path: Path) -> dict:
    source = Path(source_path).expanduser().resolve()
    kind = ALLOWED.get(source.suffix.lower())
    if not kind or not source.is_file():
        raise ValueError("Attach a PNG, JPEG, WebP, WAV, MP3, M4A, FLAC, TXT, MD, or PDF file")
    size = source.stat().st_size
    if not 0 < size <= MAX_BYTES:
        raise ValueError("Attachment must be nonempty and at most 512 MB")
    folder = _folder(ctx, agent_id)
    folder.mkdir(parents=True, exist_ok=True)
    item_id = uuid.uuid4().hex[:12]
    destination = folder / f"{item_id}{source.suffix.lower()}"
    temporary = folder / f"{item_id}.importing"
    try:
        shutil.copy2(source, temporary)
        with temporary.open("rb") as handle:
            digest = hashlib.file_digest(handle, "sha256").hexdigest()
        summary = ""
        metadata = {}
        if kind == "image":
            with Image.open(temporary) as image:
                image.verify()
            with Image.open(temporary) as image:
                summary = f"Image: {image.width}×{image.height} pixels, {image.format}."
                metadata = {"width": image.width, "height": image.height, "format": image.format}
        elif kind == "text":
            summary = temporary.read_text(encoding="utf-8-sig", errors="replace")[:4000]
        elif kind == "document":
            with temporary.open("rb") as handle:
                if handle.read(5) != b"%PDF-":
                    raise ValueError("The selected PDF is invalid")
            summary = "PDF attached locally. Text extraction is not available in chat yet."
        else:
            metadata = _audio_metadata(temporary)
            summary = (f"Audio: {metadata['duration_s']:.1f}s, {metadata['codec']}, "
                       f"{metadata['sample_rate']} Hz, {metadata['channels']} channel(s). "
                       "Transcription is not available in chat yet.")
        os.replace(temporary, destination)
        item = {
            "id": item_id, "agent_id": agent_id, "conversation_id": folder.name,
            "kind": kind, "original_name": source.name, "path": str(destination),
            "size_bytes": size, "sha256": digest, "summary": summary,
            "metadata": metadata,
            "created_at": now(),
        }
        write_json(folder / f"{item_id}.json", item)
        return item
    except Exception:
        temporary.unlink(missing_ok=True)
        destination.unlink(missing_ok=True)
        raise


def list_chat_files(ctx, agent_id: str, conversation_id: str | None = None) -> list[dict]:
    folder = _folder(ctx, agent_id, conversation_id)
    if not folder.is_dir():
        return []
    items = []
    for path in folder.glob("*.json"):
        item = read_json(path, default={}) or {}
        if (item.get("agent_id") == agent_id and item.get("conversation_id") == folder.name
                and Path(item.get("path", "")).is_file()):
            items.append(item)
    return sorted(items, key=lambda item: item["created_at"])
