"""First-run status, the shipped user guide, and a local self-test.

Nothing here calls a paid API. Keys stay in the existing settings vault.
"""

from __future__ import annotations

import shutil
from datetime import datetime, timezone
from pathlib import Path

from tmi import __version__
from tmi.paths import resource_path

ONBOARDING_KEY = "onboarding_complete"
SELF_TEST_KEY = "last_self_test"


def guide_markdown() -> str:
    path = resource_path("USER_GUIDE.md")
    if path.is_file():
        return path.read_text(encoding="utf-8")
    return (
        "# Trend Mintt Studio\n\n"
        "The user guide was not packaged with this build. "
        "It is `USER_GUIDE.md` next to the application.\n"
    )


def runtime_checks(data_dir: Path) -> list[dict]:
    """Local checks. Missing FFmpeg or Chromium does not stop the app."""
    data_dir = Path(data_dir)
    writable = False
    detail = ""
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        probe = data_dir / ".write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        writable = True
    except OSError as exc:
        detail = type(exc).__name__
    checks = [
        {"id": "data_dir", "label": "Data folder", "ok": writable, "required": True,
         "detail": str(data_dir) if writable else f"Cannot write to {data_dir} ({detail})"},
        {"id": "database", "label": "SQLite database", "ok": (data_dir / "studio.db").is_file(),
         "required": True, "detail": str(data_dir / "studio.db")},
    ]
    for tool in ("ffmpeg", "ffprobe"):
        found = shutil.which(tool)
        checks.append({
            "id": tool, "label": tool, "ok": bool(found), "required": False,
            "detail": found or f"{tool} was not found. Video render and some edits stay unavailable.",
        })
    from tmi.tools.capabilities import chromium_installed

    has_browser = chromium_installed()
    checks.append({
        "id": "chromium", "label": "Chromium for browser tools", "ok": has_browser, "required": False,
        "detail": "Installed." if has_browser else
        "Not installed yet. The app downloads it the first time a browser tool is used, or you can skip browser tools.",
    })
    return checks


def read_status(db) -> dict:
    done = (db.state_get(ONBOARDING_KEY) or "") == "1"
    return {
        "version": __version__,
        "onboarding_complete": done,
        "data_dir": str(db.path.parent),
        "log_dir": str(db.path.parent / "logs"),
        "quarantined_database": str(db.quarantined) if getattr(db, "quarantined", None) else None,
        "pre_upgrade_backup": getattr(db, "pre_upgrade_backup", None),
        "checks": runtime_checks(db.path.parent),
        "last_self_test": db.state_get(SELF_TEST_KEY),
    }


def complete_onboarding(db) -> dict:
    db.state_set(ONBOARDING_KEY, "1")
    return read_status(db)


def self_test(db) -> dict:
    """Write and read one row. This does not call a provider and does not spend money."""
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    db.state_set(SELF_TEST_KEY, stamp)
    got = db.state_get(SELF_TEST_KEY)
    checks = runtime_checks(db.path.parent)
    required_ok = all(item["ok"] for item in checks if item["required"])
    return {"ok": got == stamp and required_ok, "at": stamp, "checks": checks, "read_back": got == stamp}


def open_logs_folder(path: Path) -> str:
    """Open the logs directory in the system file browser. Returns the path."""
    import os
    import subprocess
    import sys

    path.mkdir(parents=True, exist_ok=True)
    target = str(path)
    if sys.platform == "win32":
        os.startfile(target)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", target])  # noqa: S603
    else:
        subprocess.Popen(["xdg-open", target])  # noqa: S603
    return target
