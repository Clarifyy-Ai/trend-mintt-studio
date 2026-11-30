"""PermissionManager: per-app grants (ask / allow for this session / deny), the global screen-access
pause, and an append-only JSONL audit of everything the operator reads or does.

Grants are keyed by process name (``notepad.exe``). "session" grants live in memory only and end
when the app restarts; "deny" grants are persisted. Agents can never change grants: only the
owner-facing API does.
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

from tmi.desktop_operator.settings import GRANT_MODES

# Words that make an action external / irreversible: they always need an explicit approval card,
# even inside a "session" grant.
IRREVERSIBLE_WORDS = (
    "send", "publish", "post", "submit", "pay", "purchase", "buy", "checkout", "order", "transfer", "delete",
    "remove", "erase", "uninstall", "format", "share", "reply", "tweet", "upload", "sign out", "log out",
    "discard", "overwrite", "empty recycle", "permanently", "confirm", "accept", "agree", "install",
    "security", "firewall", "defender", "password", "account", "billing", "donate", "book now",
)
_IRREVERSIBLE_RE = re.compile(r"\b(" + "|".join(re.escape(w) for w in IRREVERSIBLE_WORDS) + r")\b", re.I)
MESSAGING_PROCESSES = ("outlook", "olk.exe", "teams", "ms-teams", "slack", "whatsapp", "telegram", "discord",
                       "signal", "skype", "zoom", "thunderbird", "mailspring")


def app_key(process: str) -> str:
    return (process or "unknown").strip().lower()


class PermissionManager:
    def __init__(self, root: Path | None, settings=None):
        self.settings = settings
        self._lock = threading.RLock()
        self._session: dict[str, str] = {}
        self._paused = False
        base = Path(root) / "desktop_operator" if root else None
        self.grants_path = base / "grants.json" if base else None
        self.audit_path = base / "audit.jsonl" if base else None
        self._persisted: dict[str, str] = {}
        if self.grants_path and self.grants_path.is_file():
            try:
                data = json.loads(self.grants_path.read_text(encoding="utf-8"))
                self._persisted = {k: v for k, v in data.items() if v == "deny"}
            except Exception:  # noqa: BLE001
                self._persisted = {}

    # ---- pause
    @property
    def paused(self) -> bool:
        return self._paused

    def set_paused(self, paused: bool, who: str = "owner") -> None:
        self._paused = bool(paused)
        self.audit("screen_access." + ("paused" if paused else "resumed"), who=who)

    # ---- grants
    def mode(self, process: str) -> str:
        key = app_key(process)
        with self._lock:
            if key in self._persisted:
                return self._persisted[key]
            if key in self._session:
                return self._session[key]
        default = (self.settings.get("default_grant") if self.settings else None) or "ask"
        return default if default in GRANT_MODES else "ask"

    def set_mode(self, process: str, mode: str) -> dict:
        if mode not in GRANT_MODES:
            raise ValueError(f"mode must be one of {GRANT_MODES}")
        key = app_key(process)
        if key == "unknown":
            raise ValueError("process is required")
        with self._lock:
            self._session.pop(key, None)
            self._persisted.pop(key, None)
            if mode == "deny":
                self._persisted[key] = "deny"
            elif mode == "session":
                self._session[key] = "session"
            self._save()
        self.audit("grant.set", app=key, mode=mode)
        return self.list()

    def revoke_all(self) -> None:
        with self._lock:
            self._session.clear()
        self.audit("grant.revoke_all")

    def list(self) -> dict:
        with self._lock:
            grants = {**{k: v for k, v in self._session.items()}, **self._persisted}
        return {"paused": self._paused, "grants": grants,
                "default": (self.settings.get("default_grant") if self.settings else "ask")}

    def _save(self) -> None:
        if not self.grants_path:
            return
        self.grants_path.parent.mkdir(parents=True, exist_ok=True)
        self.grants_path.write_text(json.dumps(self._persisted, indent=2), encoding="utf-8")

    # ---- classification
    @staticmethod
    def is_irreversible(process: str, action: dict) -> tuple[bool, str]:
        """External / irreversible actions always need an approval card with a preview."""
        kind = action.get("action")
        words = " ".join(str(action.get(k) or "") for k in ("target_name", "name", "text_match", "keys",
                                                             "description", "label")).lower()
        m = _IRREVERSIBLE_RE.search(words)
        if m:
            return True, f"'{m.group(0)}' is an external or irreversible action"
        keys = str(action.get("keys") or "").lower()
        if kind == "keys" and any(k in keys for k in ("{del", "+{del", "%{f4}", "^{enter}", "^w")):
            return True, "key combination can delete, close or send"
        proc = app_key(process)
        if any(m in proc for m in MESSAGING_PROCESSES):
            if kind in ("keys", "type") and ("{enter}" in keys or "\n" in str(action.get("text") or "")):
                return True, "pressing Enter in a messaging app sends the message"
            if kind == "click":
                return True, "clicks in messaging apps can send messages"
        if kind == "open_path" or (kind == "app_op" and str(action.get("op") or "") == "save"):
            return True, "writes or opens a file"
        return False, ""

    def decide(self, process: str, action: dict) -> tuple[str, str]:
        """-> (allow|ask|deny, reason). Read-only actions are allowed unless paused/denied."""
        if self._paused:
            return "deny", "screen access is paused by the owner"
        mode = self.mode(process)
        if mode == "deny":
            return "deny", f"the owner denied control of {app_key(process)}"
        if action.get("read_only"):
            return "allow", "read"
        irreversible, why = self.is_irreversible(process, action)
        if irreversible:
            return "ask", why
        if mode == "session":
            return "allow", "allowed for this session"
        return "ask", f"{app_key(process)} needs approval (grant 'allow for session' to skip routine steps)"

    # ---- audit
    def audit(self, event: str, **fields) -> None:
        if not self.audit_path:
            return
        from tmi.redact import redact
        row = {"ts": round(time.time(), 3), "event": event}
        for k, v in fields.items():
            if k in ("text", "value"):  # never store typed content; length only
                row[k + "_chars"] = len(str(v or ""))
                continue
            row[k] = redact(str(v))[:300] if isinstance(v, str) else v
        try:
            self.audit_path.parent.mkdir(parents=True, exist_ok=True)
            with self._lock, self.audit_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
        except OSError:
            pass

    def history(self, limit: int = 200) -> list[dict]:
        if not self.audit_path or not self.audit_path.is_file():
            return []
        lines = self.audit_path.read_text(encoding="utf-8", errors="replace").splitlines()[-max(1, min(limit, 2000)):]
        out = []
        for ln in lines:
            try:
                out.append(json.loads(ln))
            except ValueError:
                continue
        return out
