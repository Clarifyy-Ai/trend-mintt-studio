"""SQLite persistence (SQLAlchemy 2 + Alembic). The DB lives at paths.data_dir()/tmi.db."""

from __future__ import annotations

import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from tmi import paths
from tmi.store.models import AppMeta, Base, Job

DB_FILENAME = "tmi.db"

_lock = threading.Lock()
_engines: dict[str, Engine] = {}
_migrated: set[str] = set()


def db_path() -> Path:
    return paths.data_dir() / DB_FILENAME


def db_url() -> str:
    return f"sqlite:///{db_path().as_posix()}"


def _make_engine(url: str) -> Engine:
    if url.startswith("sqlite:///") and ":memory:" not in url:
        Path(url[len("sqlite:///"):]).parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(url, connect_args={"check_same_thread": False, "timeout": 30})

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_conn, _record):  # pragma: no cover - trivial
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA busy_timeout=30000")
        cur.close()

    return engine


def get_engine(url: str | None = None, migrate: bool = True) -> Engine:
    """Cached engine per URL (the URL follows TMI_DATA_DIR, so tests stay isolated).
    By default the schema is brought to Alembic head on first use."""
    url = url or db_url()
    with _lock:
        engine = _engines.get(url)
        if engine is None:
            engine = _engines[url] = _make_engine(url)
        if migrate and url not in _migrated:
            from tmi.store.migrate import upgrade

            upgrade(engine)
            _migrated.add(url)
    return engine


def session_factory(url: str | None = None) -> sessionmaker[Session]:
    return sessionmaker(get_engine(url), expire_on_commit=False)


@contextmanager
def session_scope(url: str | None = None) -> Iterator[Session]:
    session = session_factory(url)()
    try:
        yield session
        session.commit()
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()


def dispose_all() -> None:
    """Close every cached engine (shutdown / tests)."""
    with _lock:
        for engine in _engines.values():
            engine.dispose()
        _engines.clear()
        _migrated.clear()


__all__ = ["AppMeta", "Base", "Job", "db_path", "db_url", "dispose_all", "get_engine",
           "session_factory", "session_scope"]
