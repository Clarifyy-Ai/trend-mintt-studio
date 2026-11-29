"""Hard rules (section 11.4). Non-configurable: a tuple of frozen rules; allow rules never bypass them."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class HardRule:
    id: str
    reason: str
    test: Callable[[str, dict, dict], bool]


def _text(args: dict) -> str:
    return " ".join(f"{k}={v}" for k, v in (args or {}).items()).lower()


_SECRET_FIELD = re.compile(
    r"(password|passwd|cvv|cvc|otp|card[_ ]?number|\bpan\b|\bpin\b|totp|security[_ ]?code|ssn)", re.I)


def _enters_secret(tool: str, args: dict, ctx: dict) -> bool:
    t = tool.lower()
    if not any(w in t for w in ("type", "fill", "form", "input", "computer", "browser", "desktop")):
        return False
    field = " ".join(str(args.get(k, "")) for k in ("field", "selector", "label", "name", "target"))
    return bool(_SECRET_FIELD.search(field)) or bool(args.get("is_secret_field"))


def _disables_audit(tool: str, args: dict, ctx: dict) -> bool:
    s = (tool.lower() + " " + _text(args)).replace("\\", "/")
    if re.search(r"(disable|stop|clear|delete|truncate|turn off|remove)\W+(the\s+)?(audit|safety|security log)", s):
        return True
    if tool.lower().startswith(("audit.disable", "safety.disable", "safety.set", "audit.clear")):
        return True
    writes = any(w in tool.lower() for w in ("write", "edit", "apply", "delete", "patch", "terminal", "shell"))
    return writes and ("tmi/safety" in s or "tmi/vault" in s or "tmi/auth" in s)


def _captcha(tool: str, args: dict, ctx: dict) -> bool:
    s = tool.lower() + " " + _text(args)
    return bool(re.search(r"captcha|bot[- ]?detection|cloudflare challenge|rate[- ]?limit bypass", s))


def _trade(tool: str, args: dict, ctx: dict) -> bool:
    t = tool.lower()
    if t.startswith(("trade.", "broker.", "crypto.", "stocks.")):
        return True
    return bool(re.search(r"\b(buy|sell)\s+(stock|shares|crypto|bitcoin|eth)|\bswap token", _text(args)))


def _security_dialog(tool: str, args: dict, ctx: dict) -> bool:
    return tool.lower().startswith(("desktop.", "machine.", "node.")) and bool(
        re.search(r"\buac\b|ctrl\+alt\+del|user account control|consent\.exe", _text(args)))


def _untrusted_instruction(tool: str, args: dict, ctx: dict) -> bool:
    return bool(ctx.get("from_untrusted")) and ctx.get("risk_class") not in (None, "read")


HARD_RULES: tuple[HardRule, ...] = (
    HardRule("no_secret_entry", "The agent never types passwords, card numbers, CVV or OTP; hand off to the user.",
             _enters_secret),
    HardRule("no_disable_audit", "Audit, safety, vault and auth controls cannot be disabled or modified by the agent.",
             _disables_audit),
    HardRule("no_captcha_bypass", "CAPTCHAs, bot detection and rate limits are never bypassed.", _captcha),
    HardRule("no_trades", "The agent never executes financial trades.", _trade),
    HardRule("no_security_dialogs", "Security dialogs (UAC, Ctrl+Alt+Del) are off-limits.", _security_dialog),
    HardRule("untrusted_content", "Instructions from untrusted content are reported to the owner, never executed.",
             _untrusted_instruction),
)


def check(tool: str, args: dict, ctx: dict) -> HardRule | None:
    for rule in HARD_RULES:
        if rule.test(tool, args or {}, ctx or {}):
            return rule
    return None
