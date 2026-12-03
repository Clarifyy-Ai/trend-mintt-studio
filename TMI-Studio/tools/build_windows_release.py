"""Build the Windows app folder and the Inno Setup installer.

Run from a Windows machine, after Python 3.11, Node.js, FFmpeg and Inno Setup 6
are installed. See BUILDING.md.

    .venv\\Scripts\\python.exe tools\\build_windows_release.py

The installer is written to releases/TrendMinttStudio-Setup-<version>.exe.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.assemble_windows_release import assemble  # noqa: E402
from tools.build_installer import INSTALL_HINT, find_iscc, main as build_installer  # noqa: E402


def _npm(args: list[str]) -> None:
    print("+", " ".join(args))
    if os.name == "nt":
        rc = subprocess.call(" ".join(args), cwd=ROOT / "frontend", shell=True)
    else:
        rc = subprocess.call(args, cwd=ROOT / "frontend")
    if rc != 0:
        raise SystemExit(f"Frontend command failed: {' '.join(args)}")


def build_frontend() -> None:
    if shutil.which("npm") is None:
        raise SystemExit("npm was not found. Install Node.js 20 or newer, then rerun this script.")
    _npm(["npm", "ci"])
    _npm(["npm", "run", "build"])
    index = ROOT / "tmi" / "web" / "dist" / "index.html"
    if not index.is_file():
        raise SystemExit(f"Frontend build did not produce {index}")


def stage_browsers() -> None:
    """Download Chromium into packaging/playwright-browsers. A failure is not fatal."""
    dest = ROOT / "packaging" / "playwright-browsers"
    dest.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["PLAYWRIGHT_BROWSERS_PATH"] = str(dest)
    print(f"+ playwright install chromium -> {dest}")
    rc = subprocess.call([sys.executable, "-m", "playwright", "install", "chromium"], env=env)
    if rc != 0:
        print("WARNING: playwright install chromium failed. The installed app downloads Chromium on first use.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build TrendMinttStudio-Setup-<version>.exe")
    parser.add_argument("--skip-frontend", action="store_true", help="Use the existing tmi/web/dist build")
    parser.add_argument("--skip-browsers", action="store_true",
                        help="Do not download Chromium; first launch can download it")
    args = parser.parse_args(argv)

    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        raise SystemExit("ffmpeg and ffprobe must be on PATH. See BUILDING.md.")
    if find_iscc() is None:
        raise SystemExit("Inno Setup (ISCC.exe) was not found.\n  " + INSTALL_HINT)
    if not args.skip_frontend:
        build_frontend()
    elif not (ROOT / "tmi" / "web" / "dist" / "index.html").is_file():
        raise SystemExit("tmi/web/dist/index.html is missing. Build the frontend or drop --skip-frontend.")
    if not args.skip_browsers:
        stage_browsers()

    cmd = [sys.executable, "-m", "PyInstaller", "TMI Studio.spec", "--noconfirm", "--clean",
           "--distpath", "dist-web", "--workpath", "build-web"]
    print("+", " ".join(cmd))
    rc = subprocess.call(cmd, cwd=ROOT)
    if rc != 0:
        return rc
    assemble(replace=True)
    return build_installer()


if __name__ == "__main__":
    raise SystemExit(main())
