"""Frozen Windows entry point for the web UI (pywebview window)."""

from __future__ import annotations

import os
import sys
import traceback
from pathlib import Path


def main() -> int:
    import multiprocessing

    multiprocessing.freeze_support()
    home = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
    if getattr(sys, "frozen", False):
        local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "TrendMinttStudio"
        if not (os.environ.get("TMI_DATA_DIR") and os.environ.get("TMI_ENV_FILE")):
            local.mkdir(parents=True, exist_ok=True)
        os.environ.setdefault("TMI_DATA_DIR", str(local / "data"))
        os.environ.setdefault("TMI_ENV_FILE", str(local / ".env"))
    tools = home / "tools"
    if tools.is_dir():
        os.environ["PATH"] = str(tools) + os.pathsep + os.environ.get("PATH", "")
    os.chdir(home)
    log_dir = Path(os.environ.get("TMI_DATA_DIR") or home / "data") / "logs"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        import faulthandler

        crash = open(log_dir / "crash.log", "a", encoding="utf-8")  # noqa: SIM115 - lives for the process
        faulthandler.enable(crash)

        def _hook(kind, value, tb):
            from datetime import datetime

            text = "".join(traceback.format_exception(kind, value, tb))
            try:
                from tmi.redact import redact
                text = redact(text)
            except Exception:
                pass
            crash.write("\n--- " + datetime.now().isoformat(timespec="seconds") + " ---\n" + text)
            crash.flush()

        sys.excepthook = _hook
    except OSError:
        pass
    try:
        from tmi.browser_setup import apply_browser_env, chromium_present, start_browser_setup

        browser_root = apply_browser_env()
        auto = (getattr(sys, "frozen", False) and os.environ.get("TMI_WEB_HEADLESS") != "1"
                and os.environ.get("TMI_SKIP_BROWSER_SETUP") != "1")
        if auto and not chromium_present(browser_root):
            start_browser_setup()
    except Exception:
        try:
            (log_dir / "browser_setup.log").write_text(traceback.format_exc(), encoding="utf-8")
        except OSError:
            pass
    try:
        from tmi.webapp import main as web_main

        args: list[str] = []
        if os.environ.get("TMI_WEB_PORT", "").isdigit():  # fixed port for install verification
            args += ["--port", os.environ["TMI_WEB_PORT"]]
        if os.environ.get("TMI_WEB_HEADLESS") == "1":
            args.append("--headless")
        if "--background" in sys.argv[1:]:  # start-with-Windows (tray only, window hidden)
            args.append("--background")
        return web_main(args) or 0
    except Exception:
        log = log_dir / "startup_error.log"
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
