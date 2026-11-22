"""Build the TMI Studio Windows installer with Inno Setup (ISCC.exe) into releases/.

Usage: .venv\Scripts\python.exe tools\build_installer.py [--version 0.5.0]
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
ISS = ROOT / "installer" / "TMIStudio.iss"
SOURCE = ROOT / "dist-web" / "TMI Studio"
EXTRAS = ROOT / "dist-v0414" / "TMI Studio 0.4.8"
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
    ap.add_argument("--version", default="0.6.0")
    args = ap.parse_args(argv)
    iscc = find_iscc()
    if not iscc:
        print("Inno Setup (ISCC.exe) not found. Install it with:\n  " + INSTALL_HINT, file=sys.stderr)
        return 2
    if not (SOURCE / "TMI Studio.exe").is_file():
        print(f"Missing build: {SOURCE}\TMI Studio.exe (build the web exe first).", file=sys.stderr)
        return 3
    (ROOT / "releases").mkdir(exist_ok=True)
    cmd = [iscc, f"/DAppVersion={args.version}", f"/DSourceDir={SOURCE}", f"/DExtrasDir={EXTRAS}", str(ISS)]
    print(" ".join(f'"{c}"' if " " in c else c for c in cmd))
    rc = subprocess.call(cmd)
    if rc == 0:
        print(f"Installer: {ROOT / 'releases' / f'TMI-Studio-Setup-{args.version}.exe'}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
