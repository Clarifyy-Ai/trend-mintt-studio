"""Policy pipeline: hard rules -> allow rules -> auto-review -> budget/gate check. Every decision is audited."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

from tmi.safety import allow_rules, approvals, autoreview, hard_rules


@dataclass
class ToolCall:
    tool: str
    args: dict = field(default_factory=dict)


@dataclass
class Decision:
    decision: str                 # allow | ask | deny
    kind: str = ""
    risk: dict = field(default_factory=lambda: {"level": "low", "reasons": []})
    card: dict | None = None
    rule_id: str = ""
    stage: str = ""


AuditSink = Callable[[dict], None]
BudgetCheck = Callable[[str, dict, dict], None]  # raises on refusal (e.g. wraps budgets.check)


class PolicyEngine:
    def __init__(self, repo: allow_rules.RuleRepository | None = None, *, audit: AuditSink | None = None,
                 llm: Callable[[dict], dict] | None = None, budget_check: BudgetCheck | None = None,
                 inr_per_usd: float = 84.0, secrets: list[str] | None = None):
        self.repo = repo if repo is not None else allow_rules.InMemoryRuleRepo()
        self.audit = audit
        self.llm = llm
        self.budget_check = budget_check
        self.inr_per_usd = inr_per_usd
        self.secrets = secrets or []

    @classmethod
    def for_studio(cls, studio, **kw) -> "PolicyEngine":
        """Wire real budgets.check and settings without touching existing modules."""
        from tmi import budgets
        s = studio.settings

        def _budget(tool, args, ctx):
            est = float(args.get("amount_usd") or args.get("estimate_usd") or ctx.get("estimate_usd") or 0)
            if est > 0:
                budgets.check(s, studio.db, provider=ctx.get("provider", tool.split(".")[0]),
                              operation=ctx.get("operation", tool), estimate_usd=est,
                              episode_id=ctx.get("episode_id", ""), task_id=ctx.get("task_id", ""))

        data_dir = getattr(s, "data_dir", None)
        repo = kw.pop("repo", None) or (allow_rules.JsonFileRuleRepo(data_dir) if data_dir else None)
        return cls(repo, budget_check=_budget, inr_per_usd=getattr(s, "inr_per_usd", 84.0), **kw)

    def _emit(self, call: ToolCall, ctx: dict, d: Decision) -> Decision:
        if self.audit:
            try:
                self.audit({"ts": datetime.now(timezone.utc).isoformat(), "event": "safety.decision",
                            "tool": call.tool, "args": approvals.mask_args(call.args, self.secrets),
                            "decision": d.decision, "kind": d.kind, "risk": d.risk, "stage": d.stage,
                            "rule_id": d.rule_id, "card_id": (d.card or {}).get("id", ""),
                            "bot_id": ctx.get("bot_id", ""), "run_id": ctx.get("run_id", "")})
            except Exception:
                pass
        return d

    def _card(self, call, ctx, kind, level, reasons, est):
        return approvals.build_card(kind=kind, tool=call.tool, args=call.args, level=level, reasons=reasons,
                                    bot_id=ctx.get("bot_id", ""), run_id=ctx.get("run_id", ""), estimate_usd=est,
                                    inr_per_usd=self.inr_per_usd,
                                    budget_remaining_inr=ctx.get("budget_remaining_inr"), secrets=self.secrets)

    def evaluate(self, call: ToolCall | dict, ctx: dict | None = None) -> Decision:
        if isinstance(call, dict):
            call = ToolCall(call.get("tool", ""), call.get("args") or {})
        ctx = dict(ctx or {})
        args = call.args or {}
        est = float(args.get("amount_usd") or args.get("estimate_usd") or ctx.get("estimate_usd") or 0)

        # 1. hard rules: never overridable
        hr = hard_rules.check(call.tool, args, ctx)
        if hr:
            return self._emit(call, ctx, Decision("deny", "irreversible", {"level": "critical", "reasons": [hr.reason]},
                                                  rule_id=hr.id, stage="hard_rule"))

        review = autoreview.classify(call.tool, approvals.mask_args(args, self.secrets) | _unmasked_cmd(args),
                                     ctx, self.llm)
        risk = {"level": review.level, "reasons": review.reasons}

        # 2. budget/gate: a refused budget is a deny regardless of rules
        if self.budget_check and est > 0:
            try:
                self.budget_check(call.tool, args, ctx)
            except Exception as exc:  # BudgetExceeded and friends
                return self._emit(call, ctx, Decision("deny", "spend", {"level": "high", "reasons": [str(exc)]},
                                                      stage="budget"))

        if review.verdict == "block":
            return self._emit(call, ctx, Decision("deny", review.kind, risk, stage="autoreview"))

        # 3. allow rules (deny wins)
        rule = allow_rules.find(self.repo, call.tool, args, ctx, review.kind)
        if rule and rule.effect == "deny":
            return self._emit(call, ctx, Decision("deny", review.kind, risk, rule_id=rule.id, stage="allow_rule"))
        if rule:
            return self._emit(call, ctx, Decision("allow", review.kind, risk, rule_id=rule.id, stage="allow_rule"))

        # 4. auto-review result
        if review.verdict == "allow":
            return self._emit(call, ctx, Decision("allow", "", risk, stage="autoreview"))
        card = self._card(call, ctx, review.kind, review.level, review.reasons, est)
        return self._emit(call, ctx, Decision("ask", review.kind, risk, card=card, stage="autoreview"))


def _unmasked_cmd(args: dict) -> dict:
    # Commands must be classified on their real text (masking could hide a blocked pattern).
    return {k: args[k] for k in ("command", "cmd") if k in args}


_default: PolicyEngine | None = None


def evaluate(tool_call: ToolCall | dict, context: dict | None = None, engine: PolicyEngine | None = None) -> Decision:
    global _default
    if engine is None:
        if _default is None:
            _default = PolicyEngine()
        engine = _default
    return engine.evaluate(tool_call, context)
