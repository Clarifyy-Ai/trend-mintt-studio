"""Create a reproducible, credential-free source release archive."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tmi import __version__  # noqa: E402

FOLDERS = ("tmi", "pipeline", "tests", "reference", "config", "brand", "assets", "docs", "tools", "installer")
FILES = ("desktop_app.py", "desktop_web.py", "TMI Studio.spec", "tmi.py", "setup.bat", "run_tmi.bat", "update.bat", "test_windows.bat",
         "requirements.txt", "pyproject.toml", "README.md", "CHANGELOG.md", ".env.example")
SKIP_DIRS = {"__pycache__", ".pytest_cache", ".git", ".venv", "data", "dist", "build"}
SKIP_SUFFIXES = {".pyc", ".db", ".sqlite", ".pem", ".key", ".p12", ".pfx"}


def _eligible(path: Path) -> bool:
    relative = path.relative_to(ROOT)
    if any(part in SKIP_DIRS or part.startswith("dist-") or part.startswith("build-")
           for part in relative.parts):
        return False
    if path.is_symlink() or not path.is_file():
        return False
    if path.name.startswith(".env") and path.name != ".env.example":
        return False
    if path.suffix.lower() in SKIP_SUFFIXES or path.name.lower() in {"credentials.json", "token.json"}:
        return False
    return True


def build() -> Path:
    release = ROOT / "releases" / f"TMI-Studio-{__version__}-source.zip"
    release.parent.mkdir(parents=True, exist_ok=True)
    temporary = release.with_suffix(".zip.partial")
    if temporary.exists():
        raise RuntimeError(f"Unfinished archive exists: {temporary}")
    paths = [ROOT / name for name in FILES if _eligible(ROOT / name)]
    for folder_name in FOLDERS:
        folder = ROOT / folder_name
        if folder.is_dir():
            paths.extend(path for path in folder.rglob("*") if _eligible(path))
    paths = sorted(set(paths), key=lambda path: path.relative_to(ROOT).as_posix())
    manifest = {"format": "tmi-source-release-1", "version": __version__, "files": []}
    try:
        with zipfile.ZipFile(temporary, "x", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
            for path in paths:
                relative = path.relative_to(ROOT).as_posix()
                with path.open("rb") as source:
                    digest = hashlib.file_digest(source, "sha256").hexdigest()
                archive.write(path, relative)
                manifest["files"].append({"path": relative, "bytes": path.stat().st_size, "sha256": digest})
            archive.writestr("release_manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        os.replace(temporary, release)
    finally:
        temporary.unlink(missing_ok=True)
    return release


if __name__ == "__main__":
    print(build())
