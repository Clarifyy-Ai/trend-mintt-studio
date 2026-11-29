import os
from pathlib import Path

import pytest
from sqlalchemy import inspect, select

from tmi import store as db
from tmi.store import AppMeta, session_scope
from tmi.store import migrate


@pytest.fixture(autouse=True)
def _dispose():
    yield
    db.dispose_all()


def test_db_lives_under_data_dir():
    assert db.db_path().parent == Path(os.environ["TMI_DATA_DIR"]).resolve()
    db.get_engine()
    assert db.db_path().exists()


def test_migrated_to_head():
    engine = db.get_engine()
    assert migrate.current_revision(engine) == migrate.head_revision() == "0002_records_approvals"
    tables = set(inspect(engine).get_table_names())
    assert {"app_meta", "queue_jobs", "records", "approvals", "alembic_version"} <= tables


def test_downgrade_and_upgrade_roundtrip():
    engine = db.get_engine()
    migrate.downgrade(engine, "base")
    assert "queue_jobs" not in inspect(engine).get_table_names()
    migrate.upgrade(engine)
    assert "queue_jobs" in inspect(engine).get_table_names()


def test_session_scope_commits_and_rolls_back():
    with session_scope() as s:
        s.add(AppMeta(key="a", value="1"))
    with pytest.raises(RuntimeError):
        with session_scope() as s:
            s.add(AppMeta(key="b", value="2"))
            raise RuntimeError("boom")
    with session_scope() as s:
        assert s.scalars(select(AppMeta.key)).all() == ["a"]


def test_explicit_url(tmp_path):
    url = f"sqlite:///{(tmp_path / 'other.db').as_posix()}"
    with session_scope(url) as s:
        s.add(AppMeta(key="x", value="y"))
    assert (tmp_path / "other.db").exists()
