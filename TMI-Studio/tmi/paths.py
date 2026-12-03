"""Cross-platform locations. Runtime data never sits next to source by accident."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def project_root() -> Path:
    """Source checkout, or the folder that contains the frozen executable.

    Writable data does not live here. Use data_dir().
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def bundle_dir() -> Path:
    """PyInstaller payload (``_internal`` / ``sys._MEIPASS``), else the source checkout."""
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass)
    return project_root()


def resource_path(*parts: str) -> Path:
    """Locate a read-only resource shipped beside the exe or inside the frozen bundle.

    The install directory wins when the file was copied there (assets, brand, skills).
    Otherwise the PyInstaller bundle is used (frontend build, migrations).
    """
    rel = Path(*parts)
    installed = project_root() / rel
    bundled = bundle_dir() / rel
    if installed.exists():
        return installed
    if bundled.exists():
        return bundled
    return installed


APP_DIR_NAME = "TrendMinttStudio"

_SYNC_SEGMENTS = ("onedrive", "dropbox", "google drive", "googledrive", "my drive",
                  "icloud drive", "iclouddrive", "mobile documents", "com~apple~clouddocs", "box sync")


def user_data_dir(environ: dict | None = None, platform: str | None = None) -> Path:
    """OS per-user data dir for runtime data (never inside a synced source checkout)."""
    env = os.environ if environ is None else environ
    plat = platform or sys.platform
    home = Path(env.get("USERPROFILE") or env.get("HOME") or Path.home())
    if plat.startswith("win"):
        base = Path(env.get("LOCALAPPDATA") or home / "AppData" / "Local")
    elif plat == "darwin":
        base = home / "Library" / "Application Support"
    else:
        base = Path(env.get("XDG_DATA_HOME") or home / ".local" / "share")
    return base / APP_DIR_NAME / "data"


def legacy_data_dir() -> Path:
    """Where older builds kept data: ./data inside the source folder."""
    return project_root() / "data"


def data_dir(root: Path | None = None) -> Path:
    """Runtime data dir. TMI_DATA_DIR wins; an explicit non-project root keeps root/data
    (tests, portable installs); otherwise the OS user data dir."""
    override = os.environ.get("TMI_DATA_DIR")
    if override:
        return Path(override).expanduser().resolve()
    if root is not None:
        try:
            same = Path(root).resolve() == project_root().resolve()
        except OSError:
            same = False
        if not same:
            return Path(root) / "data"
    return user_data_dir()


def is_synced_path(path: Path | str, environ: dict | None = None) -> bool:
    """True if path lies in a cloud-synced folder (OneDrive, Dropbox, Google Drive, iCloud)."""
    env = os.environ if environ is None else environ
    try:
        p = Path(path).expanduser().resolve()
    except OSError:
        p = Path(path).expanduser().absolute()
    text = str(p).replace("\\", "/").lower()
    for var in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        root = env.get(var)
        if root:
            r = str(Path(root)).replace("\\", "/").lower().rstrip("/")
            if r and (text == r or text.startswith(r + "/")):
                return True
    for part in (seg.lower() for seg in p.parts):
        if part.startswith("onedrive") or part.startswith("dropbox"):
            return True
        if part in _SYNC_SEGMENTS:
            return True
    return False


def episode_dir(root_data: Path, episode_id: str) -> Path:
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in episode_id.strip())
    if not safe:
        raise ValueError("episode id is empty")
    return root_data / "episodes" / safe


def font_regular(root: Path | None = None) -> Path:
    return (root or project_root()) / "assets" / "fonts" / "NotoSansTelugu-Regular.ttf"


def font_bold(root: Path | None = None) -> Path:
    return (root or project_root()) / "assets" / "fonts" / "NotoSansTelugu-Bold.ttf"


def font_latin(root: Path | None = None) -> Path:
    return (root or project_root()) / "assets" / "fonts" / "DejaVuSans.ttf"


def font_latin_bold(root: Path | None = None) -> Path:
    return (root or project_root()) / "assets" / "fonts" / "DejaVuSans-Bold.ttf"


def brand_logo(root: Path | None = None) -> Path | None:
    base = (root or project_root()) / "brand"
    for name in ("TMi_logo_white_transparent.png", "TMi_logo_original.png"):
        path = base / name
        if path.is_file():
            return path
    return None
