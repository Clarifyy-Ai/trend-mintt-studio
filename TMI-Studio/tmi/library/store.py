"""Library index (<data_dir>/library/library.db) and blobs (<data_dir>/library/blobs/ab/<sha256>)."""

from __future__ import annotations

import hashlib
import io
import json
import mimetypes
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Protocol

from tmi import paths
from tmi.redact import redact

MAX_TEXT_INDEX = 200_000
TEXT_TYPES = ("text/", "application/json", "application/xml", "application/x-yaml", "application/javascript")
TEXT_EXT = {".txt", ".md", ".json", ".csv", ".srt", ".vtt", ".py", ".js", ".ts", ".html", ".css", ".yaml", ".yml", ".xml", ".log"}
THUMB_SIZE = (320, 320)
# The Windows registry often lacks these, so mimetypes alone is unreliable.
_EXTRA_MIME = {".md": "text/markdown", ".srt": "application/x-subrip", ".vtt": "text/vtt", ".yaml": "application/x-yaml",
               ".yml": "application/x-yaml", ".json": "application/json", ".mp4": "video/mp4", ".png": "image/png",
               ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".pdf": "application/pdf",
               ".txt": "text/plain", ".csv": "text/csv", ".mp3": "audio/mpeg", ".wav": "audio/wav"}

# previewer(name, mime, data) -> bytes (PNG) | None   e.g. ffmpeg frame grab or pdf2image
Previewer = Callable[[str, str, bytes], bytes | None]


class LibraryError(ValueError):
    pass


class BlobStore(Protocol):
    def put(self, data: bytes) -> str: ...
    def get(self, sha: str) -> bytes: ...
    def exists(self, sha: str) -> bool: ...
    def delete(self, sha: str) -> None: ...


class FsBlobStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _p(self, sha: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{64}", sha):
            raise LibraryError("bad checksum")
        return self.root / sha[:2] / sha

    def put(self, data: bytes) -> str:
        sha = hashlib.sha256(data).hexdigest()
        p = self._p(sha)
        if not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_bytes(data)
            tmp.replace(p)
        return sha

    def get(self, sha: str) -> bytes:
        return self._p(sha).read_bytes()

    def exists(self, sha: str) -> bool:
        return self._p(sha).exists()

    def delete(self, sha: str) -> None:
        try:
            self._p(sha).unlink()
        except FileNotFoundError:
            pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _norm_folder(folder: str | None) -> str:
    parts = [p for p in re.split(r"[\\/]+", folder or "") if p]
    if any(p in (".", "..") for p in parts):
        raise LibraryError("bad folder")
    return "/" + "/".join(parts)


def _safe_name(name: str) -> str:
    name = Path(str(name or "").replace("\\", "/")).name.strip()
    if not name or name in (".", ".."):
        raise LibraryError("file name required")
    return name[:255]


def _is_text(name: str, mime: str) -> bool:
    return mime.startswith(TEXT_TYPES) or Path(name).suffix.lower() in TEXT_EXT


def _fts_query(q: str) -> str:
    return " OR ".join(f'"{w}"' for w in re.findall(r"\w+", q or ""))


def _pillow_thumb(name: str, mime: str, data: bytes) -> bytes | None:
    if not mime.startswith("image/"):
        return None
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as im:
            im.thumbnail(THUMB_SIZE)
            out = io.BytesIO()
            im.convert("RGBA" if im.mode in ("RGBA", "LA", "P") else "RGB").save(out, "PNG")
            return out.getvalue()
    except Exception:
        return None


_SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
  id TEXT PRIMARY KEY, name TEXT, folder TEXT, mime TEXT, tags TEXT, visibility TEXT, source TEXT,
  current_version INTEGER, size INTEGER, sha256 TEXT, thumb_sha TEXT, created TEXT, updated TEXT, deleted INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS versions (
  item_id TEXT, version INTEGER, sha256 TEXT, size INTEGER, note TEXT, created TEXT, PRIMARY KEY (item_id, version));
CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(id UNINDEXED, name, tags, body);
"""


class Library:
    def __init__(self, root: Path | str | None = None, *, blobs: BlobStore | None = None,
                 previewer: Previewer | None = None, on_added: Callable[[dict], None] | None = None):
        self.root = Path(root) if root is not None else paths.data_dir() / "library"
        self.root.mkdir(parents=True, exist_ok=True)
        self.blobs = blobs or FsBlobStore(self.root / "blobs")
        self.previewer = previewer or _pillow_thumb
        self.on_added = on_added  # e.g. routines.emit_event("library.file_added", item)
        self._lock = threading.RLock()
        from tmi.db_core import connect, migrate
        from tmi.db_core.schemas import LIBRARY

        self._db = connect(self.root / "library.db", shared=True)  # WAL + pragmas; access serialised by self._lock
        with self._lock:
            migrate(self._db, LIBRARY)  # v1 = the schema this store created before (tmi/db_core/schemas.py)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def _q(self, sql, args=()):
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    def _tx(self, *stmts) -> None:
        with self._lock:
            for sql, args in stmts:
                self._db.execute(sql, args)
            self._db.commit()

    @staticmethod
    def _item(r) -> dict:
        return {"id": r["id"], "name": r["name"], "folder": r["folder"], "mime": r["mime"],
                "tags": json.loads(r["tags"]), "visibility": json.loads(r["visibility"]), "source": r["source"],
                "version": r["current_version"], "size": r["size"], "sha256": r["sha256"],
                "has_thumbnail": bool(r["thumb_sha"]), "created": r["created"], "updated": r["updated"]}

    def _index_text(self, item_id: str, name: str, tags: list, mime: str, data: bytes) -> None:
        body = ""
        if _is_text(name, mime):
            body = redact(data[:MAX_TEXT_INDEX].decode("utf-8", errors="ignore"))
        self._tx(("DELETE FROM items_fts WHERE id=?", (item_id,)),
                 ("INSERT INTO items_fts (id, name, tags, body) VALUES (?,?,?,?)", (item_id, name, " ".join(tags), body)))

    def _thumb(self, name: str, mime: str, data: bytes) -> str | None:
        try:
            png = self.previewer(name, mime, data)
        except Exception:
            png = None
        return self.blobs.put(png) if png else None

    # ---------------------------------------------------------------- add ---
    def add(self, name: str, data: bytes, *, folder: str = "/", mime: str | None = None,
            tags: list[str] | None = None, visibility: list[str] | None = None, source: str = "upload",
            note: str = "") -> dict:
        """Add a new item. visibility: list of bot ids allowed to see it; empty/None = all bots."""
        name, folder = _safe_name(name), _norm_folder(folder)
        data = bytes(data or b"")
        mime = mime or _EXTRA_MIME.get(Path(name).suffix.lower()) or mimetypes.guess_type(name)[0] \
            or "application/octet-stream"
        tags = sorted({t.strip().lower() for t in (tags or []) if t and t.strip()})
        sha = self.blobs.put(data)
        thumb = self._thumb(name, mime, data)
        iid, now = uuid.uuid4().hex[:12], _now()
        self._tx(("INSERT INTO items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,0)",
                  (iid, name, folder, mime, json.dumps(tags), json.dumps(visibility or []), source, 1, len(data),
                   sha, thumb, now, now)),
                 ("INSERT INTO versions VALUES (?,?,?,?,?,?)", (iid, 1, sha, len(data), redact(note), now)))
        self._index_text(iid, name, tags, mime, data)
        item = self.get(iid)
        if self.on_added:
            try:
                self.on_added(item)
            except Exception:
                pass
        return item

    def add_file(self, path: Path | str, **kw) -> dict:
        p = Path(path)
        return self.add(kw.pop("name", p.name), p.read_bytes(), **kw)

    def add_version(self, item_id: str, data: bytes, *, note: str = "") -> dict:
        it = self.get(item_id)
        if not it:
            raise LibraryError("unknown item")
        sha = self.blobs.put(bytes(data))
        if sha == it["sha256"]:
            return it  # identical content: no new version
        v, now = it["version"] + 1, _now()
        thumb = self._thumb(it["name"], it["mime"], data)
        self._tx(("INSERT INTO versions VALUES (?,?,?,?,?,?)", (item_id, v, sha, len(data), redact(note), now)),
                 ("UPDATE items SET current_version=?, sha256=?, size=?, thumb_sha=?, updated=? WHERE id=?",
                  (v, sha, len(data), thumb, now, item_id)))
        self._index_text(item_id, it["name"], it["tags"], it["mime"], data)
        return self.get(item_id)

    # ---------------------------------------------------------------- read ---
    def get(self, item_id: str) -> dict | None:
        r = self._q("SELECT * FROM items WHERE id=? AND deleted=0", (item_id,))
        return self._item(r[0]) if r else None

    def versions(self, item_id: str) -> list[dict]:
        return [dict(r) for r in self._q("SELECT version, sha256, size, note, created FROM versions WHERE item_id=? ORDER BY version", (item_id,))]

    def read(self, item_id: str, version: int | None = None) -> bytes:
        it = self.get(item_id)
        if not it:
            raise LibraryError("unknown item")
        sha = it["sha256"]
        if version is not None:
            r = self._q("SELECT sha256 FROM versions WHERE item_id=? AND version=?", (item_id, int(version)))
            if not r:
                raise LibraryError("unknown version")
            sha = r[0]["sha256"]
        data = self.blobs.get(sha)
        if hashlib.sha256(data).hexdigest() != sha:
            raise LibraryError("checksum mismatch: blob is corrupt")
        return data

    def thumbnail(self, item_id: str) -> bytes | None:
        r = self._q("SELECT thumb_sha FROM items WHERE id=? AND deleted=0", (item_id,))
        return self.blobs.get(r[0]["thumb_sha"]) if r and r[0]["thumb_sha"] else None

    def verify(self, item_id: str) -> bool:
        try:
            for v in self.versions(item_id):
                self.read(item_id, v["version"])
            return True
        except (LibraryError, OSError):
            return False

    def _visible(self, it: dict, bot: str | None) -> bool:
        return not bot or not it["visibility"] or bot in it["visibility"]

    def list(self, *, folder: str | None = None, tag: str | None = None, mime_prefix: str | None = None,
             bot: str | None = None, recursive: bool = False, limit: int = 200) -> list[dict]:
        sql, args = "SELECT * FROM items WHERE deleted=0", []
        if folder is not None:
            f = _norm_folder(folder)
            if recursive:
                sql += " AND (folder=? OR folder LIKE ?)"
                args += [f, f.rstrip("/") + "/%"]
            else:
                sql += " AND folder=?"
                args.append(f)
        if mime_prefix:
            sql += " AND mime LIKE ?"
            args.append(mime_prefix + "%")
        items = [self._item(r) for r in self._q(sql + " ORDER BY updated DESC", args)]
        if tag:
            items = [i for i in items if tag.lower() in i["tags"]]
        return [i for i in items if self._visible(i, bot)][:limit]

    def folders(self) -> list[str]:
        return [r["folder"] for r in self._q("SELECT DISTINCT folder FROM items WHERE deleted=0 ORDER BY folder")]

    def search(self, query: str, *, bot: str | None = None, limit: int = 50) -> list[dict]:
        fq = _fts_query(query)
        if not fq:
            return []
        out = []
        for r in self._q("SELECT id FROM items_fts WHERE items_fts MATCH ? ORDER BY bm25(items_fts) LIMIT ?", (fq, limit * 2)):
            it = self.get(r["id"])
            if it and self._visible(it, bot):
                out.append(it)
        return out[:limit]

    # -------------------------------------------------------------- modify ---
    def update(self, item_id: str, *, name: str | None = None, folder: str | None = None,
               tags: list[str] | None = None, visibility: list[str] | None = None) -> dict:
        it = self.get(item_id)
        if not it:
            raise LibraryError("unknown item")
        name = _safe_name(name) if name is not None else it["name"]
        folder = _norm_folder(folder) if folder is not None else it["folder"]
        tags = sorted({t.strip().lower() for t in tags if t.strip()}) if tags is not None else it["tags"]
        vis = list(visibility) if visibility is not None else it["visibility"]
        self._tx(("UPDATE items SET name=?, folder=?, tags=?, visibility=?, updated=? WHERE id=?",
                  (name, folder, json.dumps(tags), json.dumps(vis), _now(), item_id)))
        with self._lock:
            self._db.execute("UPDATE items_fts SET name=?, tags=? WHERE id=?", (name, " ".join(tags), item_id))
            self._db.commit()
        return self.get(item_id)

    def delete(self, item_id: str, *, purge: bool = False) -> bool:
        """Soft delete by default. purge=True also removes blobs no other version references."""
        if not self.get(item_id):
            return False
        shas = [v["sha256"] for v in self.versions(item_id)]
        thumb = self._q("SELECT thumb_sha FROM items WHERE id=?", (item_id,))[0]["thumb_sha"]
        if not purge:
            self._tx(("UPDATE items SET deleted=1, updated=? WHERE id=?", (_now(), item_id)),
                     ("DELETE FROM items_fts WHERE id=?", (item_id,)))
            return True
        self._tx(("DELETE FROM versions WHERE item_id=?", (item_id,)), ("DELETE FROM items WHERE id=?", (item_id,)),
                 ("DELETE FROM items_fts WHERE id=?", (item_id,)))
        for sha in set(shas + ([thumb] if thumb else [])):
            used = self._q("SELECT 1 FROM versions WHERE sha256=? UNION SELECT 1 FROM items WHERE thumb_sha=?", (sha, sha))
            if not used:
                self.blobs.delete(sha)
        return True


_default: Library | None = None
_default_lock = threading.Lock()


def default_library() -> Library:
    global _default
    with _default_lock:
        if _default is None:
            _default = Library()
        return _default
