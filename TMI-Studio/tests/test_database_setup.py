"""tmi.db_core: connection factory, migrations, consolidation, JSON->SQLite, backup/restore, endpoints."""

import hashlib
import json
import os
import sqlite3
import threading
import zipfile
from datetime import datetime, timedelta, timezone

import pytest

from tmi.db_core import (DowngradeRefused, Migration, MigrationSet, connect, current_version, docstore_for,
                         migrate, versions)
from tmi.db_core import backup as bk
from tmi.db_core.schemas import APP_DB_COMPONENTS, MANAGED


# ---------------------------------------------------------------- connection factory
def test_connect_applies_pragmas(tmp_path):
    conn = connect(tmp_path / "x.db")
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 15000
    assert conn.execute("PRAGMA synchronous").fetchone()[0] == 1  # NORMAL
    conn.close()
    with pytest.raises(sqlite3.OperationalError):
        connect(tmp_path / "x.db", readonly=True).execute("CREATE TABLE t (x)")


# ---------------------------------------------------------------- migration runner
def _set(fail_at: int | None = None):
    steps = [Migration(1, "one", "CREATE TABLE a (id INTEGER PRIMARY KEY, v TEXT); INSERT INTO a (v) VALUES ('x;y')"),
             Migration(2, "two", "ALTER TABLE a ADD COLUMN w TEXT NOT NULL DEFAULT ''"),
             Migration(3, "three", "CREATE TABLE b (id INTEGER PRIMARY KEY, a_id INTEGER REFERENCES a(id))")]
    if fail_at:
        def boom(conn):
            conn.execute("CREATE TABLE half (x)")
            raise RuntimeError("migration failed")
        steps[fail_at - 1] = Migration(fail_at, "boom", boom)
    return MigrationSet("demo", steps)


