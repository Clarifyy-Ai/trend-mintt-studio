"""One memory store per data dir: ``<data_dir>/memory/memory_v2.db`` (tmi.memory.store.MemoryStore).

Every memory path goes through this module:
    * Auto chat tools ``memory_add`` / ``memory_search`` and ``recall`` / ``search_transcripts``
    * context injection (``tmi.agent.studio.context_text``) and "remember that ..." extraction
    * legacy ``/api/memory`` (via :class:`OwnerMemory`, same JSON shape as before) and ``/api/v1/memory``

Secrets are refused (not just redacted) for owner/agent writes: :func:`tmi.memory_store.secret_reason` is
the single rule. The legacy ``<data_dir>/memory.db`` (``tmi.memory_store``) is migrated once, on first
open, into the facts table; the old file is left in place untouched (marked migrated in the v2 settings).
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

from tmi.memory.store import MemoryStore, _norm

MAX_MEMORIES = 500        # owner-visible cap kept from the legacy store
MAX_TEXT = 500
OWNER_CATEGORIES = ("preference", "fact", "project", "person")
_MIGRATED_KEY = "migrated_legacy_memory_db"

_STORES: dict[str, MemoryStore] = {}
_LOCK = threading.Lock()


class MemoryRefused(ValueError):
    """str(err) is the reason shown to the owner / model."""


def store_for(data_dir) -> MemoryStore:
    """The one MemoryStore for a data dir (shared by every caller in the process)."""
    key = str(Path(data_dir).resolve())
    with _LOCK:
        store = _STORES.get(key)
        if store is None:
            store = _STORES[key] = MemoryStore(Path(data_dir) / "memory")
            try:
                migrate_legacy(store, Path(data_dir) / "memory.db")
            except Exception:  # noqa: BLE001 - a broken legacy file never blocks memory
                pass
        return store


def forget(data_dir) -> None:
    """Close and drop the cached store (tests, data-dir switches)."""
    key = str(Path(data_dir).resolve())
    with _LOCK:
        store = _STORES.pop(key, None)
    if store is not None:
        try:
            store.close()
        except Exception:  # noqa: BLE001
            pass


def migrate_legacy(store: MemoryStore, legacy_path: Path) -> int:
    """One-time copy of ``memory.db`` rows into v2 facts (text, category, pinned, provenance)."""
    if store._setting(_MIGRATED_KEY, False) or not Path(legacy_path).is_file():
        return 0
    conn = sqlite3.connect(f"file:{Path(legacy_path).as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute("SELECT * FROM memories ORDER BY id").fetchall()
    except sqlite3.Error:
        rows = []
    finally:
        conn.close()
    from tmi.memory_store import secret_reason

    n = 0
    for r in rows:
        r = dict(r)
        if secret_reason(str(r.get("text") or "")):
            continue  # never carry a secret-shaped row forward
        # force: migration is not a new memory; copy even if memory is currently off
        if store.add_fact(r.get("text") or "", r.get("category") or "fact",
                          source=r.get("source_conversation") or "legacy:memory.db",
                          pinned=bool(r.get("pinned")), force=True):
            n += 1
    store._set_setting(_MIGRATED_KEY, {"rows": n, "from": str(legacy_path)})
    return n


def check_text(text: str, category: str = "fact") -> tuple[str, str]:
    """Owner/agent write validation (legacy rules): non-empty, <=500 chars, known category, no secrets."""
    from tmi.memory_store import secret_reason

    text = " ".join(str(text or "").split())
    if not text:
        raise MemoryRefused("memory text is empty")
    if len(text) > MAX_TEXT:
        raise MemoryRefused(f"memory text longer than {MAX_TEXT} characters")
    if category not in OWNER_CATEGORIES + ("note",):
        raise MemoryRefused(f"category must be one of {', '.join(OWNER_CATEGORIES)}")
    reason = secret_reason(text)
    if reason:
        raise MemoryRefused(f"refused to store secret: {reason}")
    if not _norm(text):
        raise MemoryRefused("memory text has no content")
    return text, category


class OwnerMemory:
    """The legacy ``/api/memory`` + ``memory_add``/``memory_search`` API over the one v2 store.

    Row shape is kept: id, text, category, created_at, updated_at, source_conversation, pinned
    (+ duplicate on add, score on search). Ids are the v2 fact ids (strings)."""

    def __init__(self, store: MemoryStore, max_memories: int = MAX_MEMORIES):
        self.store, self.max_memories = store, max_memories

    @staticmethod
    def _row(f: dict) -> dict:
        out = {"id": f["id"], "text": f["text"], "category": f["category"], "created_at": f["created"],
               "updated_at": f["updated"], "source_conversation": f.get("source"), "pinned": bool(f["pinned"])}
        if "score" in f:
            out["score"] = f["score"]
        return out

    def add(self, text: str, category: str = "fact", *, source_conversation: str | None = None,
            pinned: bool = False) -> dict:
        text, category = check_text(text, category)
        existing = self.store._q("SELECT id FROM facts WHERE scope='owner' AND norm=?", (_norm(text),))
        if not existing and self.count() >= self.max_memories:
            raise MemoryRefused(f"memory is full ({self.max_memories} items); delete some first")
        # force: an explicit owner add works even with automatic memory off (legacy behaviour)
        f = self.store.add_fact(text, category, source=source_conversation, pinned=pinned, force=True)
        row = self._row(f)
        row["duplicate"] = bool(existing)
        return row

    def get(self, memory_id) -> dict | None:
        f = self.store.get_fact(str(memory_id))
        return self._row(f) if f else None

    def update(self, memory_id, *, text: str | None = None, category: str | None = None,
               pinned: bool | None = None) -> dict:
        current = self.get(memory_id)
        if not current:
            raise MemoryRefused(f"memory {memory_id} not found")
        new_text, new_cat = check_text(text if text is not None else current["text"], category or current["category"])
        clash = self.store._q("SELECT id FROM facts WHERE scope='owner' AND norm=? AND id<>?",
                              (_norm(new_text), str(memory_id)))
        if clash:
            raise MemoryRefused(f"duplicate of memory {clash[0]['id']}")
        f = self.store.update_fact(str(memory_id), text=new_text if text is not None else None,
                                   category=new_cat, pinned=pinned)
        return self._row(f)

    def delete(self, memory_id) -> bool:
        return self.store.delete_fact(str(memory_id))

    def list(self, query: str | None = None, category: str | None = None) -> list[dict]:
        sql, args = "SELECT * FROM facts WHERE 1=1", []
        if query:
            sql += " AND text LIKE ? ESCAPE '\\'"
            args.append("%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
        if category:
            sql += " AND category=?"
            args.append(category)
        sql += " ORDER BY pinned DESC, updated DESC, created DESC"
        return [self._row(self.store._fact(r)) for r in self.store._q(sql, args)]

    def count(self) -> int:
        return int(self.store._q("SELECT COUNT(*) AS n FROM facts")[0]["n"])

    def search(self, query: str, limit: int = 8) -> list[dict]:
        return [self._row(f) for f in self.store.recall(query or "", limit=limit, token_budget=10**6)]

    def context_block(self, user_message: str, max_chars: int = 800) -> str:
        return self.store.context_block(user_message or "")
