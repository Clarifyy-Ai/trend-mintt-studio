"""Versioned local output registry with independent file validation.

This module registers supported artifacts; it does not generate media or certify
editorial quality, licensing, or rights. Final completion requires an explicit
task output contract and any separate human QC policy.
"""

from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import re
import shutil
import subprocess
import threading
import uuid
import zipfile
from pathlib import Path

from PIL import Image

from tmi.util import now
from tmi.video_qc import inspect_video


_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
_KINDS = {
    "video": {".mp4", ".mov", ".mkv", ".webm"},
    "audio": {".wav", ".mp3", ".m4a", ".flac", ".aac", ".ogg"},
    "image": {".png", ".jpg", ".jpeg", ".webp"},
    "text": {".txt", ".md", ".csv", ".srt", ".ass"},
    "json": {".json"},
    "report": {".json"},
    "archive": {".zip"},
}
_LOCK = threading.RLock()


def _identifier(value: str, label: str) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError(f"{label} must be 1–64 letters, digits, hyphens, or underscores")
    return value


def _root(ctx, project_id: str) -> Path:
    project_id = _identifier(project_id, "Project ID")
    root = (Path(ctx.settings.data_dir).resolve() / "universal_outputs" / project_id).resolve()
    if not root.is_relative_to(Path(ctx.settings.data_dir).resolve()):
        raise ValueError("Output path escapes local application data")
    return root


def _manifest_path(ctx, project_id: str) -> Path:
    return _root(ctx, project_id) / "manifests" / "outputs.json"


def _read_manifest(ctx, project_id: str) -> dict:
    path = _manifest_path(ctx, project_id)
    if not path.is_file():
        return {"format": "tmi-outputs-1", "project_id": project_id, "artifacts": []}
    data = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(data, dict) or data.get("format") != "tmi-outputs-1"
            or data.get("project_id") != project_id or not isinstance(data.get("artifacts"), list)):
        raise ValueError("Output manifest is invalid")
    return data


def _write_manifest(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex[:12] + ".writing")
    try:
        with temporary.open("x", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _digest(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _no_credentials(value) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if re.search(r"(?:api.?key|secret|token|password|credential)", str(key), re.I):
                raise ValueError("Output metadata cannot contain credential fields")
            _no_credentials(item)
    elif isinstance(value, list):
        for item in value:
            _no_credentials(item)


def _inspect_audio(path: Path) -> dict:
    kwargs = {"capture_output": True, "check": False, "timeout": 30}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        result = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                                 "format=duration:stream=codec_type,codec_name,sample_rate,channels",
                                 "-of", "json", os.fspath(path)], **kwargs)
        data = json.loads(result.stdout)
        audio = next(row for row in data.get("streams", []) if row.get("codec_type") == "audio")
        duration = float((data.get("format") or {}).get("duration") or 0)
    except (FileNotFoundError, subprocess.TimeoutExpired, ValueError, StopIteration, TypeError) as exc:
        raise ValueError("Audio inspection failed or FFprobe is unavailable") from exc
    if result.returncode or duration <= 0:
        raise ValueError("Output has no readable audio duration")
    return {"duration_s": round(duration, 3), "codec": audio.get("codec_name"),
            "sample_rate": int(audio.get("sample_rate") or 0),
            "channels": int(audio.get("channels") or 0)}