def test_migrations_upgrade_idempotent_and_dry_run(tmp_path):
    conn = connect(tmp_path / "m.db")
    dry = migrate(conn, _set(), dry_run=True)
    assert dry.applied == ["0001_one", "0002_two", "0003_three"] and dry.to_version == 0
    assert current_version(conn, "demo") == 0 and "a" not in {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master")}
    res = migrate(conn, _set(), target=2)
    assert (res.from_version, res.to_version) == (0, 2)
    res = migrate(conn, _set())
    assert res.applied == ["0003_three"] and current_version(conn, "demo") == 3
    assert migrate(conn, _set()).applied == []  # idempotent
    assert conn.execute("SELECT v, w FROM a").fetchone()[:] == ("x;y", "")
    rows = conn.execute("SELECT version, name FROM schema_version WHERE component='demo' ORDER BY version").fetchall()
    assert [tuple(r) for r in rows] == [(1, "one"), (2, "two"), (3, "three")]


def test_failed_migration_rolls_back_everything(tmp_path):
    conn = connect(tmp_path / "m.db")
    migrate(conn, _set(), target=1)
    with pytest.raises(RuntimeError, match="migration failed"):
        migrate(conn, _set(fail_at=3))
    assert current_version(conn, "demo") == 1  # v2 (same transaction) was rolled back too
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
    assert "half" not in tables and "w" not in {r[1] for r in conn.execute("PRAGMA table_info(a)")}
    assert migrate(conn, _set()).to_version == 3  # a fixed build upgrades cleanly afterwards


def test_downgrade_refused(tmp_path):
    conn = connect(tmp_path / "m.db")
    migrate(conn, _set())
    with pytest.raises(DowngradeRefused):
        migrate(conn, _set(), target=1)
    older_build = MigrationSet("demo", _set().migrations[:2])
    with pytest.raises(DowngradeRefused, match="newer"):
        migrate(conn, older_build)
    with pytest.raises(Exception):
        MigrationSet("bad", [Migration(2, "gap", "SELECT 1")])


# ---------------------------------------------------------------- legacy files upgrade without data loss
OLD_STUDIO = """
CREATE TABLE agents (id TEXT PRIMARY KEY, name TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL,
  context_label TEXT NOT NULL, system_prompt TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, agent_id TEXT NOT NULL, role TEXT NOT NULL,
  content TEXT NOT NULL, mock INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
CREATE TABLE approvals (id TEXT PRIMARY KEY, kind TEXT NOT NULL, provider TEXT, operation TEXT, amount_usd REAL,
  episode_id TEXT, stage TEXT, status TEXT NOT NULL, note TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE ledger (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, episode_id TEXT, provider TEXT NOT NULL,
  operation TEXT NOT NULL, estimated_usd REAL, actual_usd REAL, mock INTEGER NOT NULL, approval_id TEXT, note TEXT NOT NULL);
CREATE TABLE jobs (id TEXT PRIMARY KEY, lane TEXT NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL,
  status TEXT NOT NULL, result TEXT, error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
INSERT INTO agents VALUES ('a1', 'Producer', 'openai', 'm', '', '', 'old');
INSERT INTO messages (agent_id, role, content, mock, created_at) VALUES ('a1', 'user', 'Earlier project', 0, 'old');
INSERT INTO approvals VALUES ('ap1', 'spend', 'openai', 'chat', 1.5, '', '', 'granted', 'n', 't', 't');
INSERT INTO ledger (ts, episode_id, provider, operation, estimated_usd, actual_usd, mock, approval_id, note)
  VALUES ('t', '', 'openai', 'chat', 0.5, 0.4, 0, 'ap1', 'run:r1; ok');
INSERT INTO jobs VALUES ('j1', 'fast', 'chat', '{}', 'done', NULL, NULL, 't', 't');
"""


def _sql(path, script, *params):
    conn = sqlite3.connect(path)
    try:
        if params:
            conn.execute(script, params)
        else:
            conn.executescript(script)
        conn.commit()
    finally:
        conn.close()


def _legacy_fixture(d):
    d.mkdir(parents=True, exist_ok=True)
    _sql(d / "studio.db", OLD_STUDIO)
    _sql(d / "tasks.db", "CREATE TABLE tasks (id TEXT PRIMARY KEY, created REAL, updated REAL, status TEXT, data TEXT)")
    _sql(d / "tasks.db", "INSERT INTO tasks VALUES ('t1', 1, 2, 'COMPLETED', ?)",
         json.dumps({"id": "t1", "status": "COMPLETED", "request": "old run", "created": 1}))
    _sql(d / "orchestrator.db", 
            "CREATE TABLE tasks (id TEXT PRIMARY KEY, parent_id TEXT, created REAL, updated REAL, status TEXT, data TEXT);"
            "CREATE TABLE subtasks (task_id TEXT, id TEXT, ord INTEGER, status TEXT, updated REAL, data TEXT,"
            " PRIMARY KEY (task_id, id));"
            "CREATE TABLE events (task_id TEXT, seq INTEGER, ts REAL, type TEXT, data TEXT, PRIMARY KEY (task_id, seq));"
            "CREATE TABLE agents (id TEXT PRIMARY KEY, created REAL, data TEXT);"
            "INSERT INTO tasks VALUES ('o1', NULL, 1, 2, 'done', '{\"id\": \"o1\", \"status\": \"done\"}');"
            "INSERT INTO subtasks VALUES ('o1', 's1', 0, 'done', 2, '{\"id\": \"s1\", \"status\": \"done\"}');"
            "INSERT INTO events VALUES ('o1', 1, 1, 'task.status', '{\"seq\": 1, \"type\": \"task.status\"}');"
            "INSERT INTO agents VALUES ('custom', 1, '{\"id\": \"custom\", \"name\": \"Mine\"}');")
    (d / "memory").mkdir()
    from tmi.memory.store import _SCHEMA as MEM
    _sql(d / "memory" / "memory_v2.db", MEM + "INSERT INTO profile VALUES ('name', '\"Owner\"', 't');")
    (d / "notifications").mkdir()
    from tmi.notifications.store import _SCHEMA as NOTE
    _sql(d / "notifications" / "notifications.db", NOTE + "INSERT INTO notifications (id, user_id, event, title, "
         "body, data, level, created) VALUES ('n1', 'owner', 'x', 'Hello', '', '{}', 'info', 't');")


def test_legacy_files_upgrade_without_data_loss(tmp_path):
    from tmi.db import Database
    from tmi.memory.store import MemoryStore
    from tmi.notifications.store import NotificationCenter
    from tmi.orchestrator.store import OrchestratorStore
    from tmi.task_records import TaskStore

    d = tmp_path / "data"
    _legacy_fixture(d)
    db = Database(d / "studio.db")
    try:
        assert db.get_agent("a1")["memory"] == ""  # added column
        assert db.messages("a1")[0]["content"] == "Earlier project"
        assert db.get_approval("ap1")["source"] == "gate"
        assert db.ledger()[0]["actual_usd"] == 0.4 and db.get_job("j1")["status"] == "done"
        usage = db.model_usage()  # v2 backfilled model_usage from the ledger
        assert usage[0]["provider"] == "openai" and usage[0]["actual_usd"] == 0.4
    finally:
        db.close()
    ts = TaskStore(d)
    assert ts.get("t1")["request"] == "old run"
    orch = OrchestratorStore(d / "studio.db")
    task = orch.load_task("o1")
    assert task["status"] == "done" and task["subtasks"][0]["id"] == "s1"
    assert orch.events("o1")[0]["type"] == "task.status" and orch.get_agent("custom")["name"] == "Mine"
    # legacy files were retired as read-only backups, not deleted
    assert not (d / "tasks.db").exists() and (d / "tasks.db.migrated.bak").is_file()
    assert (d / "orchestrator.db.migrated.bak").is_file()
    assert not os.access(d / "tasks.db.migrated.bak", os.W_OK)
    mem = MemoryStore(d / "memory")
    assert mem.get_profile() == {"name": "Owner"}
    notes = NotificationCenter(d / "notifications")
    assert any(n["id"] == "n1" for n in notes.list(user_id="owner"))
    for rel, sets in MANAGED.items():
        if not (d / rel).exists():
            continue  # library.db is not part of this fixture
        conn = connect(d / rel, readonly=True)
        assert versions(conn) == {s.component: s.head for s in sets}, rel
        conn.close()
    # opening again is a no-op and does not import twice
    ts2 = TaskStore(d)
    assert len(ts2.list()) == 1
    for s in (ts, ts2, orch):
        s.close()
    mem.close()
    notes.close()


def test_app_db_is_one_file_with_all_components(tmp_path):
    from tmi.db import Database
    db = Database(tmp_path / "studio.db")
    db.close()
    conn = connect(tmp_path / "studio.db", readonly=True)
    assert versions(conn) == {s.component: s.head for s in APP_DB_COMPONENTS}
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"approvals", "audit_events", "model_usage", "tool_executions", "task_records", "orch_tasks",
            "json_documents", "legacy_imports"} <= names
    conn.close()


