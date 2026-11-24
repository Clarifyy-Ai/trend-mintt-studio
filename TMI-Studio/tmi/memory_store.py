"""ChatGPT-style long-term memory in its own SQLite file (<data_dir>/memory.db).

No LLM calls: storage, FTS5 search (LIKE fallback), secret refusal, dedupe,
a 500-row cap, and a cheap regex extractor for explicit "remember" phrases.
"""

from __future__ import annotations

import re
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from tmi import paths
from tmi.redact import redact

CATEGORIES = ("preference", "fact", "project", "person")
MAX_MEMORIES = 500
MAX_TEXT = 500


class MemoryError(ValueError):
    """Raised when a memory is refused; str(err) is the reason."""


_SECRET_PATTERNS = (
    (re.compile(r"\b(sk|pk|rk)[-_](live|test|proj)?[-_]?[A-Za-z0-9_\-]{8,}"), "looks like an API key"),
    (re.compile(r"\bAIza[0-9A-Za-z\-_]{8,}"), "looks like an API key"),
    (re.compile(r"\b(ghp|gho|github_pat|xox[abp]|tvly)[-_][A-Za-z0-9_\-]{8,}"), "looks like an access token"),
    (re.compile(r"\bAKIA[0-9A-Z]{12,}"), "looks like an AWS key"),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"), "looks like a JWT"),
    (re.compile(r"\b(api[ _-]?key|secret|token|bearer)\b\s*(is|[:=])?\s*\S{8,}", re.I), "contains a key or token"),
    (re.compile(r"\b(password|passwd|pwd|passcode|pin)\b", re.I), "mentions a password or PIN"),
    (re.compile(r"\b(otp|one[- ]time (code|password)|verification code|2fa code)\b", re.I), "mentions a one-time code"),
    (re.compile(r"\b(?:\d[ -]?){13,19}\b"), "looks like a card or account number"),
    (re.compile(r"\b(cvv|cvc|ssn|aadhaar|social security)\b", re.I), "mentions a sensitive identifier"),
)


def secret_reason(text: str) -> str | None:
    """Return why `text` must not be stored, or None if it is safe."""
    for pattern, reason in _SECRET_PATTERNS:
        if pattern.search(text):
            return reason
    if redact(text) != text:
        return "contains a secret pattern"
    return None


def normalize(text: str) -> str:
    text = re.sub(r"[^\w\s]", " ", text.lower(), flags=re.UNICODE)
    return " ".join(text.split())


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _row(r: sqlite3.Row) -> dict:
    d = dict(r)
    d["pinned"] = bool(d["pinned"])
    d.pop("norm", None)
    d.pop("score", None)
    return d


