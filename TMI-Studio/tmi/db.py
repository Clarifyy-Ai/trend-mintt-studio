"""SQLite desk state: agents, chat, jobs, approvals, cost ledger."""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path

from tmi.db_core import connect, migrate_all
from tmi.db_core.consolidate import consolidate_legacy
from tmi.db_core.schemas import APP_DB, APP_DB_COMPONENTS
from tmi.util import now


SCHEMA = """
CREATE TABLE IF NOT EXISTS agents (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    context_label TEXT NOT NULL,
    system_prompt TEXT NOT NULL,
    memory TEXT NOT NULL DEFAULT '',
    enabled_tools TEXT NOT NULL DEFAULT 'status,jobs,estimate,produce',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    mock INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    conversation_id TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    title TEXT NOT NULL,
    active_project_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    lane TEXT NOT NULL,
    kind TEXT NOT NULL,
    payload TEXT NOT NULL,
    status TEXT NOT NULL,
    result TEXT,
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    progress_done INTEGER NOT NULL DEFAULT 0,
    progress_total INTEGER NOT NULL DEFAULT 0,
    progress_message TEXT NOT NULL DEFAULT '',
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    attempt INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS approvals (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    provider TEXT,
    operation TEXT,
    amount_usd REAL,
    episode_id TEXT,
    stage TEXT,
    status TEXT NOT NULL,
    note TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    episode_id TEXT,
    provider TEXT NOT NULL,
    operation TEXT NOT NULL,
    estimated_usd REAL,
    actual_usd REAL,
    mock INTEGER NOT NULL,
    approval_id TEXT,
    note TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS app_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tool_executions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    arguments TEXT NOT NULL,
    result TEXT,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    conversation_id TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS integration_health (
    provider_id TEXT PRIMARY KEY,
    credential_fingerprint TEXT NOT NULL,
    status TEXT NOT NULL,
    connected INTEGER NOT NULL DEFAULT 0,
    detail TEXT NOT NULL DEFAULT '',
    selected_model TEXT NOT NULL DEFAULT '',
    model_available INTEGER,
    available_models TEXT NOT NULL DEFAULT '[]',
    last_tested TEXT NOT NULL,
    last_success TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS universal_tasks (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    spec_json TEXT NOT NULL,
    status TEXT NOT NULL,
    plan_json TEXT NOT NULL DEFAULT '{}',
    estimate_json TEXT NOT NULL DEFAULT '{}',
    latest_validation_id TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_universal_tasks_project ON universal_tasks(project_id, updated_at);
CREATE TABLE IF NOT EXISTS universal_task_dependencies (
    task_id TEXT NOT NULL REFERENCES universal_tasks(id) ON DELETE CASCADE,
    depends_on_id TEXT NOT NULL REFERENCES universal_tasks(id) ON DELETE RESTRICT,
    PRIMARY KEY(task_id, depends_on_id),
    CHECK(task_id <> depends_on_id)
);
CREATE TABLE IF NOT EXISTS universal_task_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL REFERENCES universal_tasks(id) ON DELETE CASCADE,
    previous_status TEXT NOT NULL,
    next_status TEXT NOT NULL,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_universal_events_task ON universal_task_events(task_id, id);
CREATE TABLE IF NOT EXISTS universal_validation_runs (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES universal_tasks(id) ON DELETE CASCADE,
    overall_status TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS universal_validation_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL REFERENCES universal_validation_runs(id) ON DELETE CASCADE,
    validation_id TEXT NOT NULL,
    target_id TEXT NOT NULL,
    category TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('PASS','WARNING','FAIL','SKIPPED')),
    severity TEXT NOT NULL,
    error_code TEXT NOT NULL,
    explanation TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    correction TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_universal_validations_run ON universal_validation_results(run_id, id);
CREATE TABLE IF NOT EXISTS command_executions (
    id TEXT PRIMARY KEY,
    command_id TEXT NOT NULL,
    project_id TEXT NOT NULL DEFAULT '',
    argv_json TEXT NOT NULL,
    cwd TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('VERIFIED_SUCCESS','FAILED','TIMEOUT','UNAVAILABLE','UNKNOWN')),
    exit_code INTEGER,
    stdout TEXT NOT NULL DEFAULT '',
    stderr TEXT NOT NULL DEFAULT '',
    output_truncated INTEGER NOT NULL DEFAULT 0,
    verified INTEGER NOT NULL DEFAULT 0,
    error_code TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    duration_ms INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_command_executions_project ON command_executions(project_id, started_at);
"""


class _QueryResult:
    """Detach rows from SQLite while the connection lock is still held."""

    def __init__(self, rows, rowcount: int, lastrowid: int | None):
        self._rows = rows
        self.rowcount = rowcount
        self.lastrowid = lastrowid

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return self._rows


