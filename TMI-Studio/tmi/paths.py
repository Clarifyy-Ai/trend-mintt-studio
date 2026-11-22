"""Cross-platform locations. Runtime data never sits next to source by accident."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def project_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def data_dir(root: Path | None = None) -> Path:
    override = os.environ.get("TMI_DATA_DIR")
    if override:
        return Path(override).expanduser().resolve()
    return (root or project_root()) / "data"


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
