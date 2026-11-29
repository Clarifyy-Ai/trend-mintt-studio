"""Billing: plans, usage metering, quotas and a ledger, behind a provider interface.

Only a mock BillingProvider exists. No real payment is ever processed; changing to a paid plan
creates an owner approval card and the mock provider merely records an invoice.
"""

from __future__ import annotations

import time
import uuid
from typing import Protocol

from pydantic import BaseModel

from tmi.owner_gate import ApprovalQueue, approval_routes
from tmi.store.records import collection

PLANS = {
    "free": {"price_inr": 0.0, "quotas": {"llm_tokens": 200_000, "renders": 5, "storage_mb": 500}},
    "pro": {"price_inr": 999.0, "quotas": {"llm_tokens": 5_000_000, "renders": 200, "storage_mb": 20_000}},
    "team": {"price_inr": 2999.0, "quotas": {"llm_tokens": 20_000_000, "renders": 1000, "storage_mb": 100_000}},
}


class PlanIn(BaseModel):
    plan: str = ""


class QuotaExceeded(Exception):
    pass


class BillingProvider(Protocol):
    name: str

    def charge(self, account: str, amount_inr: float, description: str) -> dict: ...


class MockBillingProvider:
    name = "mock"

    def __init__(self) -> None:
        self.invoices: list[dict] = []

    def charge(self, account: str, amount_inr: float, description: str) -> dict:
        inv = {"invoice_id": "inv_" + uuid.uuid4().hex[:10], "account": account, "amount_inr": amount_inr,
               "description": description, "status": "mock_paid", "mock": True}
        self.invoices.append(inv)
        return inv


class Billing:
    def __init__(self, provider: BillingProvider | None = None, queue: ApprovalQueue | None = None, *,
                 persist: bool = False, url: str | None = None) -> None:
        self.provider = provider or MockBillingProvider()
        self.queue = queue or ApprovalQueue()
        self.accounts: dict[str, dict] = collection("billing.account", persist, url=url)
        self._ledger: dict[str, dict] = collection("billing.ledger", persist, url=url)
        self.queue.register_resumer("billing.change_plan",
                                    lambda a, c: self._apply_plan(a["account"], a["plan"]))

    @property
    def ledger(self) -> list[dict]:
        return list(self._ledger.values())

    def account(self, acct: str) -> dict:
        return self.accounts.setdefault(acct, {"plan": "free", "usage": {}})

    def _set_plan(self, acct: str, plan: str) -> None:
        self.account(acct)["plan"] = plan
        self.accounts.save(acct)

    def _apply_plan(self, acct: str, plan: str) -> dict:
        inv = self.provider.charge(acct, PLANS[plan]["price_inr"], f"TMI {plan} plan")
        self._set_plan(acct, plan)
        return inv

    def record_usage(self, acct: str, meter: str, amount: float, cost_inr: float = 0.0) -> dict:
        a = self.account(acct)
        limit = PLANS[a["plan"]]["quotas"].get(meter)
        used = a["usage"].get(meter, 0) + amount
        if limit is not None and used > limit:
            raise QuotaExceeded(f"{meter} quota {limit} exceeded on plan {a['plan']}")
        a["usage"][meter] = used
        self.accounts.save(acct)
        entry = {"id": "le_" + uuid.uuid4().hex[:8], "account": acct, "meter": meter, "amount": amount,
                 "cost_inr": round(cost_inr, 4), "at": time.time()}
        self._ledger[entry["id"]] = entry
        return entry

    def summary(self, acct: str) -> dict:
        a = self.account(acct)
        q = PLANS[a["plan"]]["quotas"]
        return {"account": acct, "plan": a["plan"], "usage": dict(a["usage"]), "quotas": q,
                "spent_inr": round(sum(e["cost_inr"] for e in self.ledger if e["account"] == acct), 4),
                "provider": self.provider.name}

    def request_plan_change(self, acct: str, plan: str) -> dict:
        if plan not in PLANS:
            raise ValueError("unknown plan")
        price = PLANS[plan]["price_inr"]
        if price == 0:
            self._set_plan(acct, plan)
            return {"status": "changed", "plan": plan}

        def _execute(args):
            return self._apply_plan(acct, plan)

        card = self.queue.request(kind="spend", tool="billing.change_plan", args={"account": acct, "plan": plan},
                                  executor=_execute, title=f"Upgrade to {plan} (INR {price:,.0f}/month)",
                                  estimate_usd=price / 84.0, level="high", reasons=["Recurring charge."])
        return {"status": "approval_required", "approval": card}


def create_router(billing: Billing, owner_check=None, prefix: str = "/api/billing"):
    from fastapi import APIRouter, HTTPException

    r = APIRouter(prefix=prefix, tags=["billing"])

    @r.get("/plans")
    def plans():
        return {"plans": PLANS}

    @r.get("/accounts")
    def accounts():
        return {"accounts": [billing.summary(a) for a in list(billing.accounts)]}

    @r.get("/accounts/{acct}")
    def summary(acct: str):
        return billing.summary(acct)

    @r.post("/accounts/{acct}/usage")
    def usage(acct: str, body: dict):
        try:
            return billing.record_usage(acct, body.get("meter", ""), float(body.get("amount", 0)),
                                        float(body.get("cost_inr", 0)))
        except QuotaExceeded as ex:
            raise HTTPException(429, str(ex))

    @r.post("/accounts/{acct}/plan")
    def plan(acct: str, body: PlanIn):
        try:
            return billing.request_plan_change(acct, body.plan)
        except ValueError as ex:
            raise HTTPException(422, str(ex))

    approval_routes(r, billing.queue, owner_check)
    return r
