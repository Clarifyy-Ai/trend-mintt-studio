"""ZIP listing and safe extraction (zip-slip, symlink, size-bomb and member-count guards)."""

from __future__ import annotations

import stat
import zipfile
from pathlib import Path, PurePosixPath

from tmi.documents.common import (ZIP_MAX_EXPANDED, ZIP_MAX_MEMBERS, ZIP_MAX_RATIO, DocumentError)


def _member_problem(info: zipfile.ZipInfo) -> str | None:
    name = info.filename.replace("\\", "/")
    pure = PurePosixPath(name)
    if name.startswith("/") or (len(name) > 1 and name[1] == ":") or ".." in pure.parts:
        return "path escapes the extraction folder (zip-slip)"
    mode = info.external_attr >> 16
    if stat.S_ISLNK(mode):
        return "symbolic link"
    if info.compress_size and info.file_size / max(info.compress_size, 1) > ZIP_MAX_RATIO and info.file_size > 10_000_000:
        return f"compression ratio over {ZIP_MAX_RATIO}:1 (possible zip bomb)"
    return None


def list_zip(path: Path) -> dict:
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        raise DocumentError(f"Not a valid ZIP archive: {exc}") from None
    with zf:
        infos = zf.infolist()
        members, warnings = [], []
        total = 0
        for info in infos[:ZIP_MAX_MEMBERS]:
            problem = _member_problem(info)
            total += info.file_size
            members.append({"name": info.filename, "size": info.file_size, "compressed": info.compress_size,
                            "is_dir": info.is_dir(), "encrypted": bool(info.flag_bits & 0x1),
                            **({"blocked": problem} if problem else {})})
            if problem:
                warnings.append(f"{info.filename}: {problem}")
        if len(infos) > ZIP_MAX_MEMBERS:
            warnings.append(f"Archive has {len(infos)} members; only the first {ZIP_MAX_MEMBERS} are listed")
        if total > ZIP_MAX_EXPANDED:
            warnings.append(f"Expanded size {total / 1e6:.0f} MB exceeds the {ZIP_MAX_EXPANDED / 1e6:.0f} MB limit")
    return {"kind": "zip", "members": members, "member_count": len(infos), "expanded_bytes": total,
            "warnings": warnings}


def safe_extract(path: Path, dest: Path, *, max_total: int = ZIP_MAX_EXPANDED,
                 max_members: int = ZIP_MAX_MEMBERS) -> dict:
    """Extract every member under dest or raise without writing anything outside it.
    All checks run before any byte is written; actual bytes are counted while streaming
    so a lying header cannot exceed the cap."""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    root = dest.resolve()
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        raise DocumentError(f"Not a valid ZIP archive: {exc}") from None
    with zf:
        infos = zf.infolist()
        if len(infos) > max_members:
            raise DocumentError(f"Archive has {len(infos)} members; limit is {max_members}")
        declared = sum(i.file_size for i in infos)
        if declared > max_total:
            raise DocumentError(f"Archive expands to {declared / 1e6:.0f} MB; limit is {max_total / 1e6:.0f} MB")
        for info in infos:
            problem = _member_problem(info)
            if problem:
                raise DocumentError(f"Blocked member {info.filename!r}: {problem}")
            target = (root / info.filename).resolve()
            if not target.is_relative_to(root):
                raise DocumentError(f"Blocked member {info.filename!r}: path escapes the extraction folder (zip-slip)")
        written, files = 0, []
        for info in infos:
            target = (root / info.filename).resolve()
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as out:
                while True:
                    chunk = src.read(1 << 20)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > max_total:
                        out.close()
                        target.unlink(missing_ok=True)
                        raise DocumentError("Archive exceeded the extraction size limit while extracting")
                    out.write(chunk)
            files.append(target.relative_to(root).as_posix())
    return {"extracted_to": str(root), "files": files, "bytes": written}
