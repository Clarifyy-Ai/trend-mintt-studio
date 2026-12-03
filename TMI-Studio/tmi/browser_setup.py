"""Playwright Chromium for source checkouts and frozen Windows builds.

The packaged app does not ask anyone to install Python. Chromium is used from a
copy shipped beside the executable when the build included one. Otherwise it is
downloaded into a writable folder on first use. A failure is reported and the
rest of the application still starts.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path

from tmi import paths

_LOCK = threading.Lock()


def chromium_present(root: Path | None) -> bool:
    if root is None:
        return False
    try:
        return root.is_dir() and any(p.is_dir() and p.name.startswith("chromium") for p in root.iterdir())
    except OSError:
        return False


def default_user_root(environ: dict | None = None) -> Path:
    """Folder that owns the writable browser cache (sibling of the data directory)."""
    env = os.environ if environ is None else environ
    override = (env.get("TMI_DATA_DIR") or "").strip()
    if override:
        return Path(override).expanduser().resolve().parent
    return paths.user_data_dir(env).parent


def select_browser_dir(install: Path, user_root: Path, environ: dict, *,
                       frozen: bool, ignore_bundled: bool = False) -> tuple[Path, str]:
    """Pick a browser directory without creating it.

    ``env`` is an explicit PLAYWRIGHT_BROWSERS_PATH. ``bundled`` is the copy next
    to the executable. ``user`` is the per-user cache. ``default`` is Playwright's
    own cache, used for an unpackaged checkout so a normal ``playwright install``
    stays visible.
    """
    override = (environ.get("PLAYWRIGHT_BROWSERS_PATH") or "").strip()
    if override and override != "0":
        return Path(override), "env"
    bundled = install / "playwright-browsers"
    if not ignore_bundled and chromium_present(bundled):
        return bundled, "bundled"
    user = user_root / "ms-playwright"
    if frozen or environ.get("TMI_DATA_DIR") or ignore_bundled or chromium_present(user):
        return user, "user"
    local = environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / "ms-playwright", "default"
    home = environ.get("HOME") or environ.get("USERPROFILE")
    if home:
        return Path(home) / ".cache" / "ms-playwright", "default"
    return user, "user"


def apply_browser_env(install: Path | None = None, user_root: Path | None = None) -> Path:
    """Point Playwright at the directory select_browser_dir chose."""
    install = install or paths.project_root()
    root = user_root if user_root is not None else default_user_root()
    chosen, _source = select_browser_dir(
        install, root, os.environ, frozen=bool(getattr(sys, "frozen", False)))
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(chosen)
    return chosen


def downloads_allowed() -> bool:
    if os.environ.get("TMI_ALLOW_BROWSER_DOWNLOAD") == "1":
        return True
    if os.environ.get("TMI_SKIP_BROWSER_SETUP") == "1":
        return False
    if "pytest" in sys.modules or os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    return True


def install_help(kind: str) -> str:
    """What to tell a person when browser automation is not ready."""
    frozen = bool(getattr(sys, "frozen", False))
    if kind == "playwright":
        if frozen:
            return "Can't control a browser yet — this install is missing Playwright. The rest of Trend Mintt Studio still runs."
        return "Can't control a browser yet — run: pip install playwright && python -m playwright install chromium"
    if frozen:
        return ("Can't control a browser yet — Chromium downloads on first use into "
                "%LOCALAPPDATA%\\TrendMinttStudio\\ms-playwright (or beside a custom TMI_DATA_DIR). "
                "If it does not appear, check the network and the log in the data folder. "
                "The rest of Trend Mintt Studio still runs.")
    return "Can't control a browser yet — run: python -m playwright install chromium"


def driver_node_and_cli() -> tuple[Path, Path] | None:
    """Locate the Playwright node driver, including inside a PyInstaller payload."""
    roots: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        roots.append(Path(meipass))
    roots.append(paths.project_root() / "_internal")
    roots.append(paths.project_root())
    try:
        import playwright

        roots.append(Path(playwright.__file__).resolve().parent)
    except Exception:
        pass
    node_name = "node.exe" if os.name == "nt" else "node"
    seen: set[Path] = set()
    for root in roots:
        for driver in (root / "playwright" / "driver", root / "driver"):
            if driver in seen:
                continue
            seen.add(driver)
            node = driver / node_name
            cli = driver / "package" / "cli.js"
            if node.is_file() and cli.is_file():
                return node, cli
    return None


def _log(message: str) -> None:
    try:
        log = paths.data_dir() / "logs" / "playwright.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as handle:
            handle.write(message.rstrip() + "\n")
    except OSError:
        pass


def ensure_chromium(*, ignore_bundled: bool = False, timeout: int = 900) -> dict:
    """Make sure Chromium is on disk. Never raises. Does not download under pytest."""
    with _LOCK:
        install = paths.project_root()
        user_root = default_user_root()
        chosen, source = select_browser_dir(
            install, user_root, os.environ,
            frozen=bool(getattr(sys, "frozen", False)), ignore_bundled=ignore_bundled)
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(chosen)
        if chromium_present(chosen):
            return {"ok": True, "path": str(chosen), "source": source, "downloaded": False,
                    "detail": "Chromium is installed."}
        if not downloads_allowed():
            detail = install_help("chromium")
            _log(detail)
            return {"ok": False, "path": str(chosen), "source": source, "downloaded": False, "detail": detail}
        if source == "bundled":
            chosen = user_root / "ms-playwright"
            source = "user"
            os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(chosen)
            if chromium_present(chosen):
                return {"ok": True, "path": str(chosen), "source": source, "downloaded": False,
                        "detail": "Chromium is installed."}
        found = driver_node_and_cli()
        if found is None:
            detail = ("The Playwright driver is not in this install, so Chromium cannot be downloaded. "
                      + install_help("playwright"))
            _log(detail)
            return {"ok": False, "path": str(chosen), "source": source, "downloaded": False, "detail": detail}
        node, cli = found
        try:
            chosen.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            detail = f"Could not create the browser folder {chosen} ({exc})."
            _log(detail)
            return {"ok": False, "path": str(chosen), "source": source, "downloaded": False, "detail": detail}
        _log(f"Downloading Chromium into {chosen}")
        try:
            proc = subprocess.run(
                [str(node), str(cli), "install", "chromium"],
                cwd=str(node.parent),
                env=os.environ.copy(),
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            detail = "Downloading Chromium took too long. Check the network and try the browser tool again."
            _log(detail)
            return {"ok": False, "path": str(chosen), "source": source, "downloaded": False, "detail": detail}
        except OSError as exc:
            detail = f"Could not start the Chromium download ({exc})."
            _log(detail)
            return {"ok": False, "path": str(chosen), "source": source, "downloaded": False, "detail": detail}
        if chromium_present(chosen):
            _log(f"Chromium is ready in {chosen}")
            return {"ok": True, "path": str(chosen), "source": source, "downloaded": True,
                    "detail": "Chromium downloaded."}
        tail = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip()[-500:]
        detail = "Chromium could not be downloaded. Browser tools stay off until the download succeeds."
        if tail:
            detail = f"{detail} {tail}"
        _log(detail)
        return {"ok": False, "path": str(chosen), "source": source, "downloaded": False, "detail": detail}


def start_browser_setup() -> None:
    """Download Chromium in the background. The window does not wait."""
    threading.Thread(target=ensure_chromium, name="tmi-chromium", daemon=True).start()
