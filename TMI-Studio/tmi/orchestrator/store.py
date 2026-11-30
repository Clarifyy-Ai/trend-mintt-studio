"""SQLite persistence for orchestrated tasks: <data_dir>/orchestrator.db.

tasks      one row per task (task-level fields, JSON)
subtasks   one row per subtask = its checkpoint (status, output, runtime run state)
events     append-only event log per task (seq is the SSE id)
agents     custom agents

Everything written is redacted with the studio's secret values first.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterable

from tmi.redact import redact


class OrchestratorStore:
    def __init__(self, path, secrets: Callable[[], Iterable[str]] | None = None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._secrets = secrets or (lambda: [])
        self._lock = threading.RLock()
        with self._conn() as c:
            c.executescript(
                "CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, parent_id TEXT, created REAL, updated REAL,"
                " status TEXT, data TEXT);"
                "CREATE TABLE IF NOT EXISTS subtasks (task_id TEXT, id TEXT, ord INTEGER, status TEXT, updated REAL,"
                " data TEXT, PRIMARY KEY (task_id, id));"
                "CREATE TABLE IF NOT EXISTS events (task_id TEXT, seq INTEGER, ts REAL, type TEXT, data TEXT,"
                " PRIMARY KEY (task_id, seq));"
                "CREATE TABLE IF NOT EXISTS agents (id TEXT PRIMARY KEY, created REAL, data TEXT);")

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.path, timeout=15, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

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
            c.execute("INSERT OR REPLACE INTO tasks (id, parent_id, created, updated, status, data) VALUES (?,?,?,?,?,?)",
                      (task["id"], task.get("parent_id"), task["created_at"], time.time(), task["status"],
                       self._dump(data)))

    def load_task(self, task_id: str) -> dict | None:
        with self._conn() as c:
            row = c.execute("SELECT data FROM tasks WHERE id=?", (task_id,)).fetchone()
            if row is None:
                return None
            task = self._load(row["data"])
            if task is None:
                return None
            subs = c.execute("SELECT data FROM subtasks WHERE task_id=? ORDER BY ord", (task_id,)).fetchall()
        task["subtasks"] = [x for x in (self._load(r["data"]) for r in subs) if x is not None]
        return task

    def list_tasks(self, status: str | None = None, limit: int = 50) -> list[str]:
        q, args = "SELECT id FROM tasks", []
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
            return [r["id"] for r in c.execute(f"SELECT id FROM tasks WHERE status IN ({marks})", statuses)]

    # ---------------------------------------------------------------- subtasks (checkpoints)
    def save_subtask(self, task_id: str, sub: dict, order: int) -> None:
        with self._lock, self._conn() as c:
            c.execute("INSERT OR REPLACE INTO subtasks (task_id, id, ord, status, updated, data) VALUES (?,?,?,?,?,?)",
                      (task_id, sub["id"], order, sub["status"], time.time(), self._dump(sub)))

    def delete_subtasks(self, task_id: str) -> None:
        with self._lock, self._conn() as c:
            c.execute("DELETE FROM subtasks WHERE task_id=?", (task_id,))

    # ---------------------------------------------------------------- events
    def add_event(self, task_id: str, type_: str, data: dict) -> dict:
        with self._lock, self._conn() as c:
            row = c.execute("SELECT COALESCE(MAX(seq), 0) AS s FROM events WHERE task_id=?", (task_id,)).fetchone()
            seq = int(row["s"]) + 1
            ev = {"seq": seq, "ts": time.time(), "type": type_, "task_id": task_id, **data}
            text = self._dump(ev)
            c.execute("INSERT INTO events (task_id, seq, ts, type, data) VALUES (?,?,?,?,?)",
                      (task_id, seq, ev["ts"], type_, text))
        return json.loads(text)

    def events(self, task_id: str, after: int = 0, limit: int = 500) -> list[dict]:
        with self._conn() as c:
            rows = c.execute("SELECT seq, ts, type, data FROM events WHERE task_id=? AND seq>? ORDER BY seq LIMIT ?",
                             (task_id, int(after), int(limit))).fetchall()
        return [self._load(r["data"], {"seq": r["seq"], "ts": r["ts"], "type": r["type"], "task_id": task_id,
                                       "unreadable": True}) for r in rows]

    # ---------------------------------------------------------------- agents
    def save_agent(self, agent: dict) -> None:
        with self._lock, self._conn() as c:
            c.execute("INSERT OR REPLACE INTO agents (id, created, data) VALUES (?, COALESCE("
                      "(SELECT created FROM agents WHERE id=?), ?), ?)",
                      (agent["id"], agent["id"], time.time(), self._dump(agent)))

    def get_agent(self, agent_id: str) -> dict | None:
        with self._conn() as c:
            row = c.execute("SELECT data FROM agents WHERE id=?", (agent_id,)).fetchone()
        return self._load(row["data"]) if row else None

    def list_agents(self) -> list[dict]:
        with self._conn() as c:
            rows = c.execute("SELECT data FROM agents ORDER BY created").fetchall()
        return [a for a in (self._load(r["data"]) for r in rows) if a is not None]

    def delete_agent(self, agent_id: str) -> None:
        with self._lock, self._conn() as c:
            c.execute("DELETE FROM agents WHERE id=?", (agent_id,))
