"""Append-only audit log.

Event kinds: approval, vault_read, outbound_send, machine_control,
settings_change. Stored as JSONL under <data_dir>/audit/ now; the
AuditRepository protocol lets Phase 1 swap in a DB table.

Secret values are never stored: detail fields whose names look secret are
replaced by a marker, and every string is redacted with the known secrets
(from registered providers plus ``extra_secrets``).
"""

from __future__ import annotations

import json
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Iterable, Protocol

from .logging import known_secrets, scrub

KINDS = frozenset({"approval", "vault_read", "outbound_send", "machine_control", "settings_change"})
_SECRET_KEY = re.compile(
    r"(secret|password|passwd|token|api[_-]?key|credential|private[_-]?key|^value)$", re.IGNORECASE)
WITHHELD = "[withheld]"


class AuditRepository(Protocol):
    def append(self, event: dict[str, Any]) -> None: ...
    def query(self, *, kind: str | None = None, limit: int = 100) -> list[dict[str, Any]]: ...


def _strip(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: (WITHHELD if _SECRET_KEY.search(str(k)) else _strip(v)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_strip(v) for v in value]
    return value


def _drop(value: Any, secrets: list[str]) -> Any:
    if isinstance(value, str):
        for s in secrets:
            if len(s) >= 4:
                value = value.replace(s, "[redacted]")
        return value
    if isinstance(value, dict):
        return {k: _drop(v, secrets) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_drop(v, secrets) for v in value]
    return value


class JsonlAuditRepository:
    def __init__(self, data_dir: str | Path):
        self.path = Path(data_dir) / "audit" / "audit.jsonl"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def append(self, event: dict[str, Any]) -> None:
        line = json.dumps(event, ensure_ascii=False, default=str)
        with self._lock, open(self.path, "a", encoding="utf-8") as fh:  # append-only
            fh.write(line + "\n")

    def query(self, *, kind: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        out = []
        with open(self.path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if kind is None or ev.get("kind") == kind:
                    out.append(ev)
        return out[-limit:]


class MemoryAuditRepository:
    def __init__(self):
        self.events: list[dict[str, Any]] = []

    def append(self, event):
        self.events.append(dict(event))

    def query(self, *, kind=None, limit=100):
        return [e for e in self.events if kind is None or e["kind"] == kind][-limit:]


_repo: AuditRepository | None = None


def set_audit_repository(repo: AuditRepository | None) -> None:
    global _repo
    _repo = repo


def get_audit_repository() -> AuditRepository | None:
    return _repo


def configure(data_dir: str | Path) -> AuditRepository:
    repo = JsonlAuditRepository(data_dir)
    set_audit_repository(repo)
    return repo


def audit(kind: str, action: str, *, actor: str = "system", target: str = "",
          outcome: str = "ok", details: dict[str, Any] | None = None,
          extra_secrets: Iterable[str] = ()) -> dict[str, Any]:
    """Build, sanitise and append an audit event. Returns the stored event."""
    if kind not in KINDS:
        raise ValueError(f"unknown audit kind: {kind}")
    secrets = known_secrets() + [str(s) for s in extra_secrets if s]
    event = {"id": uuid.uuid4().hex, "ts": time.time(), "kind": kind, "action": action,
             "actor": actor, "target": target, "outcome": outcome,
             "details": _strip(details or {})}
    # Drop exact secrets entirely first (redact() would keep a masked tail),
    # then apply the generic secret patterns.
    event = scrub(_drop(event, sorted(secrets, key=len, reverse=True)), [])
    if _repo is not None:
        _repo.append(event)
    return event