def test_audit_and_model_usage_populated_going_forward(tmp_path):
    from tmi.db import Database
    db = Database(tmp_path / "studio.db")
    try:
        a = db.request_approval(kind="spend", provider="anthropic", operation="chat", amount_usd=0.2)
        db.set_approval_status(a["id"], "granted")
        lid = db.add_ledger(episode_id="", provider="anthropic", operation="chat", estimated_usd=0.1,
                            actual_usd=None, mock=False, approval_id=a["id"], note="run:abc; reserved")
        assert db.model_usage()[0]["status"] == "reserved" and db.model_usage()[0]["run_id"] == "abc"
        db.update_ledger_entry(lid, actual_usd=0.08, note="run:abc; done")
        assert db.model_usage()[0]["actual_usd"] == 0.08 and db.model_usage()[0]["status"] == "charged"
        actions = [e["action"] for e in db.audit_events(kind="approval")]
        assert actions == ["approval.granted", "approval.pending"]
    finally:
        db.close()


# ---------------------------------------------------------------- JSON -> SQLite
def test_json_stores_migrate_to_sqlite_and_keep_mirror(tmp_path):
    from tmi import budgets
    from tmi.routines import RoutineEngine
    from tmi.scheduler import ScheduleStore

    sched = {"version": 1, "schedules": [{"id": "s1", "name": "n", "prompt": "p", "schedule": "daily 09:00",
                                          "enabled": True, "history": []}]}
    (tmp_path / "schedules.json").write_text(json.dumps(sched), encoding="utf-8")
    (tmp_path / "budgets.json").write_text(json.dumps({"provider": {"openai": 3.0}}), encoding="utf-8")
    (tmp_path / "routines").mkdir()
    (tmp_path / "routines" / "routines.json").write_text(json.dumps({}), encoding="utf-8")

    store = ScheduleStore(tmp_path)
    assert store.get("s1")["prompt"] == "p"
    settings = type("S", (), {"data_dir": tmp_path, "budget_usd": 10.0, "inr_per_usd": 84.0})()
    assert budgets.load(settings)["provider"] == {"openai": 3.0}
    docs = docstore_for(tmp_path / "studio.db")
    assert docs.get("schedules")["schedules"][0]["id"] == "s1" and docs.get("budgets")["provider"]["openai"] == 3.0
    # JSON is not re-imported: SQLite is the source of truth from now on; writes refresh the mirror
    (tmp_path / "schedules.json").write_text(json.dumps({"schedules": []}), encoding="utf-8")
    assert store.get("s1") is not None
    store.update("s1", name="renamed")
    assert json.loads((tmp_path / "schedules.json").read_text(encoding="utf-8"))["schedules"][0]["name"] == "renamed"
    budgets.save(settings, {"provider": {"openai": 1.0}})
    assert json.loads((tmp_path / "budgets.json").read_text(encoding="utf-8"))["provider"] == {"openai": 1.0}
    eng = RoutineEngine(tmp_path / "routines")
    assert eng._routines() == {} and docs.keys("routines/") == ["routines/routines.json"]
    conn = connect(tmp_path / "studio.db", readonly=True)
    keys = {r[0] for r in conn.execute("SELECT key FROM legacy_imports")}
    assert {"json:schedules", "json:budgets", "json:routines/routines.json"} <= keys
    conn.close()


