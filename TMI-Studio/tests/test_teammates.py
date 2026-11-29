import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tmi.teammates import Teammates, create_router


def test_bots_sharing_templates_delegation():
    t = Teammates()
    b = t.create_bot("Researcher", "alice", "dig deep", ["web"])
    with pytest.raises(PermissionError):
        t.share_bot(b["id"], "carol", by="bob")
    t.share_bot(b["id"], "bob", by="alice")
    assert t.can_use(b["id"], "bob") and not t.can_use(b["id"], "carol")
    clone = t.from_template(t.save_template(b["id"], "R")["id"], "R2", "bob")
    assert clone["tools"] == ["web"]
    d = t.delegate(b["id"], clone["id"], "summarise")
    assert t.complete_delegation(d["id"], "ok")["status"] == "done"


def test_rooms():
    t = Teammates()
    r = t.create_room("Team", ["alice", "bob"])
    assert t.post(r["id"], "alice", "hi @bob")["mentions"] == ["bob"]
    with pytest.raises(PermissionError):
        t.post(r["id"], "eve", "hi")


def test_router():
    app = FastAPI()
    # The caller comes from server-side auth (here a test cookie), never from a header.
    app.include_router(create_router(current_user=lambda req: req.cookies.get("who", "owner")))
    c = TestClient(app)
    c.post("/api/teammates/bots", json={"name": "B"}, cookies={"who": "alice"})
    assert len(c.get("/api/teammates/bots", cookies={"who": "alice"}).json()["bots"]) == 1
    assert c.get("/api/teammates/bots", cookies={"who": "bob"}).json()["bots"] == []
    rid = c.post("/api/teammates/rooms", json={"members": ["bob"]}, cookies={"who": "alice"}).json()["id"]
    r = c.post(f"/api/teammates/rooms/{rid}/messages", json={"text": "x"}, cookies={"who": "eve"})
    assert r.status_code == 403


def test_user_header_is_ignored():
    app = FastAPI()
    app.include_router(create_router())
    c = TestClient(app)
    c.post("/api/teammates/bots", json={"name": "B"}, headers={"x-tmi-user": "alice"})
    assert c.get("/api/teammates/bots").json()["bots"][0]["owner"] == "owner"
