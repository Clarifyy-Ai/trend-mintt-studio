"""Approval cards matching the section 9.4 JSON schema exactly."""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta, timezone

from tmi import redact
from tmi.safety.allow_rules import REMEMBER_BOT_TOOL, REMEMBER_ONCE, REMEMBER_RECIPIENT
from tmi.safety import autoreview

CARD_KEYS = ("id", "kind", "title", "summary", "bot_id", "run_id", "action", "cost", "risk",
             "editable_fields", "expires_at", "remember_options")
KINDS = ("spend", "outbound", "destructive", "credential", "machine_control", "purchase", "irreversible")
LEVELS = ("low", "medium", "high", "critical")

_SECRET_KEY = re.compile(r"(pass(word)?|secret|token|api[_-]?key|cvv|cvc|otp|pin|card|auth|cookie|totp)", re.I)
_EDITABLE = {"outbound": ["to", "subject", "body"], "purchase": ["quantity"], "spend": [], "destructive": [],
             "credential": [], "machine_control": ["command"], "irreversible": []}


def mask_args(args: dict, secrets: list[str] | None = None) -> dict:
    out = {}
    for k, v in (args or {}).items():
        if _SECRET_KEY.search(str(k)):
            out[k] = redact.mask(str(v))
        elif isinstance(v, dict):
            out[k] = mask_args(v, secrets)
        elif isinstance(v, (list, tuple)):
            out[k] = [redact.redact(str(x), secrets) if isinstance(x, str) else x for x in v]
        elif isinstance(v, str):
            out[k] = redact.redact(v, secrets)[:500]
        else:
            out[k] = v
    return out


def build_card(*, kind: str, tool: str, args: dict, level: str, reasons: list[str], bot_id: str = "",
               run_id: str = "", estimate_usd: float = 0.0, inr_per_usd: float = 84.0,
               budget_remaining_inr: float | None = None, secrets: list[str] | None = None,
               title: str = "", summary: str = "", ttl: timedelta = timedelta(hours=24)) -> dict:
    kind = kind if kind in KINDS else "irreversible"
    preview = mask_args(args, secrets)
    rec = autoreview.recipient(args)
    remember = [REMEMBER_ONCE] + ([REMEMBER_RECIPIENT] if rec else []) + [REMEMBER_BOT_TOOL]
    card = {
        "id": "apr_" + uuid.uuid4().hex[:16],
        "kind": kind,
        "title": redact.redact(title or f"{tool}" + (f" to {rec}" if rec else ""), secrets),
        "summary": redact.redact(summary or "; ".join(reasons) or "Needs owner approval.", secrets),
        "bot_id": bot_id,
        "run_id": run_id,
        "action": {"tool": tool, "args_preview": preview},
        "cost": {"estimate_usd": round(float(estimate_usd), 4),
                 "estimate_inr": round(float(estimate_usd) * inr_per_usd, 2),
                 "budget_remaining_inr": None if budget_remaining_inr is None else round(budget_remaining_inr, 2)},
        "risk": {"level": level if level in LEVELS else "high", "reasons": list(reasons)},
        "editable_fields": [f for f in _EDITABLE.get(kind, []) if f in (args or {})],
        "expires_at": (datetime.now(timezone.utc) + ttl).isoformat(),
        "remember_options": remember,
    }
    validate_card(card)
    return card


def validate_card(card: dict) -> None:
    """Raise ValueError unless the card matches the 9.4 schema exactly."""
    if tuple(card.keys()) != CARD_KEYS and set(card.keys()) != set(CARD_KEYS):
        raise ValueError(f"card keys mismatch: {sorted(set(card) ^ set(CARD_KEYS))}")
    if not str(card["id"]).startswith("apr_"):
        raise ValueError("id must start with apr_")
    if card["kind"] not in KINDS:
        raise ValueError("bad kind")
    for k in ("title", "summary", "bot_id", "run_id", "expires_at"):
        if not isinstance(card[k], str):
            raise ValueError(f"{k} must be a string")
    if set(card["action"]) != {"tool", "args_preview"} or not isinstance(card["action"]["args_preview"], dict):
        raise ValueError("bad action")
    if set(card["cost"]) != {"estimate_usd", "estimate_inr", "budget_remaining_inr"}:
        raise ValueError("bad cost")
    if set(card["risk"]) != {"level", "reasons"} or card["risk"]["level"] not in LEVELS:
        raise ValueError("bad risk")
    if not isinstance(card["editable_fields"], list) or not isinstance(card["remember_options"], list):
        raise ValueError("bad lists")
    datetime.fromisoformat(card["expires_at"])
