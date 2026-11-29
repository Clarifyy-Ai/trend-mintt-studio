import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tmi.billing import Billing, QuotaExceeded, create_router


def test_usage_quota_ledger():
    b = Billing()
    b.record_usage("acct", "renders", 5, cost_inr=10)
    with pytest.raises(QuotaExceeded):
        b.record_usage("acct", "renders", 1)
    s = b.summary("acct")
    assert s["usage"]["renders"] == 5 and s["spent_inr"] == 10 and s["provider"] == "mock"


def test_paid_plan_needs_approval_and_is_mock():
    b = Billing()
    out = b.request_plan_change("acct", "pro")
    assert out["status"] == "approval_required" and b.account("acct")["plan"] == "free"
    assert b.provider.invoices == []
    inv = b.queue.approve(out["approval"]["id"], approver="owner", owner=True)
    assert inv["status"] == "mock_paid" and b.account("acct")["plan"] == "pro"
    assert b.request_plan_change("acct", "free")["status"] == "changed"


def test_router():
    b = Billing()
    app = FastAPI()
    app.include_router(create_router(b))
    c = TestClient(app)
    assert "pro" in c.get("/api/billing/plans").json()["plans"]
    for _ in range(5):
        c.post("/api/billing/accounts/a/usage", json={"meter": "renders", "amount": 1})
    assert c.post("/api/billing/accounts/a/usage", json={"meter": "renders", "amount": 1}).status_code == 429
    aid = c.post("/api/billing/accounts/a/plan", json={"plan": "team"}).json()["approval"]["id"]
    assert c.post(f"/api/billing/approvals/{aid}/approve").status_code == 403
    assert b.provider.invoices == []
