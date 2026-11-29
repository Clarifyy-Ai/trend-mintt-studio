"""Auto-review classifier (section 11.2). Stage 1 deterministic; stage 2 optional injectable LLM."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

KINDS = ("spend", "outbound", "destructive", "credential", "machine_control", "purchase", "irreversible")
LARGE_SPEND_USD = 1.0

_BLOCKED_CMD = [r"\bformat\s+[a-z]:", r"rm\s+-rf\s+/(\s|$)", r"rm\s+-rf\s+~", r"\bmkfs\b", r"\bdd\s+if=.*of=/dev/",
                r"\bshutdown\b", r"reg\s+delete\s+hk", r"vssadmin\s+delete", r"cipher\s+/w", r":\(\)\s*\{",
                r"-enc(odedcommand)?\s+[a-z0-9+/=]{16,}", r"base64\s+(-d|--decode).*\|\s*(sh|bash)",
                r"(curl|wget|iwr|invoke-webrequest)[^|]*\|\s*(sh|bash|iex)", r"set-mppreference.*disable",
                r"netsh\s+advfirewall\s+set.*off", r"remove-item\s+.*-recurse.*[a-z]:\\\s*$"]
_DESTRUCTIVE_CMD = [r"\brm\b", r"\bdel\b", r"remove-item", r"\brmdir\b", r"git\s+(reset\s+--hard|clean|push\s+--force)",
                    r"\bdrop\s+(table|database)\b", r"\btruncate\b", r"winget\s+(install|uninstall)", r"choco\s+install",
                    r"pip\s+uninstall", r"\bkill\b", r"stop-process", r"\bmv\b", r"move-item"]
_OUTBOUND = re.compile(r"(email\.send|mail\.send|channel\.post|social\.|\.post$|comment|follow|tweet|message\.send|"
                       r"sms|whatsapp|telegram\.send|reply)", re.I)
_PURCHASE = re.compile(r"(purchase|checkout|\bbuy|order\.place|booking|book_|\.book$|pay\b|payment)", re.I)
_CREDENTIAL = re.compile(r"(vault\.|credential|login|sign_?in|oauth|api_key|token)", re.I)
_MACHINE = re.compile(r"^(desktop|machine|node|pc)\.", re.I)
_IRREVERSIBLE = re.compile(r"\b(submit|confirm|publish|delete|send|place order|pay now)\b", re.I)


@dataclass
class Review:
    verdict: str  # allow | review | block
    kind: str = ""
    level: str = "low"
    reasons: list[str] = field(default_factory=list)


def recipient(args: dict) -> str:
    for k in ("to", "recipient", "chat_id", "channel", "user"):
        v = (args or {}).get(k)
        if v:
            return str(v[0] if isinstance(v, (list, tuple)) else v)
    return ""


def stage1(tool: str, args: dict, ctx: dict) -> Review:
    args, ctx = args or {}, ctx or {}
    t = tool.lower()
    rc = ctx.get("risk_class")
    cmd = str(args.get("command") or args.get("cmd") or "").lower()
    if cmd:
        if any(re.search(p, cmd) for p in _BLOCKED_CMD):
            return Review("block", "destructive", "critical", ["blocked command pattern"])
        if any(re.search(p, cmd) for p in _DESTRUCTIVE_CMD):
            kind = "machine_control" if _MACHINE.match(t) else "destructive"
            return Review("review", kind, "high", ["destructive or system-changing command"])
    if _PURCHASE.search(t) or rc == "purchase":
        return Review("review", "purchase", "high", ["purchase needs exact-total approval"])
    if _OUTBOUND.search(t) or rc == "write_external":
        reasons = ["outbound communication"]
        rec = recipient(args)
        owner = {str(x).lower() for x in ctx.get("owner_addresses", [])}
        if rec and rec.lower() not in owner:
            reasons.append("external recipient")
        if args.get("attachments") or args.get("attachment"):
            reasons.append("attachment")
        return Review("review", "outbound", "high" if "external recipient" in reasons else "medium", reasons)
    if _CREDENTIAL.search(t) or rc == "credential":
        return Review("review", "credential", "high", ["credential use"])
    if _MACHINE.match(t) and rc != "read":
        return Review("review", "machine_control", "high", ["controlling a user device"])
    if rc == "destructive" or re.search(r"(delete|remove|share|overwrite)", t):
        return Review("review", "destructive", "high", ["deletion or share"])
    spend = float(args.get("amount_usd") or args.get("estimate_usd") or ctx.get("estimate_usd") or 0)
    if spend > 0 or rc == "spend":
        large = spend >= LARGE_SPEND_USD
        return Review("review", "spend", "high" if large else "medium", ["paid call"] + (["large spend"] if large else []))
    if _IRREVERSIBLE.search(str(args.get("click_text") or "")):
        return Review("review", "irreversible", "high", ["irreversible click"])
    return Review("allow", "", "low", [])


_ORDER = {"allow": 0, "review": 1, "block": 2}


def classify(tool: str, args: dict, ctx: dict | None = None,
             llm: Callable[[dict], dict] | None = None) -> Review:
    """Stage 1, then the optional stage 2. Stage 2 can only escalate, never relax; its errors are ignored.

    The LLM sees masked args only (caller passes them masked)."""
    ctx = ctx or {}
    r = stage1(tool, args, ctx)
    if llm is None or r.verdict == "block":
        return r
    try:
        out = llm({"tool": tool, "args": args, "risk_class": ctx.get("risk_class"),
                   "from_untrusted": bool(ctx.get("from_untrusted"))}) or {}
    except Exception:
        return r
    v = out.get("verdict")
    if v in _ORDER and _ORDER[v] > _ORDER[r.verdict]:
        r.verdict = v
        r.kind = r.kind or "irreversible"
        r.level = "critical" if v == "block" else "high"
        r.reasons.append(f"classifier: {out.get('reason', v)}")
    return r
