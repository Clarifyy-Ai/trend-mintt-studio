"""Copy-only import of v0.6 data (studio.db, memory.db) into the new stores.

Guarantees:
- The old files are opened read-only (sqlite ``mode=ro`` URI); they are never modified,
  moved or deleted. tmi.db.Database is deliberately NOT used because it runs schema
  migrations (writes) on open.
- Idempotent: completion is recorded in AppMeta (``legacy_import.v06.completed``) and a
  second run is a no-op unless ``force=True``.
- Destinations:
    * tmi/store AppMeta: agent roster snapshot, ledger summary, row counts.
    * tmi/memory MemoryStore.import_legacy: legacy memory.db rows + per-agent memory notes.
    * tmi/library: one Markdown transcript per legacy conversation.

CLI hook: ``run_import(dry_run=True)`` returns a report dict (dry run writes nothing).
"""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from tmi import paths

MARKER_KEY = "legacy_import.v06.completed"
META_PREFIX = "legacy_v06."
LIBRARY_FOLDER = "/legacy-v0.6/conversations"


# ---------------------------------------------------------------- discovery / reading
def find_legacy_dir(candidates: list[Path] | None = None) -> Path | None:
    """First directory containing a v0.6 studio.db (new data dir, then ./data in source)."""
    for d in candidates or [paths.data_dir(), paths.legacy_data_dir()]:
        if (Path(d) / "studio.db").is_file():
            return Path(d)
    return None


def _ro_connect(path: Path) -> sqlite3.Connection:
    uri = "file:" + Path(path).resolve().as_posix() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _rows(conn: sqlite3.Connection, table: str, order: str = "") -> list[dict]:
    if table not in _tables(conn):
        return []
    sql = f'SELECT * FROM "{table}"' + (f" ORDER BY {order}" if order else "")
    return [dict(r) for r in conn.execute(sql)]


def read_legacy(legacy_dir: Path) -> dict[str, Any]:
    """Read everything we migrate from the legacy dir, read-only."""
    data: dict[str, Any] = {"agents": [], "conversations": [], "messages": [], "ledger": [],
                            "app_state_keys": [], "memories": [], "counts": {}}
    studio = Path(legacy_dir) / "studio.db"
    with closing(_ro_connect(studio)) as conn:
        for t in sorted(_tables(conn)):
            if not t.startswith("sqlite_"):
                data["counts"][t] = conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
        data["agents"] = _rows(conn, "agents", "created_at")
        data["conversations"] = _rows(conn, "conversations", "created_at")
        data["messages"] = _rows(conn, "messages", "id")
        data["ledger"] = _rows(conn, "ledger", "id")
        data["app_state_keys"] = sorted(r["key"] for r in _rows(conn, "app_state"))
    mem = Path(legacy_dir) / "memory.db"
    if mem.is_file():
        with closing(_ro_connect(mem)) as conn:
            data["memories"] = _rows(conn, "memories", "id")
    return data


# ---------------------------------------------------------------- transforms
def _memory_rows(data: dict) -> list[dict]:
    rows = [{"text": m.get("text", ""), "category": m.get("category") or "fact"} for m in data["memories"]]
    for a in data["agents"]:
        for line in str(a.get("memory") or "").splitlines():
            line = line.strip().lstrip("-*").strip()
            if len(line) >= 2:
                rows.append({"text": line, "category": "fact"})
    return [r for r in rows if len(str(r["text"]).strip()) >= 2]


def _transcripts(data: dict) -> list[tuple[str, str]]:
    """(filename, markdown) per conversation; messages without a conversation go per agent."""
    agents = {a["id"]: a.get("name") or a["id"] for a in data["agents"]}
    by_conv: dict[str, list[dict]] = {}
    for m in data["messages"]:
        key = m.get("conversation_id") or f"agent-{m.get('agent_id', 'unknown')}"
        by_conv.setdefault(key, []).append(m)
    titles = {c["id"]: c for c in data["conversations"]}
    out = []
    for key, msgs in by_conv.items():
        conv = titles.get(key, {})
        agent = agents.get(conv.get("agent_id") or msgs[0].get("agent_id"), "unknown")
        title = conv.get("title") or f"Untitled ({agent})"
        lines = [f"# {title}", "", f"- Agent: {agent}", f"- Legacy id: {key}",
                 f"- Created: {conv.get('created_at') or msgs[0].get('created_at', '')}", ""]
        for m in msgs:
            lines += [f"**{m.get('role', '?')}** ({m.get('created_at', '')}):", "", str(m.get("content", "")), ""]
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in key)[:80] or "conversation"
        out.append((f"{safe}.md", "\n".join(lines)))
    return out


