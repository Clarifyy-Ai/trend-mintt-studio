"""SQLite persistence for orchestrated tasks: tables orch_* in the application DB (<data_dir>/studio.db;
a legacy <data_dir>/orchestrator.db is copied in once).

orch_tasks      one row per task (task-level fields, JSON)
orch_subtasks   one row per subtask = its checkpoint (status, output, runtime run state)
orch_events     append-only event log per task (seq is the SSE id)
orch_agents     custom agents

Everything written is redacted with the studio's secret values first.
"""

from __future__ import annotations

import json
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterable

from tmi.redact import redact


class OrchestratorStore:
    def __init__(self, path, secrets: Callable[[], Iterable[str]] | None = None):
        from tmi.db_core import ThreadLocalConnections, ensure_app_schema
        from tmi.db_core.consolidate import consolidate_legacy

        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._secrets = secrets or (lambda: [])
        self._lock = threading.RLock()
        self._pool = ThreadLocalConnections(self.path)  # one connection per thread (WAL)
        conn = self._pool.get()
        ensure_app_schema(conn)
        if self.path.name != "orchestrator.db":  # the app DB: copy a legacy orchestrator.db in once
            consolidate_legacy(conn, self.path.parent, only=("orchestrator.db",))

    @contextmanager
    def _conn(self):
        """This thread's connection inside a transaction (commit on success, rollback on error)."""
        conn = self._pool.get()
        with conn:
            yield conn

    def close(self) -> None:
        self._pool.close_all()

    def _clean(self, value, secrets: list[str]):
        """Redact string values only. Redacting the serialised JSON text would also hit keys and
        literals (a secret like "true" or "1730" turns ``"x": true`` into ``"x": ****true``)."""
        if isinstance(value, str):
            return redact(value, secrets)
        if isinstance(value, dict):
            return {str(k): self._clean(v, secrets) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [self._clean(v, secrets) for v in value]
        if value is None or isinstance(value, (bool, int, float)):
            return value
        return redact(str(value), secrets)

    def _dump(self, value) -> str:
        secrets = [s for s in self._secrets() if s and len(s) >= 4]
        return json.dumps(self._clean(value, secrets), ensure_ascii=False)

    @staticmethod
    def _load(text: str, fallback: dict | None = None) -> dict | None:
        """Rows written before the string-only redaction fix may be invalid JSON; never fail a read on them."""
        try:
            return json.loads(text)
        except ValueError:
            return fallback

    # ---------------------------------------------------------------- tasks
    def save_task(self, task: dict) -> None:
        data = {k: v for k, v in task.items() if k != "subtasks"}
        with self._lock, self._conn() as c:
            c.execute("INSERT OR REPLACE INTO orch_tasks (id, parent_id, created, updated, status, data) VALUES (?,?,?,?,?,?)",
                      (task["id"], task.get("parent_id"), task["created_at"], time.time(), task["status"],
                       self._dump(data)))

    def load_task(self, task_id: str) -> dict | None:
        with self._conn() as c:
            row = c.execute("SELECT data FROM orch_tasks WHERE id=?", (task_id,)).fetchone()
            if row is None:
                return None
            task = self._load(row["data"])
            if task is None:
                return None
            subs = c.execute("SELECT data FROM orch_subtasks WHERE task_id=? ORDER BY ord", (task_id,)).fetchall()
        task["subtasks"] = [x for x in (self._load(r["data"]) for r in subs) if x is not None]
        return task

    def list_tasks(self, status: str | None = None, limit: int = 50) -> list[str]:
        q, args = "SELECT id FROM orch_tasks", []
        if status:
            q += " WHERE status=?"
            args.append(status)
        q += " ORDER BY created DESC LIMIT ?"
        args.append(int(limit))
        with self._conn() as c:
            return [r["id"] for r in c.execute(q, args).fetchall()]

    def tasks_with_status(self, statuses: Iterable[str]) -> list[str]:
        statuses = list(statuses)
        marks = ",".join("?" * len(statuses))
        with self._conn() as c:
            return [r["id"] for r in c.execute(f"SELECT id FROM orch_tasks WHERE status IN ({marks})", statuses)]

    # ---------------------------------------------------------------- subtasks (checkpoints)
    def save_subtask(self, task_id: str, sub: dict, order: int) -> None:
        with self._lock, self._conn() as c:
            c.execute("INSERT OR REPLACE INTO orch_subtasks (task_id, id, ord, status, updated, data) VALUES (?,?,?,?,?,?)",
                      (task_id, sub["id"], order, sub["status"], time.time(), self._dump(sub)))

    def delete_subtasks(self, task_id: str) -> None:
        with self._lock, self._conn() as c:
            c.execute("DELETE FROM orch_subtasks WHERE task_id=?", (task_id,))

    # ---------------------------------------------------------------- events
    def add_event(self, task_id: str, type_: str, data: dict) -> dict:
        with self._lock, self._conn() as c:
            row = c.execute("SELECT COALESCE(MAX(seq), 0) AS s FROM orch_events WHERE task_id=?", (task_id,)).fetchone()
            seq = int(row["s"]) + 1
            ev = {"seq": seq, "ts": time.time(), "type": type_, "task_id": task_id, **data}
            text = self._dump(ev)
            c.execute("INSERT INTO orch_events (task_id, seq, ts, type, data) VALUES (?,?,?,?,?)",
                      (task_id, seq, ev["ts"], type_, text))
        return json.loads(text)

    def events(self, task_id: str, after: int = 0, limit: int = 500) -> list[dict]:
        with self._conn() as c:
            rows = c.execute("SELECT seq, ts, type, data FROM orch_events WHERE task_id=? AND seq>? ORDER BY seq LIMIT ?",
                             (task_id, int(after), int(limit))).fetchall()
        return [self._load(r["data"], {"seq": r["seq"], "ts": r["ts"], "type": r["type"], "task_id": task_id,
                                       "unreadable": True}) for r in rows]

    # ---------------------------------------------------------------- agents
    def save_agent(self, agent: dict) -> None:
        with self._lock, self._conn() as c:
            c.execute("INSERT OR REPLACE INTO orch_agents (id, created, data) VALUES (?, COALESCE("
                      "(SELECT created FROM orch_agents WHERE id=?), ?), ?)",
                      (agent["id"], agent["id"], time.time(), self._dump(agent)))

    def get_agent(self, agent_id: str) -> dict | None:
        with self._conn() as c:
            row = c.execute("SELECT data FROM orch_agents WHERE id=?", (agent_id,)).fetchone()
        return self._load(row["data"]) if row else None

    def list_agents(self) -> list[dict]:
        with self._conn() as c:
            rows = c.execute("SELECT data FROM orch_agents ORDER BY created").fetchall()
        return [a for a in (self._load(r["data"]) for r in rows) if a is not None]

    def delete_agent(self, agent_id: str) -> None:
        with self._lock, self._conn() as c:
            c.execute("DELETE FROM orch_agents WHERE id=?", (agent_id,))
