"""Local/network-folder update check (no internet download, user-initiated only).

Looks for TrendMinttStudio-Setup-<version>.exe in TMI_UPDATE_DIR. Older folders
may still use TMI-Studio-Setup-<version>.exe. The folder must be configured;
the install directory's sibling releases folder is not assumed. Offers the newest
installer that is newer than the running app.

Before launching (SECURITY_AUDIT S14) the installer must match the SHA-256 in its sidecar
``<installer>.sha256`` (written by tools/build_installer.py), and its Authenticode signature is
checked when PowerShell is available: a present-but-invalid signature is always refused; an unsigned
installer is refused only when TMI_UPDATE_REQUIRE_SIGNATURE=1 (the project has no signing cert yet).
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path

from tmi import __version__

# The public installer is TrendMinttStudio-Setup-<version>.exe. Older local
# update folders still use the TMI-Studio-Setup- prefix.
INSTALLER_RE = re.compile(
    r"^(?:TMI-Studio-Setup|TrendMinttStudio-Setup)-(\d+)\.(\d+)\.(\d+)\.exe$",
    re.IGNORECASE,
)


def parse_version(text: str) -> tuple[int, int, int] | None:
    m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", (text or "").strip())
    return tuple(int(x) for x in m.groups()) if m else None  # type: ignore[return-value]


def is_newer(candidate: str, current: str) -> bool:
    a, b = parse_version(candidate), parse_version(current)
    return bool(a and b and a > b)


def update_dir() -> Path | None:
    raw = os.environ.get("TMI_UPDATE_DIR", "").strip()
    if not raw:
        return None
    path = Path(raw).expanduser()
    return path if path.is_dir() else None


def find_installers(folder: Path) -> list[tuple[tuple[int, int, int], Path]]:
    out = []
    for p in folder.iterdir():
        m = INSTALLER_RE.match(p.name)
        if m and p.is_file() and not p.is_symlink():
            out.append((tuple(int(x) for x in m.groups()), p))
    return sorted(out, reverse=True)


def check(current: str = __version__, folder: Path | None = None) -> dict:
    folder = folder if folder is not None else update_dir()
    if folder is None:
        return {"current": current, "configured": False, "available": False,
                "message": "Set TMI_UPDATE_DIR to a folder containing TrendMinttStudio-Setup-<version>.exe."}
    found = find_installers(folder)
    if not found:
        return {"current": current, "configured": True, "available": False, "message": "No installers found."}
    ver, path = found[0]
    latest = ".".join(map(str, ver))
    return {"current": current, "configured": True, "latest": latest, "file": path.name,
            "size": path.stat().st_size, "available": is_newer(latest, current),
            "message": f"Version {latest} available." if is_newer(latest, current) else "You are up to date."}


def validate_installer(name: str, folder: Path | None = None, current: str = __version__) -> Path:
    """Return the installer path only if `name` is a plain, newer installer file inside the folder."""
    folder = folder if folder is not None else update_dir()
    if folder is None:
        raise ValueError("Update folder is not configured")
    m = INSTALLER_RE.match(name or "")
    if not m or name != Path(name).name:
        raise ValueError("Invalid installer file name")
    path = (folder / name).resolve()
    if path.parent != folder.resolve() or not path.is_file() or path.is_symlink():
        raise ValueError("Installer not found in the update folder")
    if not is_newer(".".join(m.groups()), current):
        raise ValueError("Installer is not newer than the running version")
    return path


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def expected_sha256(path: Path) -> str:
    """Hex digest from the sidecar ``<installer>.sha256`` ("<hex>" or "<hex>  <file name>")."""
    side = path.with_name(path.name + ".sha256")
    if not side.is_file() or side.is_symlink():
        raise ValueError(f"Missing checksum file {side.name}; refusing to run an unverified installer")
    parts = side.read_text(encoding="utf-8", errors="replace").split()
    if not parts or not re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
        raise ValueError(f"Checksum file {side.name} is malformed")
    if len(parts) > 1 and parts[-1].lstrip("*") != path.name:
        raise ValueError(f"Checksum file {side.name} names a different file")
    return parts[0].lower()


def authenticode_status(path: Path) -> str:
    """'Valid', 'NotSigned', another Get-AuthenticodeSignature status, or 'Unavailable'."""
    if sys.platform != "win32":
        return "Unavailable"
    cmd = ["powershell", "-NoProfile", "-NonInteractive", "-Command",
           "(Get-AuthenticodeSignature -LiteralPath $args[0]).Status.ToString()", str(path)]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError):
        return "Unavailable"
    status = (out.stdout or "").strip().splitlines()
    return status[-1].strip() if out.returncode == 0 and status else "Unavailable"


def verify_installer(path: Path, *, signature_check=authenticode_status) -> dict:
    """SHA-256 must match the sidecar; a bad Authenticode signature is refused. Returns the evidence."""
    expected = expected_sha256(path)
    actual = sha256_file(path)
    if actual != expected:
        raise ValueError("Installer checksum does not match its .sha256 file; refusing to run it")
    status = signature_check(path)
    require = os.environ.get("TMI_UPDATE_REQUIRE_SIGNATURE", "").strip().lower() in ("1", "true", "yes")
    if status not in ("Valid", "NotSigned", "Unavailable"):
        raise ValueError(f"Installer signature is {status}; refusing to run it")
    if require and status != "Valid":
        raise ValueError(f"Installer signature is {status}; a valid signature is required")
    return {"sha256": actual, "signature": status}


def launch(name: str, folder: Path | None = None, *, signature_check=authenticode_status) -> dict:
    path = validate_installer(name, folder)
    evidence = verify_installer(path, signature_check=signature_check)  # before anything executes
    subprocess.Popen([str(path)], close_fds=True)  # Inno Setup wizard; user confirms inside it
    return {"launched": path.name, **evidence}
