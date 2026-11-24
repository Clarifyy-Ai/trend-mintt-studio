"""Local/network-folder update check (no internet download, user-initiated only).

Looks for releases named TMI-Studio-Setup-<version>.exe in TMI_UPDATE_DIR (default:
<install dir>/../releases is NOT assumed; the folder must be configured) and offers
the newest one if it is newer than the running app.
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from tmi import __version__

INSTALLER_RE = re.compile(r"^TMI-Studio-Setup-(\d+)\.(\d+)\.(\d+)\.exe$", re.IGNORECASE)


def parse_version(text: str) -> tuple[int, int, int] | None:
    m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", (text or "").strip())
    return tuple(int(x) for x in m.groups()) if m else None  # type: ignore[return-value]


def is_newer(candidate: str, current: str) -> bool:
    a, b = parse_version(candidate), parse_version(current)
    return bool(a and b and a > b)


def update_dir() -> Path | None:
    raw = os.environ.get("TMI_UPDATE_DIR", "").strip()
    if not raw:
        return None
    path = Path(raw).expanduser()
    return path if path.is_dir() else None


def find_installers(folder: Path) -> list[tuple[tuple[int, int, int], Path]]:
    out = []
    for p in folder.iterdir():
        m = INSTALLER_RE.match(p.name)
        if m and p.is_file() and not p.is_symlink():
            out.append((tuple(int(x) for x in m.groups()), p))
    return sorted(out, reverse=True)


def check(current: str = __version__, folder: Path | None = None) -> dict:
    folder = folder if folder is not None else update_dir()
    if folder is None:
        return {"current": current, "configured": False, "available": False,
                "message": "Set TMI_UPDATE_DIR to a folder containing TMI-Studio-Setup-<version>.exe."}
    found = find_installers(folder)
    if not found:
        return {"current": current, "configured": True, "available": False, "message": "No installers found."}
    ver, path = found[0]
    latest = ".".join(map(str, ver))
    return {"current": current, "configured": True, "latest": latest, "file": path.name,
            "size": path.stat().st_size, "available": is_newer(latest, current),
            "message": f"Version {latest} available." if is_newer(latest, current) else "You are up to date."}


def validate_installer(name: str, folder: Path | None = None, current: str = __version__) -> Path:
    """Return the installer path only if `name` is a plain, newer installer file inside the folder."""
    folder = folder if folder is not None else update_dir()
    if folder is None:
        raise ValueError("Update folder is not configured")
    m = INSTALLER_RE.match(name or "")
    if not m or name != Path(name).name:
        raise ValueError("Invalid installer file name")
    path = (folder / name).resolve()
    if path.parent != folder.resolve() or not path.is_file() or path.is_symlink():
        raise ValueError("Installer not found in the update folder")
    if not is_newer(".".join(m.groups()), current):
        raise ValueError("Installer is not newer than the running version")
    return path


def launch(name: str, folder: Path | None = None) -> dict:
    path = validate_installer(name, folder)
    subprocess.Popen([str(path)], close_fds=True)  # Inno Setup wizard; user confirms inside it
    return {"launched": path.name}