def _validate(path: Path, kind: str, expected: dict) -> dict:
    """Return technical evidence or fail; subjective checks stay pending."""
    if not path.is_file() or path.stat().st_size <= 0:
        raise ValueError("Output file is missing or empty")
    if kind not in _KINDS or path.suffix.lower() not in _KINDS[kind]:
        raise ValueError("Output type or extension is unsupported")
    if kind == "video":
        allowed = {"expected_duration_s", "expected_width", "expected_height",
                   "require_audio", "duration_tolerance_s"}
        if set(expected) - allowed:
            raise ValueError("Unsupported video output requirement")
        report = inspect_video(path, **expected)
        if not report["passed"]:
            failed = [row["id"] for row in report["checks"] if not row["passed"]]
            raise ValueError("Video QC failed: " + ", ".join(failed))
        return {"technical_status": "PASS", "video_qc": report,
                "needs_human_review": True}
    if kind == "image":
        if set(expected) - {"width", "height"}:
            raise ValueError("Unsupported image output requirement")
        try:
            with Image.open(path) as image:
                image.verify()
            with Image.open(path) as image:
                width, height, fmt = image.width, image.height, image.format
        except Exception as exc:
            raise ValueError("Image output cannot be decoded") from exc
        if expected.get("width") is not None and width != expected["width"]:
            raise ValueError("Image width differs from the output contract")
        if expected.get("height") is not None and height != expected["height"]:
            raise ValueError("Image height differs from the output contract")
        return {"technical_status": "PASS", "width": width, "height": height,
                "format": fmt, "needs_human_review": True}
    if kind == "audio":
        if set(expected) - {"minimum_duration_s"}:
            raise ValueError("Unsupported audio output requirement")
        metadata = _inspect_audio(path)
        if metadata["duration_s"] < float(expected.get("minimum_duration_s", 0)):
            raise ValueError("Audio duration is shorter than required")
        return {"technical_status": "PASS", **metadata, "needs_human_review": True}
    if expected:
        raise ValueError("This output kind has no configurable technical requirements")
    if kind == "text":
        try:
            text = path.read_text(encoding="utf-8-sig")
        except UnicodeError as exc:
            raise ValueError("Text output is not valid UTF-8") from exc
        if not text.strip():
            raise ValueError("Text output is blank")
        return {"technical_status": "PASS", "characters": len(text), "needs_human_review": True}
    if kind in {"json", "report"}:
        try:
            value = json.loads(path.read_text(encoding="utf-8-sig"))
        except (ValueError, UnicodeError) as exc:
            raise ValueError("JSON output is invalid") from exc
        if kind == "report" and (not isinstance(value, dict) or not value):
            raise ValueError("Report output must be a nonempty JSON object")
        if kind == "report":
            checks = value.get("checks")
            objective_pass = (value.get("status") == "PASS" and isinstance(checks, list)
                              and bool(checks) and all(isinstance(item, dict)
                              and item.get("status") in {"PASS", "SKIPPED"}
                              and (item.get("status") != "SKIPPED" or not item.get("required", True))
                              for item in checks))
            return {"technical_status": "PASS", "root_type": "dict",
                    "needs_human_review": not objective_pass, "qc_passed": objective_pass}
        return {"technical_status": "PASS", "root_type": type(value).__name__,
                "needs_human_review": True}
    with zipfile.ZipFile(path) as archive:
        if archive.testzip() is not None:
            raise ValueError("ZIP output has a corrupt member")
        for name in archive.namelist():
            member = Path(name)
            if member.is_absolute() or ".." in member.parts:
                raise ValueError("ZIP output contains an unsafe member path")
        count = len(archive.namelist())
    return {"technical_status": "PASS", "members": count, "needs_human_review": True}


def register_output(
    ctx, *, task_id: str, project_id: str, source: Path,
    logical_name: str, kind: str, source_input_ids=(), agent_id: str = "",
    tool: str = "", generation_settings: dict | None = None,
    provenance: dict | None = None, expected: dict | None = None,
) -> dict:
    """Validate and copy one existing local artifact into immutable version history."""
    task_id = _identifier(task_id, "Task ID")
    project_id = _identifier(project_id, "Project ID")
    logical_name = _identifier(logical_name, "Output name")
    source = Path(source).expanduser().resolve()
    data_root = Path(ctx.settings.data_dir).resolve()
    if not source.is_relative_to(data_root) or not source.is_file():
        raise ValueError("Output source must exist inside the local application data directory")
    if not isinstance(source_input_ids, (tuple, list)) or any(not isinstance(x, str) for x in source_input_ids):
        raise ValueError("Source input IDs must be a list of strings")
    generation_settings = generation_settings or {}
    provenance = provenance or {}
    expected = expected or {}
    for value in (generation_settings, provenance):
        if not isinstance(value, dict):
            raise ValueError("Output metadata must be structured objects")
        _no_credentials(value)
    validation = _validate(source, kind, expected)
    source_hash = _digest(source)
    with _LOCK:
        manifest = _read_manifest(ctx, project_id)
        versions = [int(item["version"]) for item in manifest["artifacts"]
                    if item.get("logical_name") == logical_name]
        version = max(versions, default=0) + 1
        output_id = uuid.uuid4().hex[:12]
        folder = _root(ctx, project_id) / "outputs" / logical_name
        folder.mkdir(parents=True, exist_ok=True)
        if not folder.resolve().is_relative_to(_root(ctx, project_id)):
            raise ValueError("Output folder escapes local project storage")
        destination = folder / f"v{version:04d}-{output_id}{source.suffix.lower()}"
        temporary = folder / f".{destination.name}.copying"
        if destination.exists() or temporary.exists():
            raise ValueError("Output version path already exists")
        free = shutil.disk_usage(folder).free
        if free < source.stat().st_size + 1_048_576:
            raise ValueError("Insufficient free storage for versioned output")
        try:
            shutil.copy2(source, temporary)
            if _digest(temporary) != source_hash:
                raise ValueError("Output changed during copy")
            os.replace(temporary, destination)
            record = {
                "output_id": output_id, "task_id": task_id, "project_id": project_id,
                "logical_name": logical_name, "kind": kind, "version": version,
                "path": str(destination), "filename": destination.name,
                "mime_type": mimetypes.guess_type(destination.name)[0] or "application/octet-stream",
                "size_bytes": destination.stat().st_size, "sha256": source_hash,
                "created_at": now(), "source_input_ids": list(source_input_ids),
                "agent_id": agent_id, "tool": tool, "skill_versions": {},
                "model_provider": {}, "generation_settings": generation_settings,
                "validation_status": "PASS", "validation": validation,
                "qc_status": "PASSED" if validation.get("qc_passed") else
                             "NEEDS_HUMAN_REVIEW" if validation["needs_human_review"] else "PENDING",
                "approval_status": "PENDING", "provenance": provenance,
            }
            manifest["artifacts"].append(record)
            _write_manifest(_manifest_path(ctx, project_id), manifest)
            return record
        except Exception:
            destination.unlink(missing_ok=True)
            raise
        finally:
            temporary.unlink(missing_ok=True)


