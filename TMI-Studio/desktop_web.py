"""Frozen Windows entry point for the web UI (pywebview window)."""

from __future__ import annotations

import os
import sys
import traceback
from pathlib import Path


def main() -> int:
    home = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
    if getattr(sys, "frozen", False):
        local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "TrendMinttStudio"
        local.mkdir(parents=True, exist_ok=True)
        os.environ.setdefault("TMI_DATA_DIR", str(local / "data"))
        os.environ.setdefault("TMI_ENV_FILE", str(local / ".env"))
    tools = home / "tools"
    if tools.is_dir():
        os.environ["PATH"] = str(tools) + os.pathsep + os.environ.get("PATH", "")
    os.chdir(home)
    try:
        from tmi.webapp import main as web_main

        return web_main([]) or 0
    except Exception:
        log = home / "data" / "startup_error.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(traceback.format_exc(), encoding="utf-8")
        try:
            import tkinter.messagebox

            tkinter.messagebox.showerror("TMI Studio could not start", f"See {log} for details.")
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
