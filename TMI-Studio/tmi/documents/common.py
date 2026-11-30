"""Shared limits, path policy, brand constants and the versioned deliverables store.

Everything here is local and free: no network, no paid provider calls.
Deliverables live under <data_dir>/deliverables/<slug>/<slug>_v<N>.<ext> with a
sidecar <slug>_v<N>.<ext>.json describing the file and its validation result.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from tmi.paths import project_root

# ---- limits (override with env) ---------------------------------------------------
MAX_READ_BYTES = int(os.environ.get("TMI_DOC_MAX_BYTES") or 200_000_000)  # 200 MB per input file
MAX_TEXT_CHARS = 400_000          # text returned to agents per document
MAX_TABLE_ROWS = 2_000            # rows returned per extracted table
MAX_PDF_TABLE_PAGES = 60          # pages scanned for tables (find_tables is slow)
MAX_SHEET_ROWS = 5_000            # rows returned per worksheet
ZIP_MAX_MEMBERS = 10_000
ZIP_MAX_EXPANDED = 1_000_000_000  # 1 GB total uncompressed
ZIP_MAX_RATIO = 200               # per-member compression ratio considered a bomb
BATCH_MAX_FILES = 50

# ---- brand (Trend Mintt) ---------------------------------------------------------
MINT = "#2BB673"
LIME = "#A0F21D"
INK = "#121714"
SOFT = "#EAF5DF"
FONTS_DIR = project_root() / "assets" / "fonts"
LOGO_PATH = project_root() / "tmi" / "web" / "static" / "brand" / "logo.png"
TELUGU_FONT = "Noto Sans Telugu"
_TELUGU_RE = re.compile(r"[ఀ-౿]")

_SECRET_NAMES = re.compile(r"(^\.env($|\.)|id_rsa|id_ed25519|\.pem$|\.key$|\.pfx$|\.p12$|vault|credentials|secrets?\.)",
                           re.IGNORECASE)
_LOCK = threading.RLock()


class DocumentError(ValueError):
    """User-facing, safe-to-show document problem (bad input, limit, validation failure)."""


def has_telugu(text: str) -> bool:
    return bool(_TELUGU_RE.search(text or ""))


def hex_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---- context helpers -------------------------------------------------------------
def _get(ctx, key):
    if ctx is None:
        return None
    if isinstance(ctx, dict):
        return ctx.get(key)
    return getattr(ctx, key, None)


def data_root(ctx=None) -> Path:
    """Data dir from ctx (studio / dict with settings or data_dir) or the app default."""
    direct = _get(ctx, "data_dir")
    if direct:
        return Path(direct)
    settings = _get(ctx, "settings")
    if settings is not None and getattr(settings, "data_dir", None):
        return Path(settings.data_dir)
    from tmi.paths import data_dir
    return data_dir()


def deliverables_root(ctx=None) -> Path:
    root = data_root(ctx) / "deliverables"
    root.mkdir(parents=True, exist_ok=True)
    return root


def uploads_root(ctx=None) -> Path:
    root = data_root(ctx) / "documents" / "uploads"
    root.mkdir(parents=True, exist_ok=True)
    return root


def allowed_roots(ctx=None) -> list[Path]:
    roots = [data_root(ctx)]
    for extra in (_get(ctx, "allowed_roots") or []):
        roots.append(Path(extra))
    for extra in (os.environ.get("TMI_DOC_ALLOWED_ROOTS") or "").split(os.pathsep):
        if extra.strip():
            roots.append(Path(extra.strip()))
    return [r.resolve() for r in roots]


def resolve_input(ctx, raw: str | os.PathLike, *, check_size: bool = True) -> Path:
    """Resolve a path an agent or route wants to read. Only data-dir (or explicitly allowed)
    files; no symlinks out, no secret-looking files, and size-capped."""
    if not raw:
        raise DocumentError("A file path is required")
    path = Path(raw)
    if not path.is_absolute():
        path = data_root(ctx) / path
    try:
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError):
        raise DocumentError(f"File not found: {Path(raw).name}") from None
    if not any(resolved.is_relative_to(root) for root in allowed_roots(ctx)):
        raise DocumentError("File is outside the TMI data folder and allowed folders")
    if _SECRET_NAMES.search(resolved.name):
        raise DocumentError("Refusing to read a credentials/secret file")
    if not resolved.is_file():
        raise DocumentError(f"Not a file: {resolved.name}")
    if check_size:
        check_file_size(resolved)
    return resolved


def check_file_size(path: Path, limit: int | None = None) -> int:
    limit = limit or MAX_READ_BYTES
    size = path.stat().st_size
    if size > limit:
        raise DocumentError(f"File is {size / 1e6:.1f} MB; the limit is {limit / 1e6:.0f} MB")
    return size


# ---- deliverables store ------------------------------------------------------------
FORMAT_EXT = {"word": "docx", "docx": "docx", "excel": "xlsx", "xlsx": "xlsx", "pptx": "pptx",
              "powerpoint": "pptx", "pdf": "pdf", "markdown": "md", "md": "md", "csv": "csv",
              "json": "json", "txt": "txt"}
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}__v\d{1,5}__[a-z]{2,5}$")


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")[:60]
    return slug or "document"


def _next_version(folder: Path, slug: str) -> int:
    best = 0
    for item in folder.glob(f"{slug}_v*.json"):
        m = re.match(rf"{re.escape(slug)}_v(\d+)\.", item.name)
        if m:
            best = max(best, int(m.group(1)))
    return best + 1


def save_deliverable(ctx, name: str, ext: str, build: Callable[[Path], None],
                     validate: Callable[[Path], dict], *, kind: str, meta: dict | None = None) -> dict:
    """Build into a temp file, validate by re-opening it, then publish as the next version.
    Nothing is published when building or validation fails."""
    slug = slugify(name)
    folder = deliverables_root(ctx) / slug
    folder.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix="tmi_doc_", dir=folder))
    try:
        tmp = tmp_dir / f"draft.{ext}"
        build(tmp)
        if not tmp.is_file() or tmp.stat().st_size == 0:
            raise DocumentError(f"{kind} build produced no file")
        validation = validate(tmp)
        if not validation.get("ok"):
            raise DocumentError(f"{kind} failed validation: {validation.get('error') or validation}")
        with _LOCK:
            version = _next_version(folder, slug)
            final = folder / f"{slug}_v{version}.{ext}"
            shutil.move(str(tmp), final)
            record = {
                "id": f"{slug}__v{version}__{ext}",
                "name": name or slug,
                "slug": slug,
                "version": version,
                "kind": kind,
                "format": ext,
                "file": final.name,
                "path": str(final),
                "relative_path": final.relative_to(data_root(ctx)).as_posix(),
                "size": final.stat().st_size,
                "sha256": sha256(final),
                "created_at": now_iso(),
                "validation": validation,
                "meta": meta or {},
            }
            sidecar = folder / f"{final.name}.json"
            sidecar.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return record
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def list_deliverables(ctx=None) -> list[dict]:
    out = []
    for sidecar in deliverables_root(ctx).glob("*/*.json"):
        try:
            rec = json.loads(sidecar.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(rec, dict) and rec.get("id"):
            rec.pop("path", None)
            out.append(rec)
    out.sort(key=lambda r: (r.get("created_at") or "", r.get("version") or 0), reverse=True)
    return out


def deliverable_path(ctx, deliverable_id: str) -> tuple[Path, dict]:
    """Resolve a deliverable id to its file, refusing anything outside the store."""
    if not isinstance(deliverable_id, str) or not _ID_RE.match(deliverable_id):
        raise DocumentError("Invalid deliverable id")
    slug, ver, ext = deliverable_id.split("__")
    root = deliverables_root(ctx).resolve()
    path = (root / slug / f"{slug}_{ver}.{ext}").resolve()
    sidecar = path.with_name(path.name + ".json")
    if not path.is_relative_to(root) or not path.is_file() or not sidecar.is_file():
        raise DocumentError("Deliverable not found")
    rec = json.loads(sidecar.read_text(encoding="utf-8"))
    return path, rec


def scratch_dir(ctx=None) -> Path:
    path = data_root(ctx) / "documents" / "tmp" / uuid.uuid4().hex[:12]
    path.mkdir(parents=True, exist_ok=True)
    return path