def list_outputs(ctx, project_id: str, task_id: str | None = None) -> list[dict]:
    """List registration records; call the contract validator before delivery."""
    project_id = _identifier(project_id, "Project ID")
    if task_id is not None:
        task_id = _identifier(task_id, "Task ID")
    records = _read_manifest(ctx, project_id)["artifacts"]
    return [item for item in records if task_id is None or item["task_id"] == task_id]


def validate_output_contract(ctx, task_id: str, project_id: str,
                             requirements: list[dict]) -> dict:
    """Check latest registered versions and hashes against an explicit contract."""
    task_id = _identifier(task_id, "Task ID")
    project_id = _identifier(project_id, "Project ID")
    if not isinstance(requirements, list) or not requirements:
        raise ValueError("Output contract needs at least one requirement")
    records = list_outputs(ctx, project_id, task_id)
    checks = []
    for requirement in requirements:
        if not isinstance(requirement, dict):
            raise ValueError("Output requirement must be an object")
        if set(requirement) - {"logical_name", "name", "kind", "required", "require_qc", "require_approval"}:
            raise ValueError("Unknown output requirement field")
        if "name" in requirement and "logical_name" in requirement and requirement["name"] != requirement["logical_name"]:
            raise ValueError("Output requirement names disagree")
        name = _identifier(requirement.get("logical_name", requirement.get("name", "")), "Output name")
        kind = requirement.get("kind")
        if kind not in _KINDS:
            raise ValueError("Output requirement kind is unsupported")
        required = requirement.get("required", True)
        require_qc = requirement.get("require_qc", False)
        require_approval = requirement.get("require_approval", False)
        if any(type(value) is not bool for value in (required, require_qc, require_approval)):
            raise ValueError("Output requirement flags must be boolean")
        candidates = [item for item in records if item["logical_name"] == name]
        if not candidates:
            checks.append({"logical_name": name, "status": "FAIL" if required else "SKIPPED",
                           "code": "OUTPUT_MISSING" if required else "OPTIONAL_MISSING",
                           "detail": "Required output is missing" if required else "Optional output was not generated"})
            continue
        latest = max(candidates, key=lambda item: int(item["version"]))
        path = Path(latest["path"]).resolve()
        owned = path.is_relative_to(_root(ctx, project_id))
        intact = owned and path.is_file() and path.stat().st_size == latest["size_bytes"]
        if intact:
            intact = _digest(path) == latest["sha256"]
        status = "PASS" if intact and latest["kind"] == kind and latest["validation_status"] == "PASS" else "FAIL"
        code = "OUTPUT_VALID" if status == "PASS" else "OUTPUT_INVALID"
        if status == "PASS" and require_qc and latest["qc_status"] != "PASSED":
            status, code = "FAIL", "QC_NOT_APPROVED"
        if status == "PASS" and require_approval and latest["approval_status"] != "APPROVED":
            status, code = "FAIL", "OUTPUT_NOT_APPROVED"
        checks.append({"logical_name": name, "output_id": latest["output_id"],
                       "status": status, "code": code,
                       "detail": "Registered artifact is intact" if status == "PASS" else
                                 "Artifact, technical validation, QC, or approval requirement failed"})
    ready = all(row["status"] in {"PASS", "SKIPPED"} for row in checks)
    return {"task_id": task_id, "project_id": project_id,
            "status": "PASS" if ready else "FAIL", "ready": ready, "checks": checks,
            "checked_at": now()}
