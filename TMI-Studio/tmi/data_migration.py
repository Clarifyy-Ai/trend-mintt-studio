"""Copy runtime data from the legacy ./data folder to the per-user data dir.

Never moves or deletes anything; the owner removes the old folder themselves.
"""

from __future__ import annotations

import shutil
from pathlib import Path


class MigrationError(RuntimeError):
    pass


def plan_migration(old: Path, new: Path) -> dict:
    old, new = Path(old), Path(new)
    files: list[dict] = []
    total = 0
    if old.is_dir():
        for path in sorted(old.rglob("*")):
            if path.is_file():
                size = path.stat().st_size
                total += size
                files.append({"path": str(path.relative_to(old)), "bytes": size})
    blocked = (new / "studio.db").exists()
    return {
        "source": str(old),
        "destination": str(new),
        "source_exists": old.is_dir(),
        "files": files,
        "file_count": len(files),
        "total_bytes": total,
        "destination_has_studio_db": blocked,
        "can_migrate": old.is_dir() and not blocked and old.resolve() != new.resolve(),
    }


def migrate(old: Path, new: Path, approved: bool = False) -> dict:
    plan = plan_migration(old, new)
    if not approved:
        return {**plan, "copied": 0, "status": "not_approved"}
    if not plan["source_exists"]:
        raise MigrationError(f"source data folder does not exist: {old}")
    if plan["destination_has_studio_db"]:
        raise MigrationError(f"destination already has studio.db; refusing to overwrite: {new}")
    if not plan["can_migrate"]:
        raise MigrationError("source and destination are the same folder")
    old, new = Path(old), Path(new)
    copied = 0
    for item in plan["files"]:
        src = old / item["path"]
        dst = new / item["path"]
        if dst.exists():
            continue  # never overwrite
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        copied += 1
    return {**plan, "copied": copied, "status": "copied"}
