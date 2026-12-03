"""One-time copy of a legacy standalone SQLite file into the application database.

Used for ``tasks.db`` (-> ``task_records``) and ``orchestrator.db`` (-> ``orch_*``). Steps:

1. skip when the legacy file is absent or ``legacy_imports`` already has the key;
2. open the legacy file read-only and run ``PRAGMA quick_check`` (a damaged file is not imported and
   is left untouched; the import is retried on the next start);
3. copy every row with ``INSERT OR IGNORE`` and record the import in ``legacy_imports`` in ONE
   transaction (rows already present in the application DB win);
4. after the commit, rename the legacy file to ``<name>.migrated.bak`` and mark it read-only. It is
   a backup for rollback; nothing reads it again. If the rename fails (file locked), the file stays
   where it is and is simply never read again (the import is recorded).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import stat
from datetime import datetime, timezone
from pathlib import Path

from tmi.db_core.connection import connect

log = logging.getLogger(__name__)

BACKUP_SUFFIX = ".migrated.bak"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def already_imported(conn: sqlite3.Connection, key: str) -> bool:
    return conn.execute("SELECT 1 FROM legacy_imports WHERE key=?", (key,)).fetchone() is not None


def import_legacy_db(conn: sqlite3.Connection, legacy_path: Path | str, *, key: str,
                     tables: dict[str, tuple[str, tuple[str, ...]]], rename: bool = True) -> dict:
    """Copy ``tables`` ({legacy_table: (app_table, columns)}) from ``legacy_path`` into ``conn``'s DB."""
    legacy = Path(legacy_path)
    if not legacy.is_file():
        return {"key": key, "status": "absent"}
    if already_imported(conn, key):
        return {"key": key, "status": "done-before"}
    try:
        src = connect(legacy, readonly=True, shared=True)
    except sqlite3.Error as e:
        log.warning("legacy %s not importable: %s", legacy.name, e)
        return {"key": key, "status": "unreadable", "detail": str(e)}
    try:
        check = src.execute("PRAGMA quick_check").fetchone()
        if not check or check[0] != "ok":
            log.warning("legacy %s failed quick_check; not imported", legacy.name)
            return {"key": key, "status": "corrupt", "detail": str(check[0] if check else "?")}
        have = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        batches = {}
        for src_table, (dst_table, cols) in tables.items():
            if src_table not in have:
                continue
            src_cols = {r[1] for r in src.execute(f'PRAGMA table_info("{src_table}")')}
            use = [c for c in cols if c in src_cols]
            rows = src.execute(f'SELECT {", ".join(use)} FROM "{src_table}"').fetchall()
            batches[(dst_table, tuple(use))] = [tuple(r) for r in rows]
    finally:
        src.close()
    digest = _sha256(legacy)
    total = 0
    if conn.in_transaction:
        conn.commit()
    saved = conn.isolation_level
    conn.isolation_level = None
    try:
        conn.execute("BEGIN IMMEDIATE")  # one transaction: rows + the import record
        try:
            if already_imported(conn, key):  # another thread/process finished first
                conn.execute("ROLLBACK")
                return {"key": key, "status": "done-before"}
            for (dst_table, cols), rows in batches.items():
                marks = ",".join("?" * len(cols))
                for row in rows:
                    cur = conn.execute(f'INSERT OR IGNORE INTO "{dst_table}" ({", ".join(cols)}) VALUES ({marks})', row)
                    total += max(cur.rowcount, 0)
            conn.execute("INSERT INTO legacy_imports (key, source, rows, sha256, imported_at, detail) "
                         "VALUES (?,?,?,?,?,?)",
                         (key, legacy.name, total, digest, datetime.now(timezone.utc).isoformat(timespec="seconds"),
                          json.dumps({"tables": sorted({t for t, _ in batches})})))
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    finally:
        conn.isolation_level = saved
    result = {"key": key, "status": "imported", "rows": total, "sha256": digest}
    if rename:
        result["backup"] = retire(legacy)
    return result


def retire(legacy: Path) -> str:
    """Rename to *.migrated.bak and set read-only. Returns the new name ('' if the rename failed)."""
    target = legacy.with_name(legacy.name + BACKUP_SUFFIX)
    n = 1
    while target.exists():
        target = legacy.with_name(f"{legacy.name}{BACKUP_SUFFIX}.{n}")
        n += 1
    try:
        os.replace(legacy, target)
        for side in ("-wal", "-shm", "-journal"):
            extra = legacy.with_name(legacy.name + side)
            if extra.exists():
                try:
                    os.replace(extra, target.with_name(target.name + side))
                except OSError:
                    pass
        os.chmod(target, stat.S_IREAD)
        return target.name
    except OSError as e:
        log.warning("could not retire legacy %s: %s", legacy.name, e)
        return ""


LEGACY_TASKS = {"tasks": ("task_records", ("id", "created", "updated", "status", "data"))}
LEGACY_ORCHESTRATOR = {
    "tasks": ("orch_tasks", ("id", "parent_id", "created", "updated", "status", "data")),
    "subtasks": ("orch_subtasks", ("task_id", "id", "ord", "status", "updated", "data")),
    "events": ("orch_events", ("task_id", "seq", "ts", "type", "data")),
    "agents": ("orch_agents", ("id", "created", "data")),
}
LEGACY_FILES = {"tasks.db": LEGACY_TASKS, "orchestrator.db": LEGACY_ORCHESTRATOR}


def consolidate_legacy(conn: sqlite3.Connection, data_dir, only: tuple[str, ...] | None = None) -> list[dict]:
    """Import tasks.db / orchestrator.db from ``data_dir`` into the application DB (once each).
    Never raises: a failed import is logged and retried on the next open."""
    out = []
    for name, tables in LEGACY_FILES.items():
        if only and name not in only:
            continue
        try:
            out.append(import_legacy_db(conn, Path(data_dir) / name, key=f"db:{name}", tables=tables))
        except sqlite3.Error as e:
            log.warning("legacy %s import failed: %s", name, e)
            out.append({"key": f"db:{name}", "status": "failed", "detail": str(e)})
    return out


__all__ = ["BACKUP_SUFFIX", "LEGACY_FILES", "already_imported", "consolidate_legacy", "import_legacy_db", "retire"]
