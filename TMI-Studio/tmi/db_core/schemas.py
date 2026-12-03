"""Migration sets for every SQLite file and the catalog of files under the data dir.

Version 1 of each component is the schema the store created before the migration runner existed
(``CREATE ... IF NOT EXISTS`` plus the old column checks), so any existing file upgrades in place.
New schema changes are added as version 2, 3, ... of the right component; never edit a released
migration. See docs/DATABASE.md ("Adding a migration").
"""

from __future__ import annotations

import sqlite3

from tmi.db_core.migrations import Migration, MigrationSet, add_columns, run_script

APP_DB = "studio.db"  # the one application database (historical name kept: see docs/DATABASE.md)


# ------------------------------------------------------------------ studio (tmi/db.py)
def _studio_v1(conn: sqlite3.Connection) -> None:
    from tmi.db import SCHEMA

    run_script(conn, SCHEMA)
    add_columns(conn, "agents", {"memory": "TEXT NOT NULL DEFAULT ''",
                                 "enabled_tools": "TEXT NOT NULL DEFAULT 'status,jobs,estimate,produce'"})
    add_columns(conn, "jobs", {"progress_done": "INTEGER NOT NULL DEFAULT 0",
                               "progress_total": "INTEGER NOT NULL DEFAULT 0",
                               "progress_message": "TEXT NOT NULL DEFAULT ''",
                               "cancel_requested": "INTEGER NOT NULL DEFAULT 0",
                               "attempt": "INTEGER NOT NULL DEFAULT 1"})
    add_columns(conn, "messages", {"conversation_id": "TEXT NOT NULL DEFAULT ''"})
    add_columns(conn, "tool_executions", {"conversation_id": "TEXT NOT NULL DEFAULT ''"})
    add_columns(conn, "conversations", {"active_project_id": "TEXT NOT NULL DEFAULT ''"})
    add_columns(conn, "approvals", {"source": "TEXT NOT NULL DEFAULT 'gate'", "tool": "TEXT NOT NULL DEFAULT ''",
                                    "title": "TEXT NOT NULL DEFAULT ''", "detail": "TEXT NOT NULL DEFAULT ''"})
    add_columns(conn, "universal_tasks", {"plan_json": "TEXT NOT NULL DEFAULT '{}'",
                                          "estimate_json": "TEXT NOT NULL DEFAULT '{}'"})


STUDIO_V2 = """
CREATE TABLE IF NOT EXISTS audit_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    action TEXT NOT NULL,
    actor TEXT NOT NULL DEFAULT 'system',
    subject_type TEXT NOT NULL DEFAULT '',
    subject_id TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_audit_events_ts ON audit_events(ts);
CREATE INDEX IF NOT EXISTS idx_audit_events_kind ON audit_events(kind, id);
CREATE TABLE IF NOT EXISTS model_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    ledger_id INTEGER UNIQUE REFERENCES ledger(id) ON DELETE SET NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL DEFAULT '',
    operation TEXT NOT NULL,
    run_id TEXT NOT NULL DEFAULT '',
    episode_id TEXT NOT NULL DEFAULT '',
    approval_id TEXT NOT NULL DEFAULT '',
    input_tokens INTEGER,
    output_tokens INTEGER,
    estimated_usd REAL,
    actual_usd REAL,
    mock INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'charged'
);
CREATE INDEX IF NOT EXISTS idx_model_usage_ts ON model_usage(ts);
CREATE INDEX IF NOT EXISTS idx_model_usage_provider ON model_usage(provider, ts);
CREATE INDEX IF NOT EXISTS idx_tool_executions_conv ON tool_executions(agent_id, conversation_id, id);
CREATE INDEX IF NOT EXISTS idx_ledger_approval ON ledger(approval_id);
INSERT OR IGNORE INTO model_usage (ts, ledger_id, provider, operation, episode_id, approval_id, estimated_usd,
                                   actual_usd, mock, status)
    SELECT ts, id, provider, operation, COALESCE(episode_id, ''), COALESCE(approval_id, ''), estimated_usd,
           actual_usd, mock,
           CASE WHEN mock = 1 THEN 'mock' WHEN actual_usd IS NULL THEN 'unknown' ELSE 'charged' END
    FROM ledger;
"""

