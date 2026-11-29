import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tmi.machines import MachineRegistry, create_router


def test_pairing_and_gated_actions():
    reg = MachineRegistry()
    code = reg.start_pairing()
    out = reg.complete_pairing(code, "Laptop", "windows")
    assert "token_hash" not in reg.public(out["machine_id"])
    with pytest.raises(PermissionError):
        reg.complete_pairing(code, "again", "x")
    card = reg.request_action(out["machine_id"], "shell", {"command": "dir"})
    assert reg.transport.sent == []
    with pytest.raises(PermissionError):
        reg.queue.approve(card["id"], approver="bot", owner=False)
    assert reg.transport.sent == []
    reg.queue.approve(card["id"], approver="owner", owner=True)
    assert reg.transport.sent[0]["payload"] == {"command": "dir"}


def test_revoked_machine_rejected():
    reg = MachineRegistry()
    mid = reg.complete_pairing(reg.start_pairing(), "Phone", "android")["machine_id"]
    reg.revoke(mid)
    with pytest.raises(KeyError):
        reg.request_action(mid, "screenshot", {})


def test_router_requires_owner_header():
    reg = MachineRegistry()
    app = FastAPI()
    app.include_router(create_router(reg, owner_check=lambda req: req.cookies.get("sess") == "good"))
    c = TestClient(app)
    code = c.post("/api/machines/pairing").json()["code"]
    mid = c.post("/api/machines/pair", json={"code": code, "name": "PC"}).json()["machine_id"]
    apr = c.post(f"/api/machines/{mid}/actions", json={"action": "shell", "payload": {"command": "ls"}}).json()
    assert apr["status"] == "approval_required"
    aid = apr["approval"]["id"]
    assert c.post(f"/api/machines/approvals/{aid}/approve").status_code == 403
    assert reg.transport.sent == []
    assert c.post(f"/api/machines/approvals/{aid}/approve", headers={"x-tmi-owner": "1"}).status_code == 403
    assert reg.transport.sent == []
    assert c.post(f"/api/machines/approvals/{aid}/approve", cookies={"sess": "good"}).status_code == 200
    assert len(reg.transport.sent) == 1
