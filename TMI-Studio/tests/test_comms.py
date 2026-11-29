import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tmi.comms import Comms, create_router
from tmi.vault import MemoryBackend


def test_send_requires_owner_approval():
    vault = MemoryBackend()
    vault.set("EMAIL_TOKEN", "sk-secret-value-123456")
    c = Comms(vault=vault)
    d = c.draft("email", "a@b.com", "Hi", "token is sk-secret-value-123456")
    assert "sk-secret-value-123456" not in d["body"]
    card = c.request_send(d["id"])
    assert card["kind"] == "outbound" and c.channels["email"].outbox == []
    with pytest.raises(ValueError):
        c.request_send(d["id"])
    c.queue.approve(card["id"], approver="owner", owner=True, edits={"body": "Edited"})
    sent = c.channels["email"].outbox
    assert len(sent) == 1 and sent[0]["body"] == "Edited" and c.drafts[d["id"]]["status"] == "sent"
    with pytest.raises(ValueError):
        c.queue.approve(card["id"], approver="owner", owner=True)


def test_deny_never_sends():
    c = Comms()
    card = c.request_send(c.draft("slack", "#general", "", "hello")["id"])
    c.queue.deny(card["id"])
    with pytest.raises(ValueError):
        c.queue.approve(card["id"], approver="owner", owner=True)
    assert c.channels["slack"].outbox == []


def test_router():
    comms = Comms()
    app = FastAPI()
    app.include_router(create_router(comms, owner_check=lambda req: req.cookies.get("sess") == "good"))
    cl = TestClient(app)
    did = cl.post("/api/comms/drafts", json={"channel": "telegram", "to": "@bob", "body": "yo"}).json()["id"]
    aid = cl.post(f"/api/comms/drafts/{did}/send").json()["approval"]["id"]
    assert comms.channels["telegram"].outbox == []
    assert cl.post(f"/api/comms/approvals/{aid}/approve").status_code == 403
    # A client-supplied header is never an ownership claim.
    assert cl.post(f"/api/comms/approvals/{aid}/approve", headers={"x-tmi-owner": "1"}).status_code == 403
    assert comms.channels["telegram"].outbox == []
    assert cl.post(f"/api/comms/approvals/{aid}/approve", cookies={"sess": "good"}).status_code == 200
    assert len(comms.channels["telegram"].outbox) == 1
    assert cl.post("/api/comms/drafts", json={"channel": "fax", "to": "x"}).status_code == 422