def _ledger_summary(data: dict) -> dict:
    total = sum(float(r.get("actual_usd") or 0) for r in data["ledger"] if not r.get("mock"))
    return {"entries": len(data["ledger"]), "actual_usd_total": round(total, 6)}


def _agent_snapshot(data: dict) -> list[dict]:
    keep = ("id", "name", "provider", "model", "context_label", "system_prompt", "enabled_tools", "created_at")
    return [{k: a.get(k) for k in keep} for a in data["agents"]]


# ---------------------------------------------------------------- AppMeta helpers
def _meta_get(key: str, url: str | None) -> str | None:
    from tmi.store import session_scope
    from tmi.store.models import AppMeta

    with session_scope(url) as s:
        row = s.get(AppMeta, key)
        return row.value if row else None


def _meta_set(items: dict[str, str], url: str | None) -> None:
    from tmi.store import session_scope
    from tmi.store.models import AppMeta

    with session_scope(url) as s:
        for k, v in items.items():
            row = s.get(AppMeta, k)
            if row is None:
                s.add(AppMeta(key=k, value=v))
            else:
                row.value = v


# ---------------------------------------------------------------- entry point
def run_import(dry_run: bool = True, *, legacy_dir: Path | str | None = None, store_url: str | None = None,
               memory_store=None, library=None, force: bool = False) -> dict:
    """Import v0.6 data. Returns a report; with dry_run=True nothing is written anywhere."""
    report: dict[str, Any] = {"dry_run": dry_run, "status": "", "legacy_dir": None, "source_counts": {},
                              "planned": {}, "imported": {}, "errors": []}
    src = Path(legacy_dir) if legacy_dir is not None else find_legacy_dir()
    if src is None or not (src / "studio.db").is_file():
        report["status"] = "no_legacy_data"
        return report
    report["legacy_dir"] = str(src)

    previous = _meta_get(MARKER_KEY, store_url)
    if previous and not force:
        report["status"] = "already_imported"
        report["previous"] = json.loads(previous)
        return report

    data = read_legacy(src)
    mem_rows, transcripts = _memory_rows(data), _transcripts(data)
    report["source_counts"] = data["counts"] | {"memory.db:memories": len(data["memories"])}
    report["planned"] = {"meta_keys": 4, "memory_facts": len(mem_rows), "library_transcripts": len(transcripts)}
    if dry_run:
        report["status"] = "dry_run"
        return report

    imported = report["imported"]
    _meta_set({
        META_PREFIX + "agents": json.dumps(_agent_snapshot(data)),
        META_PREFIX + "ledger_summary": json.dumps(_ledger_summary(data)),
        META_PREFIX + "app_state_keys": json.dumps(data["app_state_keys"]),
        META_PREFIX + "source_counts": json.dumps(report["source_counts"]),
    }, store_url)
    imported["meta_keys"] = 4

    try:
        if memory_store is None:
            from tmi.memory.store import default_store
            memory_store = default_store()
        imported["memory_facts"] = memory_store.import_legacy(mem_rows)
    except Exception as exc:  # keep going; report it
        report["errors"].append(f"memory: {exc}")

    try:
        if library is None and transcripts:
            from tmi.library.store import Library
            library = Library()
        n = 0
        for name, md in transcripts:
            library.add(name, md.encode("utf-8"), folder=LIBRARY_FOLDER, mime="text/markdown",
                        tags=["legacy", "v0.6", "conversation"], source="legacy")
            n += 1
        imported["library_transcripts"] = n
    except Exception as exc:
        report["errors"].append(f"library: {exc}")

    report["status"] = "imported_with_errors" if report["errors"] else "imported"
    if not report["errors"]:
        _meta_set({MARKER_KEY: json.dumps({"at": time.time(), "legacy_dir": str(src), "imported": imported})},
                  store_url)
    return report
