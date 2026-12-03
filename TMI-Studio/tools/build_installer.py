"""Build the TMI Studio Windows installer with Inno Setup (ISCC.exe) into releases/.

Usage: .venv\Scripts\python.exe tools\build_installer.py [--version 0.6.0]
Does not install Inno Setup; prints the winget command and exits 2 if it is missing.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
ISS = ROOT / "installer" / "TMIStudio.iss"
SOURCE = ROOT / "dist-web-complete" / "TMI Studio"
INSTALL_HINT = "winget install --id JRSoftware.InnoSetup --exact --source winget"


def find_iscc() -> str | None:
    found = shutil.which("ISCC.exe") or shutil.which("iscc")
    if found:
        return found
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"),
                 os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")):
        if base:
            p = Path(base) / "Inno Setup 6" / "ISCC.exe"
            if p.is_file():
                return str(p)
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    from tmi import __version__
    from tools.assemble_windows_release import validate_package

    ap.add_argument("--version", default=__version__)
    args = ap.parse_args(argv)
    if args.version != __version__:
        print(f"Installer version {args.version} differs from application {__version__}.", file=sys.stderr)
        return 4
    try:
        validate_package(SOURCE)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        print(f"Incomplete build: {error}\nRun tools\\assemble_windows_release.py first.", file=sys.stderr)
        return 3
    iscc = find_iscc()
    if not iscc:
        print("Inno Setup (ISCC.exe) not found. Install it with:\n  " + INSTALL_HINT, file=sys.stderr)
        return 2
    (ROOT / "releases").mkdir(exist_ok=True)
    cmd = [iscc, f"/DAppVersion={args.version}", f"/DSourceDir={SOURCE}", str(ISS)]
    print(" ".join(f'"{c}"' if " " in c else c for c in cmd))
    rc = subprocess.call(cmd)
    if rc == 0:
        installer = ROOT / "releases" / f"TrendMinttStudio-Setup-{args.version}.exe"
        print(f"Installer: {installer}")
        if installer.is_file():  # sidecar checksum the in-app updater verifies before launching (S14)
            import hashlib
            digest = hashlib.sha256(installer.read_bytes()).hexdigest()
            installer.with_name(installer.name + ".sha256").write_text(f"{digest}  {installer.name}\n",
                                                                         encoding="utf-8")
            print(f"SHA-256: {digest}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