class Database:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._lock = threading.Lock()
        self._closed = False
        self._message_scope = threading.local()
        # One shared connection (WAL, foreign keys, busy timeout) serialised by self._lock; the schema is
        # brought to head by the versioned migrations (tmi/db_core/schemas.py: studio v1 = the layout this
        # class created before, so any existing studio.db upgrades in place).
        from tmi.db_core.startup import quarantine_if_corrupt, schema_is_behind

        self.quarantined = quarantine_if_corrupt(path)
        self.pre_upgrade_backup = None
        self._conn = connect(path, shared=True)
        if path.is_file() and schema_is_behind(self._conn):
            self._conn.commit()
            try:
                from tmi.db_core.backup import create_backup

                saved = create_backup(path.parent, kind="manual", note="Automatic copy before a schema upgrade")
                self.pre_upgrade_backup = saved.get("name")
            except Exception:
                self.pre_upgrade_backup = None
        migrate_all(self._conn, APP_DB_COMPONENTS)
        if path.name == APP_DB:  # one-time copy of tasks.db / orchestrator.db into this file
            consolidate_legacy(self._conn, path.parent)
        for row in self._conn.execute("SELECT DISTINCT agent_id FROM messages WHERE conversation_id = ''").fetchall():
            agent_id = row[0]
            conversation_id = uuid.uuid4().hex[:12]
            stamp = now()
            self._conn.execute("INSERT INTO conversations (id, agent_id, title, active_project_id, created_at, updated_at) VALUES (?, ?, ?, '', ?, ?)",
                               (conversation_id, agent_id, "Previous chat", stamp, stamp))
            self._conn.execute("UPDATE messages SET conversation_id = ? WHERE agent_id = ? AND conversation_id = ''",
                               (conversation_id, agent_id))
            self._conn.execute("INSERT OR IGNORE INTO app_state (key, value) VALUES (?, ?)",
                               (f"active_conversation:{agent_id}", conversation_id))
        self._conn.commit()

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._conn.close()
                self._closed = True

    def integration_health(self, provider_id: str) -> dict | None:
        row = self._execute("SELECT * FROM integration_health WHERE provider_id = ?", (provider_id,)).fetchone()
        return dict(row) if row else None

    def save_integration_health(self, *, provider_id: str, credential_fingerprint: str,
                                status: str, connected: bool, detail: str = "",
                                selected_model: str = "", model_available: bool | None = None,
                                available_models: list[str] | None = None) -> dict:
        previous = self.integration_health(provider_id)
        stamp = now()
        success = stamp if connected else (previous or {}).get("last_success", "")
        self._execute(
            """INSERT INTO integration_health
               (provider_id, credential_fingerprint, status, connected, detail, selected_model,
                model_available, available_models, last_tested, last_success)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(provider_id) DO UPDATE SET
                 credential_fingerprint=excluded.credential_fingerprint,
                 status=excluded.status, connected=excluded.connected, detail=excluded.detail,
                 selected_model=excluded.selected_model, model_available=excluded.model_available,
                 available_models=excluded.available_models, last_tested=excluded.last_tested,
                 last_success=excluded.last_success""",
            (provider_id, credential_fingerprint, status, int(connected), detail, selected_model,
             None if model_available is None else int(model_available),
             json.dumps(available_models or []), stamp, success), commit=True,
        )
        return self.integration_health(provider_id) or {}

    def state_get(self, key: str) -> str | None:
        row = self._execute("SELECT value FROM app_state WHERE key = ?", (key,)).fetchone()
        return None if row is None else str(row[0] if not hasattr(row, "keys") else row["value"])

    def state_set(self, key: str, value: str) -> None:
        self._execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, ?)", (key, value), commit=True)

    def _execute(self, sql: str, params: tuple = (), *, commit: bool = False):
        with self._lock:
            if self._closed:
                raise RuntimeError("Database is closed")
            cur = self._conn.execute(sql, params)
            rows = cur.fetchall() if cur.description is not None else []
            result = _QueryResult(rows, cur.rowcount, cur.lastrowid)
            if commit or self._conn.in_transaction:  # never leave a write lock open on the shared file
                self._conn.commit()
            return result

    # ---- audit_events / model_usage (studio migration v2) -------------------------------------
    def _audit_locked(self, kind: str, action: str, *, subject_type: str = "", subject_id: str = "",
                      detail: dict | None = None, actor: str = "system") -> None:
        self._conn.execute(
            "INSERT INTO audit_events (ts, kind, action, actor, subject_type, subject_id, detail) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (now(), kind, action, actor, subject_type, subject_id,
             json.dumps(detail or {}, ensure_ascii=False, default=str)[:4000]))

    def record_audit(self, kind: str, action: str, *, subject_type: str = "", subject_id: str = "",
                     detail: dict | None = None, actor: str = "system") -> None:
        """Append one audit event (never store secret values in ``detail``)."""
        with self._lock, self._conn:
            if self._closed:
                raise RuntimeError("Database is closed")
            self._audit_locked(kind, action, subject_type=subject_type, subject_id=subject_id,
                               detail=detail, actor=actor)

    def audit_events(self, *, kind: str | None = None, limit: int = 100) -> list[dict]:
        sql, params = "SELECT * FROM audit_events", []
        if kind:
            sql += " WHERE kind = ?"
            params.append(kind)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(int(limit))
        rows = self._execute(sql, tuple(params)).fetchall()
        return [{**dict(r), "detail": json.loads(r["detail"] or "{}")} for r in rows]

    def model_usage(self, *, provider: str | None = None, limit: int = 200) -> list[dict]:
        sql, params = "SELECT * FROM model_usage", []
        if provider:
            sql += " WHERE provider = ?"
            params.append(provider)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(int(limit))
        return [dict(r) for r in self._execute(sql, tuple(params)).fetchall()]

    def record_command_execution(self, record: dict) -> dict:
        self._execute(
            "INSERT INTO command_executions (id, command_id, project_id, argv_json, cwd, status, "
            "exit_code, stdout, stderr, output_truncated, verified, error_code, started_at, "
            "finished_at, duration_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (record["id"], record["command_id"], record.get("project_id") or "",
             json.dumps(record["argv"]), record["cwd"], record["status"], record["exit_code"],
             record["stdout"], record["stderr"], int(record["output_truncated"]),
             int(record["verified"]), record["error_code"], record["started_at"],
             record["finished_at"], record["duration_ms"]), commit=True,
        )
        return record

    def command_executions(self, project_id: str | None = None, limit: int = 50) -> list[dict]:
        if project_id is None:
            rows = self._execute("SELECT * FROM command_executions ORDER BY started_at DESC, id DESC LIMIT ?",
                                 (limit,)).fetchall()
        else:
            rows = self._execute("SELECT * FROM command_executions WHERE project_id = ? "
                                 "ORDER BY started_at DESC, id DESC LIMIT ?",
                                 (project_id, limit)).fetchall()
        return [{**dict(row), "argv": json.loads(row["argv_json"]),
                 "output_truncated": bool(row["output_truncated"]),
                 "verified": bool(row["verified"])} for row in rows]

    def create_universal_task(self, task_id: str, project_id: str, agent_id: str,
                              spec: dict) -> dict:
        stamp = now()
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO universal_tasks (id, project_id, agent_id, spec_json, status, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, 'RECEIVED', ?, ?)",
                (task_id, project_id, agent_id, json.dumps(spec, ensure_ascii=False), stamp, stamp),
            )
            self._conn.execute(
                "INSERT INTO universal_task_events (task_id, previous_status, next_status, reason, created_at) "
                "VALUES (?, '', 'RECEIVED', 'Task specification accepted', ?)", (task_id, stamp),
            )
            for dependency in spec.get("dependencies", []):
                self._conn.execute(
                    "INSERT INTO universal_task_dependencies (task_id, depends_on_id) VALUES (?, ?)",
                    (task_id, dependency),
                )
        return self.universal_task(task_id) or {}

    def universal_task(self, task_id: str) -> dict | None:
        row = self._execute("SELECT * FROM universal_tasks WHERE id = ?", (task_id,)).fetchone()
        if not row:
            return None
        result = dict(row)
        result["spec"] = json.loads(result.pop("spec_json"))
        result["plan"] = json.loads(result.pop("plan_json"))
        result["estimate"] = json.loads(result.pop("estimate_json"))
        return result

    def universal_tasks(self, project_id: str | None = None) -> list[dict]:
        if project_id is None:
            rows = self._execute("SELECT id FROM universal_tasks ORDER BY created_at DESC").fetchall()
        else:
            rows = self._execute("SELECT id FROM universal_tasks WHERE project_id = ? ORDER BY created_at DESC",
                                 (project_id,)).fetchall()
        return [item for row in rows if (item := self.universal_task(row["id"]))]

    def universal_task_events(self, task_id: str) -> list[dict]:
        rows = self._execute("SELECT * FROM universal_task_events WHERE task_id = ? ORDER BY id",
                             (task_id,)).fetchall()
        return [dict(row) for row in rows]

    def set_universal_plan(self, task_id: str, plan: dict, estimate: dict) -> dict:
        self._execute("UPDATE universal_tasks SET plan_json = ?, estimate_json = ?, updated_at = ? WHERE id = ?",
                      (json.dumps(plan, ensure_ascii=False), json.dumps(estimate, ensure_ascii=False),
                       now(), task_id), commit=True)
        return self.universal_task(task_id) or {}

    def transition_universal_task(self, task_id: str, expected_from: str,
                                  to_status: str, reason: str) -> dict:
        stamp = now()
        with self._lock, self._conn:
            row = self._conn.execute("SELECT status FROM universal_tasks WHERE id = ?", (task_id,)).fetchone()
            if row is None:
                raise ValueError("Task does not exist")
            if row["status"] != expected_from:
                raise ValueError(f"Task changed from {expected_from} to {row['status']} before transition")
            self._conn.execute("UPDATE universal_tasks SET status = ?, updated_at = ? WHERE id = ?",
                               (to_status, stamp, task_id))
            self._conn.execute(
                "INSERT INTO universal_task_events (task_id, previous_status, next_status, reason, created_at) "
                "VALUES (?, ?, ?, ?, ?)", (task_id, expected_from, to_status, reason, stamp),
            )
        return self.universal_task(task_id) or {}

    def record_universal_validation(self, task_id: str, overall_status: str,
                                    results: list[dict]) -> str:
        run_id = uuid.uuid4().hex[:12]
        stamp = now()
        with self._lock, self._conn:
            if self._conn.execute("SELECT 1 FROM universal_tasks WHERE id = ?", (task_id,)).fetchone() is None:
                raise ValueError("Task does not exist")
            self._conn.execute(
                "INSERT INTO universal_validation_runs (id, task_id, overall_status, created_at) VALUES (?, ?, ?, ?)",
                (run_id, task_id, overall_status, stamp),
            )
            for item in results:
                self._conn.execute(
                    """INSERT INTO universal_validation_results
                       (run_id, validation_id, target_id, category, status, severity,
                        error_code, explanation, evidence_json, correction, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (run_id, item["validation_id"], item["target_id"], item["category"],
                     item["status"], item["severity"], item["error_code"], item["explanation"],
                     json.dumps(item.get("evidence", {}), ensure_ascii=False), item["correction"],
                     item.get("timestamp") or stamp),
                )
            self._conn.execute("UPDATE universal_tasks SET latest_validation_id = ?, updated_at = ? WHERE id = ?",
                               (run_id, stamp, task_id))
        return run_id

    def universal_validation(self, run_id: str) -> dict | None:
        row = self._execute("SELECT * FROM universal_validation_runs WHERE id = ?", (run_id,)).fetchone()
        if not row:
            return None
        results = [dict(item) for item in self._execute(
            "SELECT * FROM universal_validation_results WHERE run_id = ? ORDER BY id", (run_id,),
        ).fetchall()]
        for item in results:
            item["evidence"] = json.loads(item.pop("evidence_json"))
        return {**dict(row), "results": results}

    def agents(self) -> list[dict]:
        rows = self._execute("SELECT * FROM agents ORDER BY created_at").fetchall()
        return [dict(row) for row in rows]

    def get_agent(self, agent_id: str) -> dict | None:
        row = self._execute("SELECT * FROM agents WHERE id = ?", (agent_id,)).fetchone()
        return dict(row) if row else None

    def add_agent(self, *, name, provider, model, context_label, system_prompt, memory="", enabled_tools="status,jobs,estimate,produce") -> dict:
        agent = {
            "id": uuid.uuid4().hex[:12],
            "name": name,
            "provider": provider,
            "model": model,
            "context_label": context_label,
            "system_prompt": system_prompt,
            "memory": memory,
            "enabled_tools": enabled_tools,
            "created_at": now(),
        }
        self._execute(
            """INSERT INTO agents (id, name, provider, model, context_label, system_prompt, memory, enabled_tools, created_at)
               VALUES (:id, :name, :provider, :model, :context_label, :system_prompt, :memory, :enabled_tools, :created_at)""",
            agent,
            commit=True,
        )
        return agent

    def delete_agent(self, agent_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM messages WHERE agent_id = ?", (agent_id,))
            self._conn.execute("DELETE FROM conversations WHERE agent_id = ?", (agent_id,))
            self._conn.execute("DELETE FROM tool_executions WHERE agent_id = ?", (agent_id,))
            self._conn.execute("DELETE FROM agents WHERE id = ?", (agent_id,))
            self._conn.execute("DELETE FROM app_state WHERE key = 'active_agent_id' AND value = ?", (agent_id,))
            self._conn.execute("DELETE FROM app_state WHERE key = ?", (f"active_conversation:{agent_id}",))
            self._conn.commit()

    def active_agent_id(self) -> str | None:
        row = self._execute("SELECT value FROM app_state WHERE key = 'active_agent_id'").fetchone()
        return row["value"] if row and self.get_agent(row["value"]) else None

    def set_active_agent_id(self, agent_id: str) -> None:
        if not self.get_agent(agent_id):
            raise ValueError("Agent does not exist")
        self._execute("INSERT OR REPLACE INTO app_state (key, value) VALUES ('active_agent_id', ?)", (agent_id,), commit=True)

    def interrupt_running_jobs(self) -> int:
        """A previous process cannot still own a running job in this local database."""
        with self._lock:
            changed = self._conn.execute(
                "UPDATE jobs SET status = 'interrupted', updated_at = ?, error = 'App closed during job; review before retry' WHERE status = 'running'",
                (now(),),
            ).rowcount
            self._conn.commit()
        return changed

    def update_agent(self, agent_id: str, changes: dict) -> dict | None:
        allowed = {"name", "provider", "model", "context_label", "system_prompt", "memory", "enabled_tools"}
        changes = {key: value for key, value in changes.items() if key in allowed}
        if not self.get_agent(agent_id):
            return None
        if changes:
            columns = ", ".join(f"{key} = ?" for key in changes)
            self._execute(f"UPDATE agents SET {columns} WHERE id = ?", (*changes.values(), agent_id), commit=True)
        return self.get_agent(agent_id)

    def conversations(self, agent_id: str) -> list[dict]:
        rows = self._execute("SELECT * FROM conversations WHERE agent_id = ? ORDER BY updated_at DESC", (agent_id,)).fetchall()
        return [dict(row) for row in rows]

    def create_conversation(self, agent_id: str, title: str = "New conversation") -> dict:
        if not self.get_agent(agent_id):
            raise ValueError("Agent does not exist")
        title = title.strip()[:100] or "New conversation"
        item = {"id": uuid.uuid4().hex[:12], "agent_id": agent_id, "title": title,
                "active_project_id": "", "created_at": now(), "updated_at": now()}
        self._execute("INSERT INTO conversations (id, agent_id, title, active_project_id, created_at, updated_at) "
                      "VALUES (:id, :agent_id, :title, :active_project_id, :created_at, :updated_at)", item, commit=True)
        self.select_conversation(agent_id, item["id"])
        return item

    def active_conversation_id(self, agent_id: str) -> str:
        scoped = getattr(self._message_scope, "conversation_id", None)
        if scoped:
            row = self._execute("SELECT id FROM conversations WHERE id = ? AND agent_id = ?", (scoped, agent_id)).fetchone()
            if row:
                return scoped
        row = self._execute("SELECT value FROM app_state WHERE key = ?",
                            (f"active_conversation:{agent_id}",)).fetchone()
        if row:
            valid = self._execute("SELECT id FROM conversations WHERE id = ? AND agent_id = ?",
                                  (row["value"], agent_id)).fetchone()
            if valid:
                return row["value"]
        existing = self.conversations(agent_id)
        if existing:
            self.select_conversation(agent_id, existing[0]["id"])
            return existing[0]["id"]
        return self.create_conversation(agent_id)["id"]

    def select_conversation(self, agent_id: str, conversation_id: str) -> dict:
        row = self._execute("SELECT * FROM conversations WHERE id = ? AND agent_id = ?",
                            (conversation_id, agent_id)).fetchone()
        if not row:
            raise ValueError("Conversation is unavailable to this agent")
        self._execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, ?)",
                      (f"active_conversation:{agent_id}", conversation_id), commit=True)
        return dict(row)

    def rename_conversation(self, agent_id: str, conversation_id: str, title: str) -> dict:
        title = title.strip()[:100]
        if not title:
            raise ValueError("Enter a conversation name")
        with self._lock:
            row = self._conn.execute(
                "SELECT id FROM conversations WHERE id = ? AND agent_id = ?",
                (conversation_id, agent_id),
            ).fetchone()
            if not row:
                raise ValueError("Conversation is unavailable to this agent")
            self._conn.execute(
                "UPDATE conversations SET title = ?, updated_at = ? WHERE id = ? AND agent_id = ?",
                (title, now(), conversation_id, agent_id),
            )
            self._conn.commit()
        return self.select_conversation(agent_id, conversation_id)

    def search_conversations(self, agent_id: str, query: str) -> list[dict]:
        query = query.strip()
        if not query:
            return self.conversations(agent_id)
        escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        rows = self._execute(
            """SELECT c.* FROM conversations c WHERE c.agent_id = ?
               AND (c.title LIKE ? ESCAPE '\\' OR EXISTS (
                    SELECT 1 FROM messages m WHERE m.agent_id = c.agent_id
                    AND m.conversation_id = c.id AND m.content LIKE ? ESCAPE '\\'))
               ORDER BY c.updated_at DESC""",
            (agent_id, pattern, pattern),
        ).fetchall()
        return [dict(row) for row in rows]

    def delete_conversation(self, agent_id: str, conversation_id: str) -> str:
        """Remove a conversation after the UI confirms, preserving unrelated agents."""
        with self._lock:
            row = self._conn.execute(
                "SELECT id FROM conversations WHERE id = ? AND agent_id = ?",
                (conversation_id, agent_id),
            ).fetchone()
            if not row:
                raise ValueError("Conversation is unavailable to this agent")
            active_jobs = self._conn.execute(
                "SELECT payload FROM jobs WHERE status IN ('queued', 'running')"
            ).fetchall()
            for job in active_jobs:
                try:
                    payload = json.loads(job["payload"])
                except (TypeError, ValueError):
                    continue
                if payload.get("conversation_id") == conversation_id:
                    raise ValueError("This conversation has active work. Stop or finish that job first.")
            self._conn.execute("DELETE FROM messages WHERE agent_id = ? AND conversation_id = ?",
                               (agent_id, conversation_id))
            self._conn.execute("DELETE FROM tool_executions WHERE agent_id = ? AND conversation_id = ?",
                               (agent_id, conversation_id))
            self._conn.execute("DELETE FROM conversations WHERE agent_id = ? AND id = ?",
                               (agent_id, conversation_id))
            self._conn.execute("DELETE FROM app_state WHERE key = ? AND value = ?",
                               (f"active_conversation:{agent_id}", conversation_id))
            self._conn.commit()
        remaining = self.conversations(agent_id)
        if remaining:
            self.select_conversation(agent_id, remaining[0]["id"])
            return remaining[0]["id"]
        return self.create_conversation(agent_id)["id"]

    def conversation_project(self, agent_id: str) -> str:
        conversation_id = self.active_conversation_id(agent_id)
        row = self._execute("SELECT active_project_id FROM conversations WHERE id = ? AND agent_id = ?",
                            (conversation_id, agent_id)).fetchone()
        return row["active_project_id"] if row else ""

    def set_conversation_project(self, agent_id: str, project_id: str) -> None:
        conversation_id = self.active_conversation_id(agent_id)
        self._execute("UPDATE conversations SET active_project_id = ?, updated_at = ? "
                      "WHERE id = ? AND agent_id = ?",
                      (project_id, now(), conversation_id, agent_id), commit=True)

    @contextmanager
    def message_scope(self, conversation_id: str):
        previous = getattr(self._message_scope, "conversation_id", None)
        self._message_scope.conversation_id = conversation_id
        try:
            yield
        finally:
            self._message_scope.conversation_id = previous

    def add_message(self, agent_id: str, role: str, content: str, *, mock: bool) -> None:
        conversation_id = self.active_conversation_id(agent_id)
        self._execute(
            "INSERT INTO messages (agent_id, role, content, mock, created_at, conversation_id) VALUES (?, ?, ?, ?, ?, ?)",
            (agent_id, role, content, 1 if mock else 0, now(), conversation_id),
            commit=True,
        )
        self._execute("UPDATE conversations SET updated_at = ?, "
                      "title = CASE WHEN title = 'New conversation' AND ? = 'user' "
                      "THEN ? ELSE title END WHERE id = ?",
                      (now(), role, content.strip()[:65] or "New conversation", conversation_id), commit=True)

    def messages(self, agent_id: str, limit: int = 200) -> list[dict]:
        if not self.get_agent(agent_id):
            return []
        conversation_id = self.active_conversation_id(agent_id)
        rows = self._execute(
            "SELECT * FROM messages WHERE agent_id = ? AND conversation_id = ? ORDER BY id DESC LIMIT ?",
            (agent_id, conversation_id, limit),
        ).fetchall()
        return [dict(row) for row in reversed(rows)]

    def record_tool_execution(self, agent_id: str, name: str, arguments: dict,
                              result: dict, status: str) -> None:
        conversation_id = self.active_conversation_id(agent_id)
        self._execute(
            "INSERT INTO tool_executions (agent_id, tool_name, arguments, result, status, created_at, conversation_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (agent_id, name, json.dumps(arguments, ensure_ascii=False),
             json.dumps(result, ensure_ascii=False, default=str), status, now(), conversation_id), commit=True,
        )

    def tool_executions(self, agent_id: str, limit: int = 50) -> list[dict]:
        if not self.get_agent(agent_id):
            return []
        conversation_id = self.active_conversation_id(agent_id)
        rows = self._execute(
            "SELECT * FROM tool_executions WHERE agent_id = ? AND conversation_id = ? ORDER BY id DESC LIMIT ?",
            (agent_id, conversation_id, limit),
        ).fetchall()
        return [dict(row) for row in reversed(rows)]

    def enqueue_job(self, *, lane: str, kind: str, payload: dict) -> str:
        job_id = uuid.uuid4().hex[:12]
        stamp = now()
        self._execute(
            """INSERT INTO jobs (id, lane, kind, payload, status, created_at, updated_at)
               VALUES (?, ?, ?, ?, 'queued', ?, ?)""",
            (job_id, lane, kind, json.dumps(payload, ensure_ascii=False), stamp, stamp),
            commit=True,
        )
        return job_id

    def claim_job(self, lane: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                """SELECT * FROM jobs WHERE status = 'queued' AND lane = ?
                   ORDER BY created_at LIMIT 1""",
                (lane,),
            ).fetchone()
            if not row:
                return None
            self._conn.execute(
                "UPDATE jobs SET status = 'running', updated_at = ? WHERE id = ? AND status = 'queued'",
                (now(), row["id"]),
            )
            self._conn.commit()
            job = dict(row)
        job["payload"] = json.loads(job["payload"])
        job["status"] = "running"
        return job

    def finish_job(self, job_id: str, result) -> None:
        self._execute(
            "UPDATE jobs SET status = 'done', result = ?, updated_at = ?, progress_message = 'Completed' WHERE id = ? AND status = 'running'",
            (json.dumps(result, ensure_ascii=False, default=str), now(), job_id),
            commit=True,
        )

    def fail_job(self, job_id: str, error: str) -> None:
        self._execute(
            "UPDATE jobs SET status = 'error', error = ?, updated_at = ?, progress_message = 'Failed' WHERE id = ? AND status = 'running'",
            (error, now(), job_id),
            commit=True,
        )

    def set_job_progress(self, job_id: str, done: int, total: int, message: str = "") -> None:
        if done < 0 or total < 0 or (total and done > total):
            raise ValueError("Job progress must satisfy 0 <= done <= total")
        self._execute(
            """UPDATE jobs SET progress_done = ?, progress_total = ?, progress_message = ?,
               updated_at = ? WHERE id = ? AND status = 'running'""",
            (done, total, message[:300], now(), job_id), commit=True,
        )

    def cancel_job(self, job_id: str) -> dict | None:
        """Queued jobs stop immediately; running work stops at its next checkpoint."""
        with self._lock:
            row = self._conn.execute("SELECT status FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if row and row["status"] == "queued":
                self._conn.execute(
                    "UPDATE jobs SET status = 'cancelled', progress_message = 'Cancelled before starting', updated_at = ? WHERE id = ? AND status = 'queued'",
                    (now(), job_id),
                )
            elif row and row["status"] == "running":
                self._conn.execute(
                    "UPDATE jobs SET cancel_requested = 1, progress_message = 'Cancellation requested', updated_at = ? WHERE id = ? AND status = 'running'",
                    (now(), job_id),
                )
            self._conn.commit()
        return self.get_job(job_id)

    def mark_job_cancelled(self, job_id: str) -> None:
        self._execute(
            "UPDATE jobs SET status = 'cancelled', progress_message = 'Cancelled', updated_at = ? WHERE id = ? AND status = 'running'",
            (now(), job_id), commit=True,
        )

    def retry_job(self, job_id: str) -> dict:
        """Requeue an explicitly reviewed, safe local job using its original ID."""
        with self._lock:
            row = self._conn.execute("SELECT status FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if not row:
                raise ValueError("Job does not exist")
            if row["status"] not in ("error", "interrupted", "cancelled"):
                raise ValueError("Only failed, interrupted, or cancelled jobs can be retried")
            self._conn.execute(
                """UPDATE jobs SET status = 'queued', result = NULL, error = NULL,
                   progress_done = 0, progress_total = 0, progress_message = 'Queued for retry',
                   cancel_requested = 0, attempt = attempt + 1, updated_at = ? WHERE id = ?""",
                (now(), job_id),
            )
            self._conn.commit()
        return self.get_job(job_id)

    def jobs(self, limit: int = 50) -> list[dict]:
        rows = self._execute(
            "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        found = []
        for row in rows:
            item = dict(row)
            try:
                item["payload"] = json.loads(item["payload"])
            except (TypeError, json.JSONDecodeError):
                pass
            found.append(item)
        return found

    def get_job(self, job_id: str) -> dict | None:
        row = self._execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            return None
        item = dict(row)
        try:
            item["payload"] = json.loads(item["payload"])
        except (TypeError, json.JSONDecodeError):
            pass
        return item

    def request_approval(
        self,
        *,
        kind: str,
        provider: str = "",
        operation: str = "",
        amount_usd: float = 0.0,
        episode_id: str = "",
        stage: str = "",
        note: str = "",
        status: str = "pending",
        source: str = "gate",
        tool: str = "",
        title: str = "",
        detail: str = "",
        approval_id: str = "",
    ) -> dict:
        approval = {
            "id": approval_id or uuid.uuid4().hex[:12],
            "kind": kind,
            "provider": provider,
            "operation": operation,
            "amount_usd": float(amount_usd),
            "episode_id": episode_id,
            "stage": stage,
            "status": status,
            "note": note,
            "created_at": now(),
            "updated_at": now(),
            "source": source,
            "tool": tool,
            "title": title,
            "detail": detail,
        }
        with self._lock, self._conn:
            if self._closed:
                raise RuntimeError("Database is closed")
            self._conn.execute(
                """INSERT INTO approvals
                   (id, kind, provider, operation, amount_usd, episode_id, stage, status, note, created_at, updated_at,
                    source, tool, title, detail)
                   VALUES
                   (:id, :kind, :provider, :operation, :amount_usd, :episode_id, :stage, :status, :note, :created_at,
                    :updated_at, :source, :tool, :title, :detail)""",
                approval,
            )
            self._audit_locked("approval", f"approval.{status}", subject_type="approval", subject_id=approval["id"],
                               detail={"kind": kind, "source": source, "provider": provider, "operation": operation,
                                       "tool": tool, "amount_usd": float(amount_usd)})
        return approval

    def set_approval_status(self, approval_id: str, status: str) -> None:
        with self._lock, self._conn:
            if self._closed:
                raise RuntimeError("Database is closed")
            cur = self._conn.execute("UPDATE approvals SET status = ?, updated_at = ? WHERE id = ?",
                                     (status, now(), approval_id))
            if cur.rowcount:
                self._audit_locked("approval", f"approval.{status}", subject_type="approval", subject_id=approval_id)

    def get_approval(self, approval_id: str) -> dict | None:
        row = self._execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
        return dict(row) if row else None

    def approvals(self, *, status: str | None = None, episode_id: str | None = None) -> list[dict]:
        sql = "SELECT * FROM approvals WHERE 1=1"
        params: list = []
        if status:
            sql += " AND status = ?"
            params.append(status)
        if episode_id:
            sql += " AND episode_id = ?"
            params.append(episode_id)
        sql += " ORDER BY created_at DESC"
        return [dict(row) for row in self._execute(sql, tuple(params)).fetchall()]

    def granted_content(self, episode_id: str, stage: str) -> dict | None:
        row = self._execute(
            """SELECT * FROM approvals
               WHERE kind = 'content' AND episode_id = ? AND stage = ? AND status = 'granted'
               ORDER BY created_at DESC LIMIT 1""",
            (episode_id, stage),
        ).fetchone()
        return dict(row) if row else None

    def add_ledger(
        self,
        *,
        episode_id: str,
        provider: str,
        operation: str,
        estimated_usd: float | None,
        actual_usd: float | None,
        mock: bool,
        approval_id: str,
        note: str,
    ) -> int:
        stamp = now()
        with self._lock, self._conn:
            if self._closed:
                raise RuntimeError("Database is closed")
            cur = self._conn.execute(
                """INSERT INTO ledger
                   (ts, episode_id, provider, operation, estimated_usd, actual_usd, mock, approval_id, note)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (stamp, episode_id, provider, operation, estimated_usd, actual_usd, 1 if mock else 0,
                 approval_id, note),
            )
            ledger_id = int(cur.lastrowid)
            # model_usage: one row per gate-ledger call (provider usage going forward; tokens when known)
            run = re.search(r"\brun:([A-Za-z0-9_.:-]{1,80})", note or "")
            self._conn.execute(
                "INSERT INTO model_usage (ts, ledger_id, provider, operation, run_id, episode_id, approval_id, "
                "estimated_usd, actual_usd, mock, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (stamp, ledger_id, provider, operation, run.group(1).rstrip(";") if run else "", episode_id or "",
                 approval_id or "", estimated_usd, actual_usd, 1 if mock else 0,
                 "mock" if mock else ("reserved" if actual_usd is None else "charged")))
        return ledger_id

    def update_ledger_entry(self, ledger_id: int, *, actual_usd: float | None, note: str) -> None:
        """Finalize one pre-call reservation; an unknown charge stays NULL."""
        with self._lock, self._conn:
            if self._closed:
                raise RuntimeError("Database is closed")
            result = self._conn.execute(
                "UPDATE ledger SET actual_usd = ?, note = ? WHERE id = ? AND actual_usd IS NULL",
                (actual_usd, note, ledger_id))
            if result.rowcount == 1:
                self._conn.execute("UPDATE model_usage SET actual_usd = ?, status = ? WHERE ledger_id = ?",
                                   (actual_usd, "unknown" if actual_usd is None else "charged", ledger_id))
        if result.rowcount != 1:
            raise ValueError("Metered ledger reservation is missing or already finalized")

    def ledger(self, episode_id: str | None = None) -> list[dict]:
        if episode_id:
            rows = self._execute(
                "SELECT * FROM ledger WHERE episode_id = ? ORDER BY id",
                (episode_id,),
            ).fetchall()
        else:
            rows = self._execute("SELECT * FROM ledger ORDER BY id").fetchall()
        return [dict(row) for row in rows]

    def spent_usd(self) -> float:
        row = self._execute(
            "SELECT COALESCE(SUM(COALESCE(actual_usd, estimated_usd, 0)), 0) AS total FROM ledger WHERE mock = 0"
        ).fetchone()
        return float(row["total"] or 0)
