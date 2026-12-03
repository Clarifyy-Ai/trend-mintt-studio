"""Versioned, transactional schema migrations for the SQLite files.

A database file can hold several *components* (for example ``studio.db`` holds ``studio``, ``app``,
``task_records`` and ``orchestrator``). Each component has numbered migrations 1..N and its own
version in the ``schema_version`` table (one row per applied migration)::

    schema_version(component, version, name, applied_at)   PRIMARY KEY (component, version)

Rules enforced by :func:`migrate`:
  * all pending migrations of a component run in ONE transaction (``BEGIN IMMEDIATE``): a failure
    rolls everything back and the file stays at its previous version;
  * idempotent: a second run applies nothing;
  * ``dry_run=True`` runs the pending migrations inside the transaction and rolls back (proves they
    apply; nothing is kept);
  * refuses downgrades: a file whose version is newer than this build knows (written by a newer app)
    raises :class:`DowngradeRefused`, and so does an explicit ``target`` below the current version.

Version 1 of every component reproduces the schema the store had before this runner existed, written
with ``IF NOT EXISTS`` / column checks, so existing files upgrade in place without data loss.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Iterable

Step = str | Callable[[sqlite3.Connection], None]

VERSION_TABLE = """CREATE TABLE IF NOT EXISTS schema_version (
    component TEXT NOT NULL,
    version INTEGER NOT NULL,
    name TEXT NOT NULL,
    applied_at TEXT NOT NULL,
    PRIMARY KEY (component, version)
)"""


class MigrationError(RuntimeError):
    pass


class DowngradeRefused(MigrationError):
    pass


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    up: Step


@dataclass
class MigrationSet:
    component: str
    migrations: list[Migration]

    def __post_init__(self) -> None:
        versions = [m.version for m in self.migrations]
        if versions != list(range(1, len(versions) + 1)):
            raise MigrationError(f"{self.component}: migrations must be numbered 1..N without gaps, got {versions}")

    @property
    def head(self) -> int:
        return len(self.migrations)


@dataclass
class MigrationResult:
    component: str
    from_version: int
    to_version: int
    applied: list[str] = field(default_factory=list)
    dry_run: bool = False

    def as_dict(self) -> dict:
        return {"component": self.component, "from_version": self.from_version, "to_version": self.to_version,
                "applied": list(self.applied), "dry_run": self.dry_run}


def split_sql(script: str) -> list[str]:
    """Split a script into complete statements (handles ';' inside strings and trigger bodies)."""
    out, buf = [], ""
    for piece in script.split(";"):
        buf += piece + ";"
        if sqlite3.complete_statement(buf):
            if buf.strip(" \t\r\n;"):
                out.append(buf.strip())
            buf = ""
    if buf.strip(" \t\r\n;"):
        raise MigrationError(f"incomplete SQL statement: {buf.strip()[:120]}")
    return out


def run_script(conn: sqlite3.Connection, script: str) -> None:
    """Execute a multi-statement script WITHOUT executescript (which would commit the open transaction)."""
    for stmt in split_sql(script):
        conn.execute(stmt)


def columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}


def add_columns(conn: sqlite3.Connection, table: str, definitions: dict[str, str]) -> None:
    """ALTER TABLE ADD COLUMN for each missing column (legacy files at older layouts)."""
    have = columns(conn, table)
    for name, definition in definitions.items():
        if name not in have:
            conn.execute(f'ALTER TABLE "{table}" ADD COLUMN {name} {definition}')


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def has_version_table(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_version'").fetchone() is not None


def current_version(conn: sqlite3.Connection, component: str) -> int:
    if not has_version_table(conn):
        return 0
    row = conn.execute("SELECT MAX(version) FROM schema_version WHERE component=?", (component,)).fetchone()
    return int(row[0] or 0)


def versions(conn: sqlite3.Connection) -> dict[str, int]:
    """{component: version} for every component recorded in this file."""
    if not has_version_table(conn):
        return {}
    return {r[0]: int(r[1]) for r in conn.execute(
        "SELECT component, MAX(version) FROM schema_version GROUP BY component")}


def migrate(conn: sqlite3.Connection, mset: MigrationSet, *, target: int | None = None,
            dry_run: bool = False) -> MigrationResult:
    """Bring ``mset.component`` in this file to ``target`` (default: head). See module doc for the rules."""
    target = mset.head if target is None else int(target)
    if target > mset.head:
        raise MigrationError(f"{mset.component}: target {target} is above head {mset.head}")
    if conn.in_transaction:  # never fold the caller's pending writes into the migration transaction
        conn.commit()
    known = current_version(conn, mset.component)  # fast path: no write lock when nothing is pending
    if known > mset.head:
        raise DowngradeRefused(
            f"{mset.component}: database is at version {known} but this build only knows up to {mset.head}. "
            "It was written by a newer TMI Studio; refusing to downgrade.")
    if known == target:
        return MigrationResult(mset.component, known, known, dry_run=dry_run)
    if conn.in_transaction:  # the read above may have opened one under legacy isolation
        conn.commit()
    saved = conn.isolation_level
    conn.isolation_level = None  # explicit transaction control below
    try:
        conn.execute("BEGIN IMMEDIATE")  # serialises concurrent migrators (threads or processes)
        try:
            conn.execute(VERSION_TABLE)
            current = current_version(conn, mset.component)
            if current > mset.head:
                raise DowngradeRefused(
                    f"{mset.component}: database is at version {current} but this build only knows up to "
                    f"{mset.head}. It was written by a newer TMI Studio; refusing to downgrade.")
            if target < current:
                raise DowngradeRefused(f"{mset.component}: refusing to downgrade from {current} to {target}")
            result = MigrationResult(mset.component, current, max(current, target), dry_run=dry_run)
            for m in mset.migrations[current:target]:
                if callable(m.up):
                    m.up(conn)
                else:
                    run_script(conn, m.up)
                conn.execute("INSERT INTO schema_version (component, version, name, applied_at) VALUES (?,?,?,?)",
                             (mset.component, m.version, m.name, _now()))
                result.applied.append(f"{m.version:04d}_{m.name}")
            if dry_run:
                conn.execute("ROLLBACK")
                result.to_version = current
            else:
                conn.execute("COMMIT")
            return result
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    finally:
        conn.isolation_level = saved


def migrate_all(conn: sqlite3.Connection, sets: Iterable[MigrationSet], *, dry_run: bool = False) -> list[MigrationResult]:
    return [migrate(conn, s, dry_run=dry_run) for s in sets]


def pending(conn: sqlite3.Connection, mset: MigrationSet) -> list[str]:
    cur = current_version(conn, mset.component)
    return [f"{m.version:04d}_{m.name}" for m in mset.migrations[cur:]]


__all__ = ["DowngradeRefused", "Migration", "MigrationError", "MigrationResult", "MigrationSet", "add_columns",
           "columns", "current_version", "has_version_table", "migrate", "migrate_all", "pending", "run_script",
           "split_sql", "versions"]
