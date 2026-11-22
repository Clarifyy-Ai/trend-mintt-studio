"""Local input intake with explicit format inspection and immutable copies.

This is deliberately a small catalog of formats the installed Python/Pillow/
FFmpeg runtime can inspect. A file that merely has a familiar extension is not
accepted as valid content. Imports never modify the owner's original file.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import re
import shutil
import stat
import subprocess
import threading
import time
import uuid
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from PIL import Image

from tmi.pipeline import episode_paths
from tmi.util import now


MAX_BYTES = 8_000_000_000
ZIP_MAX_BYTES = 512_000_000
ZIP_MAX_EXPANDED = 2_000_000_000
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
_INPUT_ID = re.compile(r"[0-9a-f]{12}\Z")
_LOCK = threading.RLock()
_IMAGE = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP"}
_VIDEO = {".mp4": "video/mp4", ".mov": "video/quicktime", ".mkv": "video/x-matroska",
          ".avi": "video/x-msvideo", ".webm": "video/webm"}
_AUDIO = {".mp3": "audio/mpeg", ".wav": "audio/wav", ".aac": "audio/aac",
          ".m4a": "audio/mp4", ".flac": "audio/flac", ".ogg": "audio/ogg"}
_TEXT = {".txt": "text/plain", ".md": "text/markdown", ".csv": "text/csv",
         ".json": "application/json", ".xml": "application/xml"}
_SUPPORTED = set(_IMAGE) | set(_VIDEO) | set(_AUDIO) | set(_TEXT) | {".zip"}
_CONTAINERS = {
    ".mp4": {"mov", "mp4", "m4a", "3gp", "3g2", "mj2"},
    ".mov": {"mov", "mp4", "m4a", "3gp", "3g2", "mj2"},
    ".m4a": {"mov", "mp4", "m4a", "3gp", "3g2", "mj2"},
    ".mkv": {"matroska", "webm"},
    ".webm": {"matroska", "webm"},
    ".avi": {"avi"},
    ".mp3": {"mp3"},
    ".wav": {"wav"},
    ".aac": {"aac"},
    ".flac": {"flac"},
    ".ogg": {"ogg"},
}


def supported_extensions() -> tuple[str, ...]:
    return tuple(sorted(_SUPPORTED))


def _base(ctx) -> Path:
    return ctx.settings.data_dir / "input_center"


def _safe_project(ctx, project_id: str | None) -> str | None:
    if project_id is None or project_id == "":
        return None
    if not isinstance(project_id, str) or not _ID.fullmatch(project_id):
        raise ValueError("Invalid project ID")
    if not episode_paths(ctx.settings.data_dir, project_id)["episode"].is_file():
        raise ValueError("Select an existing project before associating an input")
    return project_id


def _unsafe_link(path: Path) -> bool:
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def _run(command: list[str], timeout: float = 30) -> subprocess.CompletedProcess[bytes]:
    options = {"capture_output": True, "check": False, "timeout": timeout}
    if os.name == "nt":
        options["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        result = subprocess.run(command, **options)
    except FileNotFoundError as exc:
        raise ValueError(f"Required local tool {command[0]} is unavailable") from exc
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"Local {command[0]} inspection timed out") from exc
    if result.returncode:
        raise ValueError(f"{command[0]} could not inspect the selected file")
    return result


def _inspect_media(path: Path, suffix: str) -> tuple[str, str, dict]:
    raw = _run(["ffprobe", "-v", "error", "-show_entries",
                "format=duration,format_name,bit_rate:stream=codec_type,codec_name,width,height,"
                "avg_frame_rate,sample_rate,channels", "-of", "json", os.fspath(path)]).stdout
    try:
        info = json.loads(raw)
        container = set((info.get("format") or {}).get("format_name", "").split(","))
        duration = float((info.get("format") or {}).get("duration") or 0)
        streams = info.get("streams") or []
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("Media inspection returned invalid metadata") from exc
    if not container & _CONTAINERS[suffix]:
        raise ValueError("File extension does not match the detected media container")
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("Media has no valid duration")
    kind = "video" if suffix in _VIDEO else "audio"
    selected = next((s for s in streams if s.get("codec_type") == kind), None)
    if not selected or not selected.get("codec_name"):
        raise ValueError(f"Selected file has no readable {kind} stream")
    metadata = {"container": sorted(container), "duration_s": round(duration, 3),
                "codec": selected["codec_name"], "bit_rate": int((info.get("format") or {}).get("bit_rate") or 0)}
    if kind == "video":
        metadata.update(width=int(selected.get("width") or 0), height=int(selected.get("height") or 0),
                        frame_rate=str(selected.get("avg_frame_rate") or ""),
                        has_audio=any(s.get("codec_type") == "audio" for s in streams))
        if metadata["width"] <= 0 or metadata["height"] <= 0:
            raise ValueError("Video dimensions are invalid")
    else:
        metadata.update(sample_rate=int(selected.get("sample_rate") or 0),
                        channels=int(selected.get("channels") or 0))
        if metadata["sample_rate"] <= 0 or metadata["channels"] <= 0:
            raise ValueError("Audio stream metadata is invalid")
    return kind, (_VIDEO if kind == "video" else _AUDIO)[suffix], metadata


def _decode_text(path: Path) -> tuple[str, str]:
    if path.stat().st_size > 16_000_000:
        raise ValueError("Text input exceeds the 16 MB inspection limit")
    raw = path.read_bytes()
    if b"\0" in raw and not raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise ValueError("Text file appears to contain binary data")
    for encoding in ("utf-8-sig", "utf-16"):
        try:
            value = raw.decode(encoding)
        except UnicodeError:
            continue
        if encoding == "utf-16" and not raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            continue
        return value, encoding
    raise ValueError("Text must use UTF-8 or BOM-marked UTF-16")


def inspect_file(path: Path) -> tuple[str, str, dict, str]:
    """Return detected type, MIME, metadata and validation status."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in _SUPPORTED:
        raise ValueError(f"Unsupported input format {suffix or '(none)'}; installed parsers do not cover it")
    if suffix in _IMAGE:
        try:
            with Image.open(path) as image:
                image.verify()
            with Image.open(path) as image:
                if image.format != _IMAGE[suffix] or image.width <= 0 or image.height <= 0:
                    raise ValueError("Image extension does not match detected content")
                metadata = {"width": image.width, "height": image.height, "format": image.format,
                            "mode": image.mode, "has_alpha": "A" in image.getbands()}
        except (OSError, SyntaxError) as exc:
            raise ValueError("Image is corrupt or unreadable") from exc
        return "image", Image.MIME.get(_IMAGE[suffix], "application/octet-stream"), metadata, "PASS"
    if suffix in _VIDEO or suffix in _AUDIO:
        kind, mime, metadata = _inspect_media(path, suffix)
        return kind, mime, metadata, "WARNING"  # Full decode is a separate, potentially long check.
    if suffix in _TEXT:
        text, encoding = _decode_text(path)
        metadata = {"encoding": encoding, "characters": len(text)}
        if suffix == ".json":
            try:
                parsed = json.loads(text)
            except ValueError as exc:
                raise ValueError("JSON input is invalid") from exc
            metadata["root_type"] = type(parsed).__name__
        elif suffix == ".xml":
            if "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
                raise ValueError("XML entity declarations are not accepted")
            try:
                metadata["root_tag"] = ET.fromstring(text).tag
            except ET.ParseError as exc:
                raise ValueError("XML input is invalid") from exc
        elif suffix == ".csv":
            try:
                rows = csv.reader(text.splitlines())
                metadata["rows"] = sum(1 for _ in rows)
            except csv.Error as exc:
                raise ValueError("CSV input is invalid") from exc
        return "text", _TEXT[suffix], metadata, "PASS"
    if path.stat().st_size > ZIP_MAX_BYTES:
        raise ValueError("ZIP input exceeds the 512 MB inspection limit")
    if not zipfile.is_zipfile(path):
        raise ValueError("ZIP extension does not match detected content")
    try:
        with zipfile.ZipFile(path) as archive:
            members = archive.infolist()
            if len(members) > 10_000 or sum(member.file_size for member in members) > ZIP_MAX_EXPANDED:
                raise ValueError("ZIP archive expands beyond the safe inspection limit")
            for member in members:
                member_path = Path(member.filename.replace("\\", "/"))
                if member_path.is_absolute() or ".." in member_path.parts or member.filename.startswith(("/", "\\")):
                    raise ValueError("ZIP archive has an unsafe member path")
            if archive.testzip() is not None:
                raise ValueError("ZIP archive failed its CRC check")
            metadata = {"members": len(members), "expanded_bytes": sum(m.file_size for m in members)}
    except (zipfile.BadZipFile, OSError) as exc:
        raise ValueError("ZIP archive is corrupt") from exc
    return "archive", "application/zip", metadata, "PASS"


