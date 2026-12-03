"""SQLite-backed layered memory store (<data_dir>/memory/memory_v2.db)."""

from __future__ import annotations

import json
import math
import re
import sqlite3
import threading
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Callable, Iterable

from tmi import paths
from tmi.redact import redact

# LLM hooks. Extractor: (text) -> [{"text", "category"}]. Summarizer: (list[str]) -> str.
# Embedder: (text) -> list[float].
Extractor = Callable[[str], list]
Summarizer = Callable[[list], str]
Embedder = Callable[[str], list]

CATEGORIES = ("preference", "fact", "project", "person", "note")
WORKSTREAM_STATUSES = ("active", "paused", "done", "archived")

_EXTRA_SECRET = (
    re.compile(r"\b(sk|pk|rk)[-_](live|test|proj)?[-_]?[A-Za-z0-9_\-]{8,}"),
    re.compile(r"\b(ghp|gho|github_pat|xox[abp]|tvly)[-_][A-Za-z0-9_\-]{8,}"),
    re.compile(r"\bAKIA[0-9A-Z]{12,}"),
    re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}(?:\.[A-Za-z0-9_\-]+)?"),
    re.compile(r"\b(?:\d[ -]?){13,19}\b"),
)
_LABELLED = re.compile(
    r"\b(api[ _-]?key|secret|token|password|passwd|pwd|passcode|pin|otp|cvv|cvc)\b(\s*(?:is|[:=])\s*)(\S+)", re.I)


def redact_secrets(text: str) -> str:
    """Mask secrets: tmi.redact patterns, common token shapes, and labelled values (password: X)."""
    out = redact(text or "")
    for pat in _EXTRA_SECRET:
        out = pat.sub("****", out)
    out = _LABELLED.sub(lambda m: m.group(1) + m.group(2) + "****", out)
    return out


def _mock_extractor(text: str) -> list:
    try:
        from tmi.memory_store import extract_candidates
        return extract_candidates(text)
    except Exception:  # pragma: no cover
        return []


def _mock_summarizer(items: list) -> str:
    items = [str(i).strip() for i in items if str(i).strip()]
    if not items:
        return ""
    head = "; ".join(i[:120] for i in items[:10])
    more = f" (+{len(items) - 10} more)" if len(items) > 10 else ""
    return f"{len(items)} event(s): {head}{more}"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", text.lower()).split())


def _fts_query(q: str) -> str:
    return " OR ".join(f'"{w}"' for w in re.findall(r"\w+", q or ""))


def _cos(a: list, b: list) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


_SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS profile (key TEXT PRIMARY KEY, value TEXT, updated TEXT);
CREATE TABLE IF NOT EXISTS facts (
  id TEXT PRIMARY KEY, text TEXT NOT NULL, norm TEXT NOT NULL, category TEXT, pinned INTEGER DEFAULT 0,
  scope TEXT DEFAULT 'owner', source TEXT, embedding TEXT, created TEXT, updated TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS facts_norm ON facts(scope, norm);
CREATE VIRTUAL TABLE IF NOT EXISTS facts_fts USING fts5(id UNINDEXED, text);
CREATE TABLE IF NOT EXISTS journal (day TEXT PRIMARY KEY, summary TEXT, entries TEXT, updated TEXT);
CREATE TABLE IF NOT EXISTS workstreams (
  id TEXT PRIMARY KEY, title TEXT, status TEXT, decisions TEXT, next_steps TEXT, links TEXT,
  created TEXT, updated TEXT);
CREATE TABLE IF NOT EXISTS transcripts (
  id TEXT PRIMARY KEY, conversation_id TEXT, role TEXT, text TEXT, ts TEXT);
CREATE VIRTUAL TABLE IF NOT EXISTS transcripts_fts USING fts5(id UNINDEXED, conversation_id UNINDEXED, text);
"""


class MemoryStore:
    def __init__(self, root: Path | str | None = None, *, extractor: Extractor | None = None,
                 summarizer: Summarizer | None = None, embedder: Embedder | None = None):
        base = Path(root) if root is not None else paths.data_dir() / "memory"
        base.mkdir(parents=True, exist_ok=True)
        self.path = base / "memory_v2.db"
        self.extractor = extractor or _mock_extractor
        self.summarizer = summarizer or _mock_summarizer
        self.embedder = embedder
        self._lock = threading.RLock()
        from tmi.db_core import connect, migrate
        from tmi.db_core.schemas import MEMORY

        self._db = connect(self.path, shared=True)  # WAL + pragmas; access serialised by self._lock
        with self._lock:
            migrate(self._db, MEMORY)  # v1 = the schema this store created before (tmi/db_core/schemas.py)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def _q(self, sql: str, args=()):
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    def _w(self, *stmts) -> int:
        n = 0
        with self._lock:
            for sql, args in stmts:
                n += self._db.execute(sql, args).rowcount
            self._db.commit()
        return n

    # ------------------------------------------------------------ settings ---
    def _setting(self, key: str, default=None):
        r = self._q("SELECT value FROM settings WHERE key=?", (key,))
        return json.loads(r[0]["value"]) if r else default

    def _set_setting(self, key: str, value) -> None:
        self._w(("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, json.dumps(value))))

    @property
    def enabled(self) -> bool:
        return bool(self._setting("enabled", True))

    def set_enabled(self, on: bool) -> None:
        self._set_setting("enabled", bool(on))

    def get_settings(self) -> dict:
        return {"enabled": self.enabled, "share_with_teammates": bool(self._setting("share_with_teammates", False))}

    def update_settings(self, **kw) -> dict:
        for k in ("enabled", "share_with_teammates"):
            if kw.get(k) is not None:
                self._set_setting(k, bool(kw[k]))
        return self.get_settings()

    # ------------------------------------------------------------- profile ---
    def set_profile(self, key: str, value) -> dict:
        key = str(key or "").strip()
        if not key:
            raise ValueError("profile key required")
        val = json.loads(redact_secrets(json.dumps(value)))
        self._w(("INSERT OR REPLACE INTO profile VALUES (?,?,?)", (key, json.dumps(val), _now())))
        return {"key": key, "value": val}

    def get_profile(self) -> dict:
        return {r["key"]: json.loads(r["value"]) for r in self._q("SELECT * FROM profile ORDER BY key")}

    def delete_profile(self, key: str) -> bool:
        return self._w(("DELETE FROM profile WHERE key=?", (key,))) > 0

    # --------------------------------------------------------------- facts ---
    @staticmethod
    def _fact(r) -> dict:
        return {"id": r["id"], "text": r["text"], "category": r["category"], "pinned": bool(r["pinned"]),
                "scope": r["scope"], "source": r["source"], "created": r["created"], "updated": r["updated"]}

    def add_fact(self, text: str, category: str = "fact", *, source: str | None = None,
                 scope: str = "owner", pinned: bool = False, force: bool = False) -> dict | None:
        """Store a fact (redacted). Dedupes by normalized text within a scope and records provenance.
        Returns None when memory is switched off, unless ``force`` (an explicit owner add or migration)."""
        if not self.enabled and not force:
            return None
        clean = redact_secrets(str(text or "").strip())
        if len(clean) < 2:
            raise ValueError("fact text too short")
        if category not in CATEGORIES:
            category = "fact"
        norm, now = _norm(clean), _now()
        existing = self._q("SELECT id FROM facts WHERE scope=? AND norm=?", (scope, norm))
        if existing:
            fid = existing[0]["id"]
            self._w(("UPDATE facts SET updated=?, source=COALESCE(?, source), pinned=MAX(pinned, ?) WHERE id=?",
                     (now, source, int(pinned), fid)))
            return self.get_fact(fid)
        emb = json.dumps(self.embedder(clean)) if self.embedder else None
        fid = uuid.uuid4().hex[:12]
        self._w(("INSERT INTO facts VALUES (?,?,?,?,?,?,?,?,?,?)",
                 (fid, clean, norm, category, int(pinned), scope, source, emb, now, now)),
                ("INSERT INTO facts_fts (id, text) VALUES (?,?)", (fid, clean)))
        return self.get_fact(fid)

    def get_fact(self, fid: str) -> dict | None:
        r = self._q("SELECT * FROM facts WHERE id=?", (fid,))
        return self._fact(r[0]) if r else None

    def list_facts(self, *, scope: str | None = None, category: str | None = None, limit: int = 200) -> list[dict]:
        sql, args = "SELECT * FROM facts WHERE 1=1", []
        if scope:
            sql += " AND scope=?"
            args.append(scope)
        if category:
            sql += " AND category=?"
            args.append(category)
        sql += " ORDER BY pinned DESC, updated DESC LIMIT ?"
        args.append(int(limit))
        return [self._fact(r) for r in self._q(sql, args)]

    def update_fact(self, fid: str, *, text: str | None = None, category: str | None = None,
                    pinned: bool | None = None) -> dict | None:
        if not self.get_fact(fid):
            return None
        stmts = []
        if text is not None:
            clean = redact_secrets(text.strip())
            emb = json.dumps(self.embedder(clean)) if self.embedder else None
            stmts += [("UPDATE facts SET text=?, norm=?, embedding=? WHERE id=?", (clean, _norm(clean), emb, fid)),
                      ("UPDATE facts_fts SET text=? WHERE id=?", (clean, fid))]
        if category is not None and category in CATEGORIES:
            stmts.append(("UPDATE facts SET category=? WHERE id=?", (category, fid)))
        if pinned is not None:
            stmts.append(("UPDATE facts SET pinned=? WHERE id=?", (int(pinned), fid)))
        stmts.append(("UPDATE facts SET updated=? WHERE id=?", (_now(), fid)))
        self._w(*stmts)
        return self.get_fact(fid)

    def delete_fact(self, fid: str) -> bool:
        return self._w(("DELETE FROM facts WHERE id=?", (fid,)), ("DELETE FROM facts_fts WHERE id=?", (fid,))) > 0

    def extract_and_store(self, text: str, *, source: str | None = None, scope: str = "owner") -> list[dict]:
        """Run the injected extractor (mock: regex 'remember ...') over text and store results."""
        if not self.enabled:
            return []
        out = []
        for cand in self.extractor(redact_secrets(text or "")) or []:
            if isinstance(cand, str):
                cand = {"text": cand}
            t = (cand.get("text") or "").strip()
            if len(t) >= 2:
                f = self.add_fact(t, cand.get("category", "fact"), source=source, scope=scope)
                if f:
                    out.append(f)
        return out

    # -------------------------------------------------------------- recall ---
    def recall(self, query: str, *, limit: int = 8, scope: str | None = None, token_budget: int = 800) -> list[dict]:
        """Hybrid recall: FTS5 bm25 plus cosine similarity when an embedder is injected, a pinned
        boost, then trimmed to a rough token budget (4 chars ~ 1 token)."""
        scores: dict[str, float] = {}
        fq = _fts_query(query)
        if fq:
            for r in self._q("SELECT id, bm25(facts_fts) AS s FROM facts_fts WHERE facts_fts MATCH ? "
                             "ORDER BY s LIMIT 50", (fq,)):
                scores[r["id"]] = scores.get(r["id"], 0.0) + 1.0 + min(5.0, -r["s"])  # bm25 is negative; lower=better
        if self.embedder and query:
            qv = self.embedder(query)
            for r in self._q("SELECT id, embedding FROM facts WHERE embedding IS NOT NULL"):
                c = _cos(qv, json.loads(r["embedding"]))
                if c > 0.2:
                    scores[r["id"]] = scores.get(r["id"], 0.0) + c
        results = []
        for fid, s in scores.items():
            f = self.get_fact(fid)
            if not f or (scope and f["scope"] != scope):
                continue
            f["score"] = round(s + (0.25 if f["pinned"] else 0.0), 4)
            results.append(f)
        results.sort(key=lambda f: f["score"], reverse=True)
        out, used = [], 0
        for f in results[:limit]:
            cost = max(1, len(f["text"]) // 4)
            if out and used + cost > token_budget:
                break
            used += cost
            out.append(f)
        return out

    def context_block(self, query: str, **kw) -> str:
        """Compact text for prompt injection: profile plus recalled facts. Empty when disabled."""
        if not self.enabled:
            return ""
        lines = [f"- {k}: {v}" for k, v in self.get_profile().items()]
        pinned = [f for f in self.list_facts(limit=50) if f["pinned"]]
        seen = {f["id"] for f in pinned}
        lines += [f"- {f['text']}" for f in pinned]
        lines += [f"- {f['text']}" for f in self.recall(query, **kw) if f["id"] not in seen]
        return ("Known about the user:\n" + "\n".join(lines)) if lines else ""

    # ------------------------------------------------------------- journal ---
    def journal_get(self, day: str) -> dict | None:
        r = self._q("SELECT * FROM journal WHERE day=?", (day,))
        if not r:
            return None
        r = r[0]
        return {"day": r["day"], "summary": r["summary"], "entries": json.loads(r["entries"]), "updated": r["updated"]}

    def journal_add(self, entry: str, day: str | None = None) -> dict:
        day = day or date.today().isoformat()
        cur = self.journal_get(day)
        entries = (cur["entries"] if cur else []) + [redact_secrets(str(entry))]
        self._w(("INSERT OR REPLACE INTO journal VALUES (?,?,?,?)",
                 (day, cur["summary"] if cur else None, json.dumps(entries), _now())))
        return self.journal_get(day)

    def summarize_day(self, day: str | None = None) -> dict:
        """Write the daily summary with the injected summarizer (mock: deterministic digest)."""
        day = day or date.today().isoformat()
        cur = self.journal_get(day)
        entries = cur["entries"] if cur else []
        summary = redact_secrets(self.summarizer(entries) or "")
        self._w(("INSERT OR REPLACE INTO journal VALUES (?,?,?,?)", (day, summary, json.dumps(entries), _now())))
        return self.journal_get(day)

    def journal_list(self, limit: int = 30) -> list[dict]:
        return [self.journal_get(r["day"]) for r in self._q("SELECT day FROM journal ORDER BY day DESC LIMIT ?", (limit,))]

    # --------------------------------------------------------- workstreams ---
    @staticmethod
    def _ws(r) -> dict:
        return {"id": r["id"], "title": r["title"], "status": r["status"], "decisions": json.loads(r["decisions"]),
                "next_steps": json.loads(r["next_steps"]), "links": json.loads(r["links"]),
                "created": r["created"], "updated": r["updated"]}

    def create_workstream(self, title: str, *, status: str = "active") -> dict:
        if not str(title or "").strip():
            raise ValueError("title required")
        if status not in WORKSTREAM_STATUSES:
            raise ValueError(f"status must be one of {WORKSTREAM_STATUSES}")
        wid, now = uuid.uuid4().hex[:12], _now()
        self._w(("INSERT INTO workstreams VALUES (?,?,?,?,?,?,?,?)",
                 (wid, redact_secrets(title.strip()), status, "[]", "[]", "{}", now, now)))
        return self.get_workstream(wid)

    def get_workstream(self, wid: str) -> dict | None:
        r = self._q("SELECT * FROM workstreams WHERE id=?", (wid,))
        return self._ws(r[0]) if r else None

    def list_workstreams(self, status: str | None = None) -> list[dict]:
        if status:
            rows = self._q("SELECT * FROM workstreams WHERE status=? ORDER BY updated DESC", (status,))
        else:
            rows = self._q("SELECT * FROM workstreams ORDER BY updated DESC")
        return [self._ws(r) for r in rows]

    def update_workstream(self, wid: str, *, title: str | None = None, status: str | None = None,
                          add_decision: str | None = None, next_steps: Iterable[str] | None = None,
                          link: tuple[str, str] | None = None) -> dict | None:
        """link=(kind, id), kind being chat|task|file."""
        ws = self.get_workstream(wid)
        if not ws:
            return None
        if status is not None and status not in WORKSTREAM_STATUSES:
            raise ValueError(f"status must be one of {WORKSTREAM_STATUSES}")
        if title is not None:
            ws["title"] = redact_secrets(title)
        if status is not None:
            ws["status"] = status
        if add_decision:
            ws["decisions"].append({"text": redact_secrets(add_decision), "at": _now()})
        if next_steps is not None:
            ws["next_steps"] = [redact_secrets(s) for s in next_steps]
        if link:
            kind, ref = link
            refs = ws["links"].setdefault(kind, [])
            if ref not in refs:
                refs.append(ref)
        self._w(("UPDATE workstreams SET title=?, status=?, decisions=?, next_steps=?, links=?, updated=? WHERE id=?",
                 (ws["title"], ws["status"], json.dumps(ws["decisions"]), json.dumps(ws["next_steps"]),
                  json.dumps(ws["links"]), _now(), wid)))
        return self.get_workstream(wid)

    def delete_workstream(self, wid: str) -> bool:
        return self._w(("DELETE FROM workstreams WHERE id=?", (wid,))) > 0

    # --------------------------------------------------------- transcripts ---
    def log_message(self, conversation_id: str, role: str, text: str) -> dict:
        mid, now = uuid.uuid4().hex[:12], _now()
        clean = redact_secrets(str(text or ""))
        self._w(("INSERT INTO transcripts VALUES (?,?,?,?,?)", (mid, conversation_id, role, clean, now)),
                ("INSERT INTO transcripts_fts (id, conversation_id, text) VALUES (?,?,?)", (mid, conversation_id, clean)))
        return {"id": mid, "conversation_id": conversation_id, "role": role, "text": clean, "ts": now}

    def get_transcript(self, conversation_id: str) -> list[dict]:
        return [dict(r) for r in self._q("SELECT * FROM transcripts WHERE conversation_id=? ORDER BY rowid", (conversation_id,))]

    def search_transcripts(self, query: str, limit: int = 20) -> list[dict]:
        fq = _fts_query(query)
        if not fq:
            return []
        ids = [r["id"] for r in self._q(
            "SELECT id FROM transcripts_fts WHERE transcripts_fts MATCH ? ORDER BY bm25(transcripts_fts) LIMIT ?", (fq, limit))]
        out = []
        for i in ids:
            r = self._q("SELECT * FROM transcripts WHERE id=?", (i,))
            if r:
                out.append(dict(r[0]))
        return out

    # -------------------------------------------------------------- export ---
    def export(self) -> dict:
        return {"settings": self.get_settings(), "profile": self.get_profile(), "facts": self.list_facts(limit=10**9),
                "journal": self.journal_list(limit=10**9), "workstreams": self.list_workstreams()}

    def import_legacy(self, legacy_rows: Iterable[dict]) -> int:
        """Migrate tmi.memory_store rows (dicts with text/category), without the 500-row cap."""
        n = 0
        for row in legacy_rows:
            if self.add_fact(row.get("text", ""), row.get("category", "fact"), source="legacy"):
                n += 1
        return n


_default: MemoryStore | None = None
_default_lock = threading.Lock()


def default_store() -> MemoryStore:
    global _default
    with _default_lock:
        if _default is None:
            _default = MemoryStore()
        return _default
