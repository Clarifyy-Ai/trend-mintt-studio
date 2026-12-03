"""Assemble and verify a self-contained Windows folder from the PyInstaller build.

The PyInstaller onedir build contains Python, but its application resources live
beside the executable. This script copies only known runtime files into a new
folder; it never modifies an existing build, installation, or user profile.
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "dist-web" / "TMI Studio"
RELEASE = ROOT / "dist-web-complete" / "TMI Studio"
RESOURCE_DIRS = ("assets", "brand", "config", "docs", "skills")
ROOT_DOCS = ("README.md", "PRIVACY.md", "TERMS.md", "USER_GUIDE.md")
BROWSER_SRC = ROOT / "packaging" / "playwright-browsers"
# Third-party trees ship certificate material that is not an owner secret.
VENDOR_SCAN_SKIP = ("playwright-browsers/", "_internal/playwright/", "_internal/certifi/")
REQUIRED_FILES = (
    "TMI Studio.exe",
    "_internal/python311.dll",
    "_internal/tmi/web/dist/index.html",
    "_internal/tmi/web/static/index.html",
    "assets/fonts/NotoSansTelugu-Regular.ttf",
    "assets/vendor/fribidi/ucrt64/bin/libfribidi-0.dll",
    "brand/trend_mintt_icon.ico",
    "skills/documentary-production/SKILL.md",
    "tools/ffmpeg.exe",
    "tools/ffprobe.exe",
    "PRIVACY.md",
    "TERMS.md",
    "USER_GUIDE.md",
)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _ffmpeg_source(name: str) -> Path:
    found = shutil.which(name)
    if found:
        return Path(found).resolve()
    old = ROOT / "dist-v0414" / "TMI Studio 0.4.8" / "tools" / name
    if old.is_file():
        return old
    raise FileNotFoundError(f"{name} is missing. Install FFmpeg and put it on PATH before packaging.")


def _check_tool(path: Path) -> None:
    result = subprocess.run([str(path), "-version"], capture_output=True, text=True,
                            timeout=15, check=False)
    if result.returncode or not result.stdout.startswith(path.stem + " version "):
        raise RuntimeError(f"Invalid {path.name}: version check failed")


def validate_package(folder: Path) -> list[str]:
    missing = [name for name in REQUIRED_FILES if not (folder / name).is_file()]
    if missing:
        raise RuntimeError("Incomplete Windows package: " + ", ".join(missing))
    for name in ("ffmpeg.exe", "ffprobe.exe"):
        _check_tool(folder / "tools" / name)
    secret_names = {".env", "credentials.json", "token.json"}
    secret_suffixes = {".db", ".sqlite", ".pem", ".key", ".p12", ".pfx"}
    for path in folder.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(folder).as_posix()
        if path.name.lower() in secret_names:
            raise RuntimeError(f"Private file must not be shipped: {rel}")
        if any(rel.startswith(prefix) for prefix in VENDOR_SCAN_SKIP):
            continue
        if path.suffix.lower() in secret_suffixes:
            raise RuntimeError(f"Private file must not be shipped: {rel}")
    return list(REQUIRED_FILES)


def set_aside(release: Path) -> Path:
    """Rename an existing release folder to a timestamped .prev sibling (never deletes)."""
    import time
    target = release.with_name(f"{release.name}.prev-{time.strftime('%Y%m%d-%H%M%S')}")
    release.rename(target)
    return target


def assemble(build: Path = BUILD, release: Path = RELEASE, replace: bool = False) -> Path:
    if not (build / "TMI Studio.exe").is_file():
        raise FileNotFoundError(f"Build the web executable first: {build}")
    if release.exists() and replace:
        print(f"Previous release moved to: {set_aside(release)}")
    if release.exists():
        raise FileExistsError(f"Release folder already exists; inspect it before replacing: {release}")
    release.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(build, release)
    for name in RESOURCE_DIRS:
        src = ROOT / name
        if not src.is_dir():
            raise FileNotFoundError(f"Required source resource missing: {src}")
        shutil.copytree(src, release / name, dirs_exist_ok=True)
    for name in ROOT_DOCS:
        shutil.copy2(ROOT / name, release / name)
    tool_dir = release / "tools"
    tool_dir.mkdir(exist_ok=True)
    for name in ("ffmpeg.exe", "ffprobe.exe"):
        src = _ffmpeg_source(name)
        dst = tool_dir / name
        if dst.is_file():
            if _sha256(dst) != _sha256(src):
                raise RuntimeError(f"Built {name} differs from installed {src}; inspect versions")
        else:
            shutil.copy2(src, dst)
        if _sha256(dst) != _sha256(src):
            raise RuntimeError(f"Copy verification failed: {name}")
    _copy_playwright_browsers(release)
    validate_package(release)
    return release


def _copy_playwright_browsers(release: Path) -> None:
    """Copy a pre-staged Chromium, if the build downloaded one. Absence is allowed."""
    src = BROWSER_SRC
    if not src.is_dir():
        print("Playwright browsers were not staged. The app downloads Chromium on first use.")
        return
    try:
        builds = [p for p in src.iterdir() if p.is_dir() and p.name.startswith("chromium")]
    except OSError:
        builds = []
    if not builds:
        print(f"No Chromium build in {src}. The app downloads Chromium on first use.")
        return
    dst = release / "playwright-browsers"
    shutil.copytree(src, dst)
    print(f"Bundled Playwright browsers from {src}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="Validate the existing assembled folder")
    parser.add_argument("--replace", action="store_true",
                        help="Rename an existing release folder to a timestamped .prev folder first")
    args = parser.parse_args(argv)
    try:
        folder = RELEASE if args.check else assemble(replace=args.replace)
        checked = validate_package(folder)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        print(str(error), file=sys.stderr)
        return 1
    print(f"Verified Windows package: {folder} ({len(checked)} required files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
