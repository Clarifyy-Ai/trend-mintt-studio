"""PyInstaller runtime hook: a windowed build has no console handles.

Imported by the bootloader before desktop_web.py. Keep this file on the
standard library only.
"""

from __future__ import annotations

import os
import sys

if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