STUDIO = MigrationSet("studio", [
    Migration(1, "baseline_studio", _studio_v1),
    Migration(2, "audit_events_model_usage", STUDIO_V2),
])

# ------------------------------------------------------------------ app (documents + legacy imports)
APP = MigrationSet("app", [Migration(1, "json_documents_legacy_imports", """
CREATE TABLE IF NOT EXISTS json_documents (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS legacy_imports (
    key TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    rows INTEGER NOT NULL DEFAULT 0,
    sha256 TEXT NOT NULL DEFAULT '',
    imported_at TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT ''
);
""")])

# ------------------------------------------------------------------ task records (was tasks.db)
TASK_RECORDS = MigrationSet("task_records", [Migration(1, "task_records", """
CREATE TABLE IF NOT EXISTS task_records (id TEXT PRIMARY KEY, created REAL, updated REAL, status TEXT, data TEXT);
CREATE INDEX IF NOT EXISTS idx_task_records_created ON task_records(created);
""")])

# ------------------------------------------------------------------ orchestrator (was orchestrator.db)
ORCHESTRATOR = MigrationSet("orchestrator", [Migration(1, "orchestrator", """
CREATE TABLE IF NOT EXISTS orch_tasks (id TEXT PRIMARY KEY, parent_id TEXT, created REAL, updated REAL,
    status TEXT, data TEXT);
CREATE INDEX IF NOT EXISTS idx_orch_tasks_status ON orch_tasks(status);
CREATE INDEX IF NOT EXISTS idx_orch_tasks_created ON orch_tasks(created);
CREATE TABLE IF NOT EXISTS orch_subtasks (task_id TEXT, id TEXT, ord INTEGER, status TEXT, updated REAL,
    data TEXT, PRIMARY KEY (task_id, id));
CREATE TABLE IF NOT EXISTS orch_events (task_id TEXT, seq INTEGER, ts REAL, type TEXT, data TEXT,
    PRIMARY KEY (task_id, seq));
CREATE TABLE IF NOT EXISTS orch_agents (id TEXT PRIMARY KEY, created REAL, data TEXT);
""")])

#: every component that lives in the application database, in creation order
APP_DB_COMPONENTS = (STUDIO, APP, TASK_RECORDS, ORCHESTRATOR)


# ------------------------------------------------------------------ separate files
def _memory_v1(conn):
    from tmi.memory.store import _SCHEMA
    run_script(conn, _SCHEMA)


def _library_v1(conn):
    from tmi.library.store import _SCHEMA
    run_script(conn, _SCHEMA)


def _notifications_v1(conn):
    from tmi.notifications.store import _SCHEMA
    run_script(conn, _SCHEMA)


MEMORY = MigrationSet("memory", [Migration(1, "baseline_memory", _memory_v1)])
LIBRARY = MigrationSet("library", [Migration(1, "baseline_library", _library_v1)])
NOTIFICATIONS = MigrationSet("notifications", [Migration(1, "baseline_notifications", _notifications_v1)])

#: relative path under the data dir -> migration sets managed by tmi.db_core
MANAGED = {
    APP_DB: APP_DB_COMPONENTS,
    "memory/memory_v2.db": (MEMORY,),
    "library/library.db": (LIBRARY,),
    "notifications/notifications.db": (NOTIFICATIONS,),
}
#: files that are SQLite but not versioned by this runner
OTHER = {
    "tmi.db": "SQLAlchemy store; versioned by Alembic (tmi/store/migrations)",
    "memory.db": "legacy memory store; read once into memory/memory_v2.db, never written",
}
#: legacy files copied into the application DB on first open, then renamed to *.migrated.bak
CONSOLIDATED = {"tasks.db": "task_records", "orchestrator.db": "orch_*"}
ALL_SETS = {s.component: s for sets in MANAGED.values() for s in sets}

__all__ = ["ALL_SETS", "APP", "APP_DB", "APP_DB_COMPONENTS", "CONSOLIDATED", "LIBRARY", "MANAGED", "MEMORY",
           "NOTIFICATIONS", "ORCHESTRATOR", "OTHER", "STUDIO", "TASK_RECORDS"]
