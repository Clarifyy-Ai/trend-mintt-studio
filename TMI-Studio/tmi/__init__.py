"""Trend Mintt Studio — local Telugu documentary production desk."""

from __future__ import annotations

import os
import sys
from pathlib import Path

__version__ = "0.4.14"


def _load_telugu_layout_dependency() -> None:
    """Expose bundled FriBiDi before Pillow checks RAQM on Windows."""
    if os.name != "nt":
        return
    base = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
    dll = base / "assets" / "vendor" / "fribidi" / "ucrt64" / "bin" / "libfribidi-0.dll"
    if dll.is_file():
        import ctypes

        # Keep both handles alive for the lifetime of the process. Pillow's
        # Windows wheel loads FriBiDi dynamically when RAQM is first queried.
        global _fribidi_directory, _fribidi_library
        _fribidi_directory = os.add_dll_directory(str(dll.parent))
        _fribidi_library = ctypes.WinDLL(str(dll))


_load_telugu_layout_dependency()