def _record_path(ctx, input_id: str) -> Path:
    if not _INPUT_ID.fullmatch(input_id):
        raise ValueError("Invalid input ID")
    return _base(ctx) / "records" / f"{input_id}.json"


def list_inputs(ctx, project_id: str | None = None) -> list[dict]:
    project_id = _safe_project(ctx, project_id)
    root = _base(ctx) / "records"
    if not root.is_dir():
        return []
    records = []
    for path in root.glob("*.json"):
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if project_id is None or row.get("project_id") == project_id:
            records.append(row)
    return sorted(records, key=lambda row: (row.get("imported_at", ""), row.get("id", "")), reverse=True)


def _atomic_record(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.partial")
    try:
        with temporary.open("x", encoding="utf-8") as handle:
            json.dump(record, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        # Windows sync/indexing software can briefly hold the destination open.
        # Retry only that transient rename failure; every other failure surfaces.
        for attempt in range(10):
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                if attempt == 9:
                    raise
                time.sleep(0.1)
    finally:
        temporary.unlink(missing_ok=True)


def import_input(ctx, source_path: Path, project_id: str | None = None) -> dict:
    project_id = _safe_project(ctx, project_id)
    supplied = Path(source_path).expanduser()
    if not supplied.is_file() or _unsafe_link(supplied):
        raise ValueError("Select a regular local file; links and folders are not supported")
    source = supplied.resolve()
    if source.suffix.lower() not in _SUPPORTED:
        raise ValueError(f"Unsupported input format {source.suffix.lower() or '(none)'}")
    before = source.stat()
    if not 0 < before.st_size <= MAX_BYTES:
        raise ValueError("Input must be nonempty and at most 8 GB")
    root = _base(ctx)
    root.mkdir(parents=True, exist_ok=True)
    if source.is_relative_to(root.resolve()):
        raise ValueError("Use a source outside the managed input folder")
    if shutil.disk_usage(root).free < before.st_size + 16_000_000:
        raise ValueError("Insufficient free storage for a safe input copy")
    temp = root / f".{uuid.uuid4().hex}.importing"
    digest = hashlib.sha256()
    copied = 0
    try:
        with source.open("rb") as original, temp.open("xb") as target:
            while chunk := original.read(1024 * 1024):
                target.write(chunk)
                digest.update(chunk)
                copied += len(chunk)
        after = source.stat()
        if copied != before.st_size or (after.st_size, after.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
            raise ValueError("Source changed during import; retry after it finishes writing")
        # Inspect the copied bytes under their original extension, not a live
        # source that might change between copy and validation.
        staged = temp.with_name(temp.name + source.suffix.lower())
        os.replace(temp, staged)
        temp = staged
        kind, mime, metadata, validation_status = inspect_file(temp)
        with _LOCK:
            previous = next((row for row in list_inputs(ctx) if row.get("sha256") == digest.hexdigest()
                             and Path(row.get("path", "")).is_file()), None)
            if previous:
                stored = Path(previous["path"])
                with stored.open("rb") as handle:
                    if hashlib.file_digest(handle, "sha256").hexdigest() != digest.hexdigest():
                        raise ValueError("Existing stored input failed checksum verification")
                temp.unlink()
            else:
                files = root / "files"
                files.mkdir(exist_ok=True)
                stored = files / f"{digest.hexdigest()}{source.suffix.lower()}"
                if stored.exists():
                    raise ValueError("Stored input name already exists without a matching record")
                os.replace(temp, stored)
            input_id = uuid.uuid4().hex[:12]
            record = {"id": input_id, "project_id": project_id, "source": str(source),
                      "original_name": source.name, "path": str(stored), "detected_type": kind,
                      "mime_type": mime, "size_bytes": copied, "sha256": digest.hexdigest(),
                      "imported_at": now(), "processing_status": "imported",
                      "metadata": metadata, "validation": {"status": validation_status,
                      "explanation": "Full media decode is pending" if validation_status == "WARNING" else
                      "Content and extension passed local inspection"},
                      "duplicate_of": previous["id"] if previous else None}
            _atomic_record(_record_path(ctx, input_id), record)
            return record
    finally:
        temp.unlink(missing_ok=True)


def inspect_input(ctx, input_id: str, *, project_id: str | None = None,
                  full_decode: bool = False) -> dict:
    path = _record_path(ctx, input_id)
    if not path.is_file():
        raise ValueError("Input is not registered")
    record = json.loads(path.read_text(encoding="utf-8"))
    if project_id is not None and record.get("project_id") != _safe_project(ctx, project_id):
        raise ValueError("Input does not belong to the selected project")
    stored = Path(record["path"]).resolve()
    root = (_base(ctx) / "files").resolve()
    if not stored.is_relative_to(root) or not stored.is_file():
        raise ValueError("Stored input is missing or outside the managed folder")
    with stored.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    if digest != record["sha256"] or stored.stat().st_size != record["size_bytes"]:
        record["validation"] = {"status": "FAIL", "explanation": "Stored input checksum or size changed"}
        record["processing_status"] = "invalid"
    else:
        try:
            kind, mime, metadata, status = inspect_file(stored)
        except ValueError as exc:
            record["validation"] = {"status": "FAIL", "explanation": str(exc)}
            record["processing_status"] = "invalid"
        else:
            if kind in {"video", "audio"} and full_decode:
                try:
                    _run(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-xerror",
                          "-i", os.fspath(stored), "-map", "0:v:0?", "-map", "0:a:0?",
                          "-f", "null", "-"], timeout=min(1800, max(30, float(metadata["duration_s"]) * 4 + 30)))
                except ValueError as exc:
                    status = "FAIL"
                    metadata["full_decode_checked"] = True
                    explanation = str(exc)
                else:
                    status = "PASS"
                    metadata["full_decode_checked"] = True
                    explanation = "Full FFmpeg decode succeeded"
            else:
                explanation = "Full media decode is pending" if status == "WARNING" else "Content and extension passed local inspection"
            record["detected_type"] = kind
            record["mime_type"] = mime
            record["metadata"] = metadata
            record["validation"] = {"status": status, "explanation": explanation}
            record["processing_status"] = "invalid" if status == "FAIL" else "imported"
    _atomic_record(path, record)
    return record
