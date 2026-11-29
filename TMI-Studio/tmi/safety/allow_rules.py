"""Scoped allow/deny rules (section 11.3) behind a small repository interface.

Phase 1 replaces JsonFileRuleRepo with a SQLAlchemy implementation of the same protocol."""

from __future__ import annotations

import json
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Protocol

from tmi.safety import autoreview

REMEMBER_ONCE = "once"
REMEMBER_RECIPIENT = "always for this recipient"
REMEMBER_BOT_TOOL = "always for this bot+tool"
REMEMBER_OPTIONS = [REMEMBER_ONCE, REMEMBER_RECIPIENT, REMEMBER_BOT_TOOL]


def _now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class AllowRule:
    tool: str
    scope: str = "bot"            # user | bot | routine
    scope_id: str = ""            # bot_id / routine_id / user_id; "" = any
    match: dict = field(default_factory=dict)  # recipient, domain, command_prefix, machine_id, max_usd
    effect: str = "allow"         # allow | deny
    once: bool = False
    expires_at: str = ""
    id: str = field(default_factory=lambda: "rule_" + uuid.uuid4().hex[:12])
    created_at: str = field(default_factory=lambda: _now().isoformat())

    def expired(self, now: datetime | None = None) -> bool:
        if not self.expires_at:
            return False
        return datetime.fromisoformat(self.expires_at) <= (now or _now())

    def matches(self, tool: str, args: dict, ctx: dict, kind: str = "") -> bool:
        if self.tool not in ("*", tool) or self.expired():
            return False
        sid = ctx.get(f"{self.scope}_id", "") if self.scope in ("bot", "routine", "user") else ""
        if self.scope_id and self.scope_id != sid:
            return False
        m = self.match or {}
        if "recipient" in m and m["recipient"].lower() != autoreview.recipient(args).lower():
            return False
        if "domain" in m and m["domain"].lower() not in str(args.get("url") or args.get("domain") or "").lower():
            return False
        if "command_prefix" in m and not str(args.get("command") or "").startswith(m["command_prefix"]):
            return False
        if "machine_id" in m and m["machine_id"] != (args.get("machine_id") or ctx.get("machine_id")):
            return False
        if "max_usd" in m:
            spend = float(args.get("amount_usd") or args.get("estimate_usd") or ctx.get("estimate_usd") or 0)
            if spend > float(m["max_usd"]):
                return False
        elif kind in ("spend", "purchase") and self.effect == "allow":
            return False  # a spend approval never becomes an unlimited allow
        return True


class RuleRepository(Protocol):
    def add(self, rule: AllowRule) -> AllowRule: ...
    def list(self) -> list[AllowRule]: ...
    def remove(self, rule_id: str) -> bool: ...


class InMemoryRuleRepo:
    def __init__(self):
        self._rules: dict[str, AllowRule] = {}
        self._lock = threading.Lock()

    def add(self, rule: AllowRule) -> AllowRule:
        with self._lock:
            self._rules[rule.id] = rule
        return rule

    def list(self) -> list[AllowRule]:
        with self._lock:
            return list(self._rules.values())

    def remove(self, rule_id: str) -> bool:
        with self._lock:
            return self._rules.pop(rule_id, None) is not None


class JsonFileRuleRepo(InMemoryRuleRepo):
    """Stores rules at <data_dir>/safety/allow_rules.json."""

    def __init__(self, data_dir: Path | str):
        super().__init__()
        self.path = Path(data_dir) / "safety" / "allow_rules.json"
        if self.path.exists():
            try:
                for row in json.loads(self.path.read_text(encoding="utf-8")):
                    r = AllowRule(**row)
                    self._rules[r.id] = r
            except (ValueError, TypeError):
                pass

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps([asdict(r) for r in self._rules.values()], indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def add(self, rule: AllowRule) -> AllowRule:
        with self._lock:
            self._rules[rule.id] = rule
            self._save()
        return rule

    def remove(self, rule_id: str) -> bool:
        with self._lock:
            ok = self._rules.pop(rule_id, None) is not None
            if ok:
                self._save()
        return ok


def find(repo: RuleRepository, tool: str, args: dict, ctx: dict, kind: str = "") -> AllowRule | None:
    """Deny wins over allow. A matched once-rule is consumed."""
    hits = [r for r in repo.list() if r.matches(tool, args, ctx, kind)]
    deny = next((r for r in hits if r.effect == "deny"), None)
    if deny:
        return deny
    allow = next((r for r in hits if r.effect == "allow"), None)
    if allow and allow.once:
        repo.remove(allow.id)
    return allow


def from_card(repo: RuleRepository, card: dict, option: str, ctx: dict, *, max_usd: float | None = None,
              ttl: timedelta | None = timedelta(days=30)) -> AllowRule:
    """Create a rule from an approved card's remember option."""
    if option not in REMEMBER_OPTIONS:
        raise ValueError(f"unknown remember option: {option}")
    tool = card["action"]["tool"]
    match: dict = {}
    if card["kind"] in ("spend", "purchase"):
        cap = max_usd if max_usd is not None else card.get("cost", {}).get("estimate_usd")
        if not cap:
            raise ValueError("a spend allow rule needs max_usd")
        match["max_usd"] = float(cap)
    once = option == REMEMBER_ONCE
    if option == REMEMBER_RECIPIENT:
        rec = autoreview.recipient(ctx.get("raw_args") or card["action"].get("args_preview") or {})
        if not rec:
            raise ValueError("card has no recipient")
        match["recipient"] = rec
    expires = (_now() + ttl).isoformat() if (ttl and not once) else ((_now() + timedelta(hours=1)).isoformat() if once else "")
    rule = AllowRule(tool=tool, scope="bot", scope_id=card.get("bot_id", ""), match=match, once=once,
                     expires_at=expires)
    return repo.add(rule)
