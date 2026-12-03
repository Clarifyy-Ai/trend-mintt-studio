"""Transactional JSON documents in the application database (table ``json_documents``).

Replaces whole-file JSON stores that need integrity (``schedules.json``, ``budgets.json`` and the
routines files). A document is one JSON value under a key; every write is one SQLite transaction
(``BEGIN IMMEDIATE`` for read-modify-write), so a crash can never leave a half-written store and two
writers can never lose each other's update.

Migration from JSON: the first read of a key that has no row imports the legacy JSON file (once,
recorded in ``legacy_imports`` as ``json:<key>``). After that SQLite is the source of truth.

Rollback: every committed write is also mirrored (best effort, atomic replace) to the legacy JSON path,
so the JSON file stays readable and current. An older TMI Studio build that still reads the JSON file
keeps working; hand edits to the JSON file are NOT read back (edit through the app/API).
"""

from __future__ import annotations

import copy
import json
import logging
import os
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from tmi.db_core.connection import ThreadLocalConnections
from tmi.db_core.schemas import APP_DB
from tmi.db_core.migrations import migrate_all

log = logging.getLogger(__name__)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def app_db_path(data_dir) -> Path:
    """The application database for a data dir."""
    return Path(data_dir) / APP_DB


def ensure_app_schema(conn) -> list:
    from tmi.db_core.schemas import APP_DB_COMPONENTS
    return migrate_all(conn, APP_DB_COMPONENTS)


def write_json_atomic(path: Path, data: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.stem}-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
        for attempt in range(10):  # Windows/OneDrive may briefly lock the target
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == 9:
                    raise
                time.sleep(0.05 * (attempt + 1))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class DocStore:
    def __init__(self, db_path: Path | str):
        self.path = Path(db_path)
        self._pool = ThreadLocalConnections(self.path, isolation_level=None)
        self._mirror_lock = threading.Lock()
        self._mirrored: dict[str, int] = {}
        ensure_app_schema(self._pool.get())

    def close(self) -> None:
        self._pool.close_all()

    # ------------------------------------------------------------------ reads
    def _row(self, conn, key: str):
        return conn.execute("SELECT value, revision FROM json_documents WHERE key=?", (key,)).fetchone()

    def get(self, key: str, default: Any = None, *, legacy_json: Path | str | None = None) -> Any:
        conn = self._pool.get()
        row = self._row(conn, key)
        if row is None and legacy_json is not None:
            self.import_json(key, legacy_json)
            row = self._row(conn, key)
        if row is None:
            return copy.deepcopy(default)
        try:
            return json.loads(row["value"])
        except ValueError:  # never fail a read on a damaged value
            log.warning("json document %s is unreadable; using default", key)
            return copy.deepcopy(default)

    def revision(self, key: str) -> int:
        row = self._pool.get().execute("SELECT revision FROM json_documents WHERE key=?", (key,)).fetchone()
        return int(row[0]) if row else 0

    def keys(self, prefix: str = "") -> list[str]:
        rows = self._pool.get().execute("SELECT key FROM json_documents WHERE key LIKE ? ORDER BY key",
                                        (prefix.replace("%", r"\%") + "%",)).fetchall()
        return [r[0] for r in rows]

    # ------------------------------------------------------------------ writes
    def import_json(self, key: str, legacy_json: Path | str) -> bool:
        """One-time import of a legacy JSON file. True if a row was created."""
        src = Path(legacy_json)
        conn = self._pool.get()
        conn.execute("BEGIN IMMEDIATE")
        try:
            if self._row(conn, key) is not None or conn.execute(
                    "SELECT 1 FROM legacy_imports WHERE key=?", ("json:" + key,)).fetchone():
                conn.execute("ROLLBACK")
                return False
            if not src.is_file():
                conn.execute("ROLLBACK")
                return False
            try:
                text = src.read_text(encoding="utf-8")
                value = json.loads(text)
            except (OSError, ValueError) as e:
                conn.execute("ROLLBACK")
                log.warning("legacy %s not imported (%s); the store starts empty", src.name, e)
                return False
            stamp = _now()
            conn.execute("INSERT INTO json_documents (key, value, revision, updated_at) VALUES (?,?,1,?)",
                         (key, json.dumps(value, ensure_ascii=False), stamp))
            conn.execute("INSERT OR IGNORE INTO legacy_imports (key, source, rows, sha256, imported_at, detail) "
                         "VALUES (?,?,1,'',?,'')", ("json:" + key, src.name, stamp))
            conn.execute("COMMIT")
            return True
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise

    def put(self, key: str, value: Any, *, mirror: Path | str | None = None) -> int:
        return self.update(key, lambda _old: value, mirror=mirror)[1]

    def update(self, key: str, fn: Callable[[Any], Any], *, default: Any = None,
               mirror: Path | str | None = None, legacy_json: Path | str | None = None) -> tuple[Any, int]:
        """Atomic read-modify-write. ``fn`` gets a copy of the current value (or ``default``) and returns
        the new value; if it raises, nothing is written. Returns (new value, new revision)."""
        if legacy_json is not None:
            self.get(key, legacy_json=legacy_json)  # import first, outside the write transaction
        conn = self._pool.get()
        conn.execute("BEGIN IMMEDIATE")
        try:
            row = self._row(conn, key)
            current = json.loads(row["value"]) if row is not None else copy.deepcopy(default)
            new = fn(current)
            text = json.dumps(new, ensure_ascii=False)
            revision = (int(row["revision"]) + 1) if row is not None else 1
            conn.execute("INSERT INTO json_documents (key, value, revision, updated_at) VALUES (?,?,?,?) "
                         "ON CONFLICT(key) DO UPDATE SET value=excluded.value, revision=excluded.revision, "
                         "updated_at=excluded.updated_at", (key, text, revision, _now()))
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        if mirror is not None:
            with self._mirror_lock:  # never let an older revision overwrite a newer mirror
                if revision > self._mirrored.get(key, 0):
                    try:
                        write_json_atomic(Path(mirror), new)
                        self._mirrored[key] = revision
                    except OSError as e:  # a rollback convenience; SQLite already has the data
                        log.warning("could not mirror %s to %s: %s", key, mirror, e)
        return new, revision


_STORES: dict[str, DocStore] = {}
_LOCK = threading.Lock()


def docstore_for(db_path: Path | str) -> DocStore:
    """Shared DocStore per database file (re-created if the file was removed)."""
    path = Path(db_path)
    key = str(path.resolve())
    with _LOCK:
        store = _STORES.get(key)
        if store is None or not path.exists():
            if store is not None:
                store.close()
            store = _STORES[key] = DocStore(path)
        return store


def reset_mirrors() -> None:
    """After a restore the revisions may go back; let the next write refresh every mirror."""
    with _LOCK:
        for store in _STORES.values():
            with store._mirror_lock:
                store._mirrored.clear()


def forget_all() -> None:
    with _LOCK:
        for store in _STORES.values():
            store.close()
        _STORES.clear()


__all__ = ["DocStore", "app_db_path", "docstore_for", "ensure_app_schema", "forget_all", "reset_mirrors", "write_json_atomic"]
