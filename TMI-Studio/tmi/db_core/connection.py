"""The one SQLite connection factory.

Every store opens its database through :func:`connect` (or a :class:`ThreadLocalConnections` pool built
on it), so all files get the same settings:

    journal_mode = WAL       readers never block the writer and vice versa (persistent per file)
    foreign_keys = ON        declared REFERENCES are enforced
    busy_timeout = 15000 ms  a writer waits for another writer instead of failing at once
    synchronous  = NORMAL    durable across app crashes; safe with WAL (an OS crash can lose the
                             last commits, never corrupt the file)

Threading: ``shared=True`` gives one connection that several threads may use (``check_same_thread=False``);
the caller must serialise access with its own lock (the studio ``Database``, memory, library and
notification stores do). Stores without such a lock use :class:`ThreadLocalConnections`: one connection
per thread, reused, closed when the thread is gone or on ``close_all()``.
"""

from __future__ import annotations

import sqlite3
import threading
import weakref
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

BUSY_TIMEOUT_MS = 15000
PRAGMAS = (
    ("foreign_keys", "ON"),
    ("busy_timeout", str(BUSY_TIMEOUT_MS)),
    ("synchronous", "NORMAL"),
)


def apply_pragmas(conn, *, wal: bool = True) -> None:
    """Apply the standard pragmas to a DB-API connection (sqlite3 or SQLAlchemy's raw connection)."""
    cur = conn.cursor()
    try:
        cur.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")  # first: the WAL switch may need to wait
        if wal:
            try:
                cur.execute("PRAGMA journal_mode=WAL")
            except sqlite3.OperationalError:  # e.g. a read-only file or an in-memory DB: keep its mode
                pass
        for name, value in PRAGMAS:
            cur.execute(f"PRAGMA {name}={value}")
    finally:
        cur.close()


def connect(path: Path | str, *, shared: bool = False, readonly: bool = False,
            row_factory=sqlite3.Row, isolation_level: str | None = "",
            timeout: float = BUSY_TIMEOUT_MS / 1000) -> sqlite3.Connection:
    """Open ``path`` with the standard pragmas.

    shared          allow use from several threads (caller serialises with a lock)
    readonly        open with ``mode=ro`` (never creates or changes the file; no journal switch)
    isolation_level ``""`` = Python's default implicit transactions; ``None`` = autocommit (explicit BEGIN)
    """
    text = str(path)
    if readonly:
        uri = "file:" + Path(text).resolve().as_posix() + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=timeout, check_same_thread=not shared,
                               isolation_level=isolation_level)
    else:
        if text != ":memory:":
            Path(text).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(text, timeout=timeout, check_same_thread=not shared,
                               isolation_level=isolation_level)
    try:
        apply_pragmas(conn, wal=not readonly and text != ":memory:")
    except Exception:
        conn.close()
        raise
    if row_factory is not None:
        conn.row_factory = row_factory
    return conn


class ThreadLocalConnections:
    """One connection per thread for one database file (WAL lets them read/write concurrently)."""

    def __init__(self, path: Path | str, **options):
        self.path = Path(path)
        self._options = {**options, "shared": True}  # closable from close_all() on another thread
        self._local = threading.local()
        self._lock = threading.Lock()
        self._conns: list[tuple[weakref.ref, sqlite3.Connection]] = []
        self._closed = False

    def get(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            return conn
        with self._lock:
            if self._closed:
                raise RuntimeError(f"connections to {self.path.name} are closed")
            self._prune_locked()
            conn = connect(self.path, **self._options)
            self._conns.append((weakref.ref(threading.current_thread()), conn))
        self._local.conn = conn
        return conn

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """This thread's connection inside a transaction (commit on success, rollback on error)."""
        conn = self.get()
        with conn:
            yield conn

    def _prune_locked(self) -> None:
        alive = []
        for ref, conn in self._conns:
            thread = ref()
            if thread is None or not thread.is_alive():
                try:
                    conn.close()
                except Exception:  # noqa: BLE001
                    pass
            else:
                alive.append((ref, conn))
        self._conns = alive

    def open_count(self) -> int:
        with self._lock:
            return len(self._conns)

    def close_all(self) -> None:
        with self._lock:
            self._closed = True
            for _ref, conn in self._conns:
                try:
                    conn.close()
                except Exception:  # noqa: BLE001
                    pass
            self._conns = []
        self._local = threading.local()


__all__ = ["BUSY_TIMEOUT_MS", "PRAGMAS", "ThreadLocalConnections", "apply_pragmas", "connect"]
