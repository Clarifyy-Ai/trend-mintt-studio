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
RESOURCE_DIRS = ("assets", "brand", "config", "docs")
ROOT_DOCS = ("README.md", "PRIVACY.md", "TERMS.md")
REQUIRED_FILES = (
    "TMI Studio.exe",
    "_internal/python311.dll",
    "assets/fonts/NotoSansTelugu-Regular.ttf",
    "assets/vendor/fribidi/ucrt64/bin/libfribidi-0.dll",
    "brand/trend_mintt_icon.ico",
    "tools/ffmpeg.exe",
    "tools/ffprobe.exe",
    "PRIVACY.md",
    "TERMS.md",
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
    for path in folder.rglob("*"):
        if path.relative_to(folder).as_posix() == "_internal/certifi/cacert.pem":
            continue  # Public CA bundle shipped by certifi, not an owner credential.
        if path.is_file() and (path.name.lower() in {".env", "credentials.json", "token.json"}
                               or path.suffix.lower() in {".db", ".sqlite", ".pem", ".key", ".p12", ".pfx"}):
            raise RuntimeError(f"Private file must not be shipped: {path.relative_to(folder)}")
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
    validate_package(release)
    return release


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
