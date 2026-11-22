"""Non-destructive episode project lifecycle and portable exports.

Archive only changes visibility state. A duplicate is a new draft that must
receive its own approvals. Exports omit credentials and local database state.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import uuid
import zipfile
from pathlib import Path

from tmi.errors import NotFound, TMIError
from tmi.pipeline import episode_paths, load_episode
from tmi.util import now, read_json, write_json


_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
_SECRET_NAMES = {"credentials.json", "token.json", "oauth_tokens.json"}
_SECRET_SUFFIXES = {".pem", ".key", ".p12", ".pfx", ".db", ".sqlite"}
_DUPLICATE_OMIT = {"package", "renders", "shorts", "costs.jsonl", "qc_report.json", "qc_report.md"}


def _id(value: str) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError("Episode ID must use 1–64 letters, digits, underscores, or hyphens")
    return value


def _root(ctx, episode_id: str) -> Path:
    return episode_paths(ctx.settings.data_dir, _id(episode_id))["root"]


def _private(relative: Path) -> bool:
    return any(part.lower().startswith(".env") or part.lower() in _SECRET_NAMES
               or Path(part).suffix.lower() in _SECRET_SUFFIXES
               for part in relative.parts)


def _safe_files(root: Path):
    """Yield files without following junctions or symlinks outside the project."""
    root_stat = root.lstat()
    if (stat.S_ISLNK(root_stat.st_mode) or
            getattr(root_stat, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)):
        raise TMIError("Project folder is a linked path")
    def fail(error):
        raise TMIError(f"Cannot inspect the complete project: {error}")

    for current, directories, filenames in os.walk(root, followlinks=False, onerror=fail):
        current_path = Path(current)
        for name in list(directories) + filenames:
            path = current_path / name
            mode = path.lstat().st_mode
            attrs = getattr(path.lstat(), "st_file_attributes", 0)
            if stat.S_ISLNK(mode) or attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0):
                raise TMIError(f"Project contains a linked path: {path.relative_to(root)}")
        for filename in sorted(filenames):
            path = current_path / filename
            relative = path.relative_to(root)
            if not _private(relative):
                yield path, relative


def set_episode_archived(ctx, episode_id: str, archived: bool) -> dict:
    """Archive or restore in place; no project media is moved or deleted."""
    _id(episode_id)
    record = load_episode(ctx, episode_id)
    record["archived"] = bool(archived)
    record["updated_at"] = now()
    write_json(_root(ctx, episode_id) / "episode.json", record)
    return {"episode_id": episode_id, "archived": record["archived"]}


def _rebase(value, old_root: str, new_root: str):
    if isinstance(value, dict):
        return {key: _rebase(item, old_root, new_root) for key, item in value.items()}
    if isinstance(value, list):
        return [_rebase(item, old_root, new_root) for item in value]
    if isinstance(value, str):
        for old, new in ((old_root, new_root), (old_root.replace("\\", "/"), new_root.replace("\\", "/"))):
            if value == old or value.startswith(old + os.sep) or value.startswith(old + "/"):
                return new + value[len(old):]
    return value


def duplicate_episode(ctx, source_id: str, new_id: str) -> dict:
    """Clone project inputs into a new draft; approvals and exports do not carry."""
    source = _root(ctx, source_id)
    target = _root(ctx, new_id)
    if source == target:
        raise ValueError("Choose a different ID for the duplicate")
    if not (source / "episode.json").is_file():
        raise NotFound(f"No episode '{source_id}'")
    if target.exists():
        raise TMIError(f"Episode '{new_id}' already exists")
    episodes = target.parent.resolve()
    episodes.mkdir(parents=True, exist_ok=True)
    staging = episodes / f".d-{uuid.uuid4().hex[:8]}"
    if not staging.resolve().is_relative_to(episodes):
        raise TMIError("Duplicate staging path is outside episode storage")
    files = list(_safe_files(source))
    try:
        staging.mkdir()
        for path, relative in files:
            if relative.parts[0] in _DUPLICATE_OMIT or relative.name in _DUPLICATE_OMIT:
                continue
            if relative.name.startswith("approval"):
                continue
            destination = staging / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            if path.suffix.lower() == ".json":
                try:
                    parsed = json.loads(path.read_text(encoding="utf-8"))
                except (ValueError, UnicodeError):
                    shutil.copy2(path, destination)
                else:
                    write_json(destination, _rebase(parsed, str(source), str(target)))
            else:
                shutil.copy2(path, destination)
        record = read_json(staging / "episode.json", default={}) or {}
        record.update({"id": new_id, "created_at": now(), "updated_at": now(),
                       "duplicated_from": source_id, "archived": False,
                       "publish_ready": False, "stages": {}, "requires_review_after_duplicate": True})
        write_json(staging / "episode.json", record)
        os.replace(staging, target)
    except Exception:
        if staging.exists() and staging.resolve().is_relative_to(episodes):
            shutil.rmtree(staging)
        raise
    return {"episode_id": new_id, "source_episode_id": source_id,
            "path": str(target), "requires_review": True}


def export_episode(ctx, episode_id: str, destination: Path) -> dict:
    """Write an atomic ZIP of project files with checksums; exclude secrets."""
    root = _root(ctx, episode_id)
    if not (root / "episode.json").is_file():
        raise NotFound(f"No episode '{episode_id}'")
    destination = Path(destination).expanduser().resolve()
    if destination.suffix.lower() != ".zip":
        raise ValueError("Export destination must end in .zip")
    if destination.is_relative_to(root.resolve()):
        raise ValueError("Export destination must be outside the project folder")
    if destination.exists():
        raise TMIError("Export destination already exists; choose a new filename")
    files = list(_safe_files(root))
    if not files:
        raise TMIError("Episode has no files to export")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".partial")
    if temporary.exists():
        raise TMIError("An unfinished export with this name already exists")
    manifest = {"format": "tmi-episode-export-1", "episode_id": episode_id,
                "created_at": now(), "files": []}
    try:
        with zipfile.ZipFile(temporary, "x", compression=zipfile.ZIP_DEFLATED,
                             allowZip64=True) as archive:
            for path, relative in files:
                with path.open("rb") as handle:
                    digest = hashlib.file_digest(handle, "sha256").hexdigest()
                manifest["files"].append({"path": relative.as_posix(), "size": path.stat().st_size,
                                          "sha256": digest})
                archive.write(path, relative.as_posix())
            archive.writestr("export_manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
    return {"episode_id": episode_id, "path": str(destination),
            "files": len(manifest["files"]), "bytes": destination.stat().st_size}