def test_concurrent_writers_with_wal(tmp_path):
    from tmi.task_records import TaskStore
    docs = docstore_for(tmp_path / "studio.db")
    ts = TaskStore(tmp_path)
    errors = []

    def bump(n):
        try:
            for i in range(25):
                docs.update("counter", lambda v: (v or 0) + 1)
                ts.create(f"t{n}-{i}", request="x")
        except Exception as e:  # pragma: no cover - reported below
            errors.append(e)

    threads = [threading.Thread(target=bump, args=(n,)) for n in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert docs.get("counter") == 150  # no lost update
    assert len(ts.list(limit=1000)) == 150
    conn = connect(tmp_path / "studio.db", readonly=True)
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    conn.close()
    ts.close()


# ---------------------------------------------------------------- backup / restore
def _studio_dir(tmp_path):
    from tmi.db import Database
    d = tmp_path / "data"
    db = Database(d / "studio.db")
    a = db.request_approval(kind="spend", provider="openai", operation="chat", amount_usd=1.0)
    (d / "connectors.json").write_text(json.dumps({"connectors": [{"name": "x", "token": "sk-SECRETVALUE123"}]}),
                                       encoding="utf-8")
    return d, db, a


def test_backup_restore_round_trip_with_checksums(tmp_path):
    d, db, a = _studio_dir(tmp_path)
    try:
        made = bk.create_backup(d, secrets=["sk-SECRETVALUE123"])
        assert made["complete"] and bk.list_backups(d)[0]["name"] == made["name"]
        path = bk.resolve_backup(d, made["name"])
        with zipfile.ZipFile(path) as zf:
            man = json.loads(zf.read("manifest.json"))
            for e in man["entries"]:
                assert hashlib.sha256(zf.read(e["path"])).hexdigest() == e["sha256"]
            assert b"sk-SECRETVALUE123" not in zf.read("files/connectors.json")  # vault secrets never exported
            assert "secret_names" in json.loads(zf.read("vault_references.json"))
        studio_entry = next(e for e in man["entries"] if e["source"] == "studio.db")
        assert studio_entry["integrity"] == "ok" and studio_entry["versions"]["studio"] == 2
        assert bk.verify_backup(path)["ok"]
        # change data after the backup, then restore while the Database connection is still open
        db.set_approval_status(a["id"], "denied")
        db.request_approval(kind="spend", provider="openai", operation="chat", amount_usd=9.0)
        res = bk.restore_backup(d, made["name"])
        assert res["safety_backup"].endswith("-pre-restore.zip") and res["restart_recommended"]
        assert db.get_approval(a["id"])["status"] == "pending"
        assert len(db.approvals()) == 1
        assert any(b["kind"] == "pre-restore" for b in bk.list_backups(d))
    finally:
        db.close()


def test_restore_refuses_corrupt_backup(tmp_path):
    d, db, a = _studio_dir(tmp_path)
    try:
        made = bk.create_backup(d)
        path = bk.resolve_backup(d, made["name"])
        # 1) a byte flipped in a member: checksum mismatch
        bad = d / "backups" / made["name"].replace("-manual", "-1-manual")
        with zipfile.ZipFile(path) as src, zipfile.ZipFile(bad, "w") as dst:
            for item in src.infolist():
                data = src.read(item.filename)
                if item.filename == "databases/studio.db":
                    data = data[:5000] + bytes([data[5000] ^ 0xFF]) + data[5001:]
                dst.writestr(item, data)
        check = bk.verify_backup(bad)
        assert not check["ok"] and any("checksum" in p for p in check["problems"])
        # 2) a damaged database whose checksum was recomputed: integrity check fails
        bad2 = d / "backups" / made["name"].replace("-manual", "-2-manual")
        with zipfile.ZipFile(path) as src:
            man = json.loads(src.read("manifest.json"))
            members = {i.filename: src.read(i.filename) for i in src.infolist()}
        raw = bytearray(members["databases/studio.db"])
        raw[4096:4096 + 200] = b"\x00\xff" * 100  # trash a b-tree page
        members["databases/studio.db"] = bytes(raw)
        for e in man["entries"]:
            if e["path"] == "databases/studio.db":
                e["sha256"] = hashlib.sha256(raw).hexdigest()
        members["manifest.json"] = json.dumps(man).encode()
        with zipfile.ZipFile(bad2, "w") as dst:
            for name, data in members.items():
                dst.writestr(name, data)
        assert not bk.verify_backup(bad2)["ok"]
        before = len(bk.list_backups(d))
        db.set_approval_status(a["id"], "denied")
        for name in (bad.name, bad2.name):
            with pytest.raises(bk.BackupError, match="nothing was changed"):
                bk.restore_backup(d, name)
        assert db.get_approval(a["id"])["status"] == "denied"  # untouched
        assert len(bk.list_backups(d)) == before  # no safety backup was even needed
        with pytest.raises(bk.BackupError):
            bk.resolve_backup(d, "../studio.db")
    finally:
        db.close()


def test_retention_keeps_7_daily_4_weekly(tmp_path):
    out = tmp_path / "backups"
    out.mkdir()
    start = datetime(2026, 12, 1, 3, 0, tzinfo=timezone.utc)
    for i in range(40):
        ts = (start - timedelta(days=i)).strftime("%Y%m%d-%H%M%S")
        with zipfile.ZipFile(out / f"tmi-backup-{ts}-scheduled.zip", "w") as zf:
            zf.writestr("manifest.json", json.dumps({"format": 1, "entries": [], "complete": True}))
    with zipfile.ZipFile(out / "tmi-backup-20250101-000000-manual.zip", "w") as zf:
        zf.writestr("manifest.json", "{}")
    deleted = bk.prune_backups(tmp_path)
    left = bk.list_backups(tmp_path)
    sched = [b for b in left if b["kind"] == "scheduled"]
    assert len(deleted) == 40 - len(sched) and 7 <= len(sched) <= 11
    days = sorted({b["created_at"][:10] for b in sched}, reverse=True)
    assert days[:7] == [(start - timedelta(days=i)).date().isoformat() for i in range(7)]
    assert any(b["kind"] == "manual" for b in left)  # manual backups are never pruned


def test_scheduler_runs_backup_when_due(tmp_path):
    d, db, _a = _studio_dir(tmp_path)
    try:
        sch = bk.BackupScheduler(d)
        assert sch.due()
        res = sch.run_once()
        assert res and res["kind"] == "scheduled" and not sch.due()
        assert sch.run_once() is None
    finally:
        db.close()


# ---------------------------------------------------------------- endpoints
def test_database_endpoints(tmp_path):
    from fastapi.testclient import TestClient
    from tmi.paths import project_root
    from tmi.studio import Studio
    from tmi.web.server import create_app

    desk = Studio.open(project_root(), data_path=tmp_path, env_file=tmp_path / "missing.env",
                       environ={"TMI_PROVIDER_MODE": "mock"}, use_process_env=False)
    app = create_app(desk)
    c = TestClient(app)
    try:
        assert c.get("/api/v1/database/status").status_code == 401
        boot = c.get(f"/?tmi_bootstrap={app.state.bootstrap_token}", follow_redirects=False)
        assert boot.status_code == 303 and c.cookies.get("tmi_local_session")
        st = c.get("/api/v1/database/status").json()
        studio_db = next(x for x in st["databases"] if x["file"] == "studio.db")
        assert studio_db["integrity"] == "ok" and studio_db["components"]["studio"]["state"] == "current"
        assert st["engine"] == "SQLite" and "scheduler" in st
        made = c.post("/api/v1/database/backup", json={"note": "test"}).json()
        assert made["complete"]
        assert c.get("/api/v1/database/backups").json()["backups"][0]["name"] == made["name"]
        assert c.get(f"/api/v1/database/backups/{made['name']}/verify").json()["ok"]
        first = c.post("/api/v1/database/restore", json={"backup": made["name"]}).json()
        assert first["confirm_required"] and first["confirm_token"]
        assert c.post("/api/v1/database/restore",
                      json={"backup": made["name"], "confirm_token": "wrong"}).status_code == 403
        done = c.post("/api/v1/database/restore", json={"backup": made["name"],
                                                         "confirm_token": first["confirm_token"]}).json()
        assert done["restored"] and done["safety_backup"]
        assert c.post("/api/v1/database/restore", json={"backup": made["name"],
                                                        "confirm_token": first["confirm_token"]}).status_code == 403
        assert c.post("/api/v1/database/restore", json={"backup": "../x.zip"}).status_code == 404
        m = c.post("/api/v1/database/maintenance", json={"vacuum": True}).json()
        assert all(x["integrity"] == "ok" for x in m["integrity"])
        assert c.post("/api/v1/database/maintenance", json={"vacuum": "yes"}).status_code == 400
        health = c.get("/api/v1/health/database").json()
        assert health["status"] in ("ok", "degraded") and health["backups"] >= 2
        assert desk.db.audit_events(kind="database")
    finally:
        desk.close()