class MemoryStore:
    def __init__(self, path: Path | str | None = None, max_memories: int = MAX_MEMORIES):
        self.path = Path(path) if path else paths.data_dir() / "memory.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.max_memories = max_memories
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS memories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                text TEXT NOT NULL,
                norm TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'fact',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                source_conversation TEXT,
                pinned INTEGER NOT NULL DEFAULT 0
            );
            CREATE UNIQUE INDEX IF NOT EXISTS memories_norm ON memories(norm);
            """
        )
        self.fts = True
        try:
            self._conn.executescript(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
                    text, content='memories', content_rowid='id', tokenize='unicode61');
                CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
                    INSERT INTO memories_fts(rowid, text) VALUES (new.id, new.text); END;
                CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
                    INSERT INTO memories_fts(memories_fts, rowid, text) VALUES ('delete', old.id, old.text); END;
                CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE OF text ON memories BEGIN
                    INSERT INTO memories_fts(memories_fts, rowid, text) VALUES ('delete', old.id, old.text);
                    INSERT INTO memories_fts(rowid, text) VALUES (new.id, new.text); END;
                """
            )
        except sqlite3.OperationalError:
            self.fts = False
        self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ---- validation -------------------------------------------------
    @staticmethod
    def _clean(text: str, category: str) -> tuple[str, str]:
        text = " ".join(str(text or "").split())
        if not text:
            raise MemoryError("memory text is empty")
        if len(text) > MAX_TEXT:
            raise MemoryError(f"memory text longer than {MAX_TEXT} characters")
        if category not in CATEGORIES:
            raise MemoryError(f"category must be one of {', '.join(CATEGORIES)}")
        reason = secret_reason(text)
        if reason:
            raise MemoryError(f"refused to store secret: {reason}")
        if not normalize(text):
            raise MemoryError("memory text has no content")
        return text, normalize(text)

    # ---- CRUD -------------------------------------------------------
    def add(self, text: str, category: str = "fact", *, source_conversation: str | None = None,
            pinned: bool = False) -> dict:
        """Store a memory. Returns the row (with `duplicate: True` if it already existed).
        Raises MemoryError with a reason when refused."""
        text, norm = self._clean(text, category)
        with self._lock:
            existing = self._conn.execute("SELECT * FROM memories WHERE norm=?", (norm,)).fetchone()
            if existing:
                ts = _now()
                self._conn.execute("UPDATE memories SET updated_at=? WHERE id=?", (ts, existing["id"]))
                self._conn.commit()
                row = _row(existing)
                row["updated_at"] = ts
                row["duplicate"] = True
                return row
            count = self._conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
            if count >= self.max_memories:
                raise MemoryError(f"memory is full ({self.max_memories} items); delete some first")
            ts = _now()
            cur = self._conn.execute(
                "INSERT INTO memories(text, norm, category, created_at, updated_at, source_conversation, pinned)"
                " VALUES (?,?,?,?,?,?,?)", (text, norm, category, ts, ts, source_conversation, int(pinned)))
            self._conn.commit()
            row = _row(self._conn.execute("SELECT * FROM memories WHERE id=?", (cur.lastrowid,)).fetchone())
            row["duplicate"] = False
            return row

    def get(self, memory_id: int) -> dict | None:
        with self._lock:
            r = self._conn.execute("SELECT * FROM memories WHERE id=?", (int(memory_id),)).fetchone()
        return _row(r) if r else None

    def update(self, memory_id: int, *, text: str | None = None, category: str | None = None,
               pinned: bool | None = None) -> dict:
        current = self.get(memory_id)
        if not current:
            raise MemoryError(f"memory {memory_id} not found")
        new_text, norm = self._clean(text if text is not None else current["text"],
                                     category or current["category"])
        with self._lock:
            clash = self._conn.execute("SELECT id FROM memories WHERE norm=? AND id<>?",
                                       (norm, int(memory_id))).fetchone()
            if clash:
                raise MemoryError(f"duplicate of memory {clash['id']}")
            self._conn.execute(
                "UPDATE memories SET text=?, norm=?, category=?, pinned=?, updated_at=? WHERE id=?",
                (new_text, norm, category or current["category"],
                 int(current["pinned"] if pinned is None else pinned), _now(), int(memory_id)))
            self._conn.commit()
        return self.get(memory_id)

    def delete(self, memory_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM memories WHERE id=?", (int(memory_id),))
            self._conn.commit()
        return cur.rowcount > 0

    def list(self, query: str | None = None, category: str | None = None) -> list[dict]:
        sql, params = "SELECT * FROM memories WHERE 1=1", []
        if query:
            sql += " AND text LIKE ? ESCAPE '\\'"
            params.append("%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
        if category:
            sql += " AND category=?"
            params.append(category)
        sql += " ORDER BY pinned DESC, updated_at DESC, id DESC"
        with self._lock:
            return [_row(r) for r in self._conn.execute(sql, params).fetchall()]

    def count(self) -> int:
        with self._lock:
            return self._conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]

    # ---- search -----------------------------------------------------
    @staticmethod
    def _terms(query: str) -> list[str]:
        stop = {"the", "a", "an", "is", "are", "my", "i", "me", "you", "what", "do", "to", "of",
                "and", "or", "in", "on", "for", "it", "that", "this", "with", "be", "about"}
        return [t for t in normalize(query).split() if t not in stop and len(t) > 1][:12]

    def search(self, query: str, limit: int = 8) -> list[dict]:
        """Relevance (bm25 / term hits) blended with recency; pinned rows get a boost."""
        terms = self._terms(query or "")
        if not terms:
            return []
        rows: list[tuple[float, sqlite3.Row]] = []
        with self._lock:
            if self.fts:
                match = " OR ".join('"%s"*' % t.replace('"', "") for t in terms)
                try:
                    found = self._conn.execute(
                        "SELECT m.*, bm25(memories_fts) AS score FROM memories_fts"
                        " JOIN memories m ON m.id = memories_fts.rowid WHERE memories_fts MATCH ?"
                        " LIMIT 200", (match,)).fetchall()
                    rows = [(-r["score"], r) for r in found]  # bm25: lower is better
                except sqlite3.OperationalError:
                    rows = []
            if not rows:
                clause = " OR ".join("norm LIKE ?" for _ in terms)
                found = self._conn.execute(f"SELECT * FROM memories WHERE {clause} LIMIT 200",
                                           [f"%{t}%" for t in terms]).fetchall()
                rows = [(float(sum(t in r["norm"] for t in terms)), r) for r in found]
        if not rows:
            return []
        top = max(s for s, _ in rows) or 1.0
        nowt = time.time()
        scored = []
        for s, r in rows:
            try:
                age_days = (nowt - datetime.fromisoformat(r["updated_at"]).timestamp()) / 86400
            except ValueError:
                age_days = 365
            recency = 1.0 / (1.0 + max(age_days, 0) / 30.0)
            score = 0.75 * (s / top) + 0.25 * recency + (0.1 if r["pinned"] else 0)
            scored.append((score, r["id"], r))
        scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
        out = []
        for score, _, r in scored[: max(1, int(limit))]:
            d = _row(r)
            d["score"] = round(score, 4)
            out.append(d)
        return out

    def context_block(self, user_message: str, max_chars: int = 800) -> str:
        """Compact bullet list of relevant (plus pinned) memories for the system prompt."""
        picked, seen = [], set()
        for m in self.list():
            if m["pinned"]:
                picked.append(m)
                seen.add(m["id"])
        for m in self.search(user_message or "", limit=8):
            if m["id"] not in seen:
                picked.append(m)
                seen.add(m["id"])
        if not picked:
            return ""
        lines, used = ["Known about the user:"], len("Known about the user:")
        for m in picked:
            line = f"- {m['text']}"
            if used + 1 + len(line) > max_chars:
                room = max_chars - used - 2
                if room > 20 and len(lines) == 1:
                    lines.append(line[: room - 1] + "…")
                break
            lines.append(line)
            used += 1 + len(line)
        return "\n".join(lines) if len(lines) > 1 else ""


# ---- heuristic extraction (no LLM) ----------------------------------
_EXTRACT = (
    (re.compile(r"(?:please\s+)?remember\s+(?:that\s+)?(.+)", re.I), None),
    (re.compile(r"(?:don'?t|do not)\s+forget\s+(?:that\s+)?(.+)", re.I), None),
    (re.compile(r"\bmy name is\s+(.+)", re.I), "person"),
    (re.compile(r"\bcall me\s+(.+)", re.I), "person"),
    (re.compile(r"\bI (prefer|like|love|always use|usually use)\s+(.+)", re.I), "preference"),
    (re.compile(r"\bI (don'?t like|hate|dislike|never use)\s+(.+)", re.I), "preference"),
    (re.compile(r"\b(?:I am|I'm) working on\s+(.+)", re.I), "project"),
    (re.compile(r"\bmy (?:project|channel|company|brand) is\s+(.+)", re.I), "project"),
)
_TELUGU = re.compile(r"(.+?)\s*(?:అని\s*)?గుర్తుంచుకో(?:ండి|ు)?|గుర్తుంచుకో(?:ండి|ు)?\s*[:,-]?\s*(.+)")


_QUESTION = re.compile(r"\?\s*$|^\s*(?:what|which|who|whom|where|when|why|how|do|does|did|can|could|will|would|"
                       r"should|is|are|have|has)\b|\b(?:do|did|can|could|will|would)\s+you\s+(?:still\s+)?"
                       r"(?:remember|recall)\b|ఏమి|ఏం|ఎవరు|ఎక్కడ|ఎప్పుడు|ఎందుకు|ఎలా", re.I)


def _guess_category(text: str) -> str:
    low = text.lower()
    if re.search(r"\b(prefer|like|love|hate|favou?rite|always|never|style|tone)\b", low):
        return "preference"
    if re.search(r"\b(project|channel|episode|series|brand|repo|app)\b", low):
        return "project"
    if re.search(r"\b(name is|wife|husband|friend|boss|colleague|mother|father)\b", low):
        return "person"
    return "fact"


def extract_candidates(user_message: str) -> list[dict]:
    """Cheap regex pass for explicit memory requests. Returns [{text, category}] (secrets dropped)."""
    out, seen = [], set()
    for sentence in re.split(r"(?<=[.!?।\n])\s+", user_message or ""):
        sentence = sentence.strip()
        if not sentence or _QUESTION.search(sentence):
            continue  # "what do you remember about X?" is a recall question, not a save request
        found = None
        m = _TELUGU.search(sentence)
        if m:
            body = (m.group(1) or m.group(2) or "").strip(" :,-.")
            if body:
                found = (body, _guess_category(body))
        if not found:
            for pattern, category in _EXTRACT:
                m = pattern.search(sentence)
                if m:
                    body = m.group(m.lastindex).strip(" .!?,")
                    if category == "person" and pattern.pattern.startswith(r"\bmy name"):
                        body = f"User's name is {body}"
                    elif category == "person":
                        body = f"User likes to be called {body}"
                    elif category == "preference":
                        verb = m.group(1).lower()
                        verb = {"prefer": "prefers", "like": "likes", "love": "loves", "hate": "hates",
                                "dislike": "dislikes"}.get(verb, verb.replace("i ", ""))
                        body = f"User {verb} {body}"
                    found = (body, category or _guess_category(body))
                    break
        if not found or len(found[0]) < 3 or len(found[0]) > MAX_TEXT or secret_reason(found[0]):
            continue
        key = normalize(found[0])
        if key and key not in seen:
            seen.add(key)
            out.append({"text": found[0], "category": found[1]})
    return out


# ---- default store + tools -------------------------------------------
_default: MemoryStore | None = None
_default_lock = threading.Lock()


def default_store() -> MemoryStore:
    global _default
    with _default_lock:
        if _default is None:
            _default = MemoryStore()
        return _default


def _store(ctx) -> MemoryStore:
    for getter in (lambda: ctx.get("memory_store"), lambda: getattr(ctx, "memory_store")):
        try:
            s = getter()
            if isinstance(s, MemoryStore):
                return s
        except Exception:
            pass
    return default_store()


def _handle_add(ctx, args: dict) -> dict:
    try:
        row = _store(ctx).add(args.get("text", ""), args.get("category", "fact"),
                              source_conversation=args.get("source_conversation"),
                              pinned=bool(args.get("pinned", False)))
        return {"ok": True, "memory": row}
    except MemoryError as exc:
        return {"ok": False, "reason": str(exc)}


def _handle_search(ctx, args: dict) -> dict:
    return {"results": _store(ctx).search(args.get("query", ""), int(args.get("limit", 8)))}


def _handle_list(ctx, args: dict) -> dict:
    items = _store(ctx).list(args.get("query"), args.get("category"))
    return {"count": len(items), "memories": items}


def _handle_delete(ctx, args: dict) -> dict:
    return {"ok": _store(ctx).delete(int(args.get("id", 0)))}


TOOLS = [
    {
        "name": "memory_add",
        "description": "Save a durable fact/preference about the user. Never store secrets (keys, passwords, OTPs, card numbers).",
        "parameters": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "maxLength": MAX_TEXT},
                "category": {"type": "string", "enum": list(CATEGORIES), "default": "fact"},
                "pinned": {"type": "boolean", "default": False},
                "source_conversation": {"type": "string"},
            },
            "required": ["text"],
        },
        "handler": _handle_add,
    },
    {
        "name": "memory_search",
        "description": "Search long-term memory by relevance and recency.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 8},
            },
            "required": ["query"],
        },
        "handler": _handle_search,
    },
    {
        "name": "memory_list",
        "description": "List stored memories (optionally filtered by substring or category).",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "category": {"type": "string", "enum": list(CATEGORIES)},
            },
        },
        "handler": _handle_list,
    },
    {
        "name": "memory_delete",
        "description": "Delete a memory by id.",
        "parameters": {
            "type": "object",
            "properties": {"id": {"type": "integer"}},
            "required": ["id"],
        },
        "handler": _handle_delete,
    },
]
