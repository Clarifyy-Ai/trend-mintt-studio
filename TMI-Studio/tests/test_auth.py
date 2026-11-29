import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tmi.auth import Auth, create_router


def test_users_sessions_tokens_rbac():
    a = Auth()
    u = a.create_user("Owner@x.com", "correct-horse", role="owner")
    assert "pw" not in u
    with pytest.raises(PermissionError):
        a.login("owner@x.com", "wrong-pass")
    tok = a.login("owner@x.com", "correct-horse")
    assert tok not in str(a.sessions)
    assert a.authenticate(tok)["email"] == "owner@x.com"
    a.logout(tok)
    with pytest.raises(PermissionError):
        a.authenticate(tok)
    api = a.create_api_token(u["id"], "ci")["token"]
    assert a.authenticate(api)["id"] == u["id"]
    a.revoke_api_token(api)
    with pytest.raises(PermissionError):
        a.authenticate(api)
    assert Auth.allowed({"role": "viewer"}, "read") and not Auth.allowed({"role": "viewer"}, "write")


def test_external_login_gated():
    a = Auth()
    u = a.create_user("o@x.com", "password1", role="owner")
    card = a.request_external_login(u["id"], "google", "o@gmail.com")
    assert a.linked == {}
    assert a.queue.approve(card["id"], approver="owner", owner=True)["mock"] is True
    assert a.linked[u["id"]][0]["provider"] == "google"


def test_router():
    a = Auth()
    a.create_user("o@x.com", "password1", role="owner")
    a.create_user("m@x.com", "password2", role="member")
    app = FastAPI()
    app.include_router(create_router(a))
    c = TestClient(app)
    ot = c.post("/api/auth/login", json={"email": "o@x.com", "password": "password1"}).json()["token"]
    mt = c.post("/api/auth/login", json={"email": "m@x.com", "password": "password2"}).json()["token"]
    assert c.get("/api/auth/me").status_code == 401
    assert c.post("/api/auth/users", json={"email": "n@x.com", "password": "password3"},
                  headers={"authorization": f"Bearer {mt}"}).status_code == 403
    aid = c.post("/api/auth/external-login", json={"provider": "gh", "account": "me"},
                 headers={"authorization": f"Bearer {mt}"}).json()["approval"]["id"]
    assert c.post(f"/api/auth/approvals/{aid}/approve", headers={"authorization": f"Bearer {mt}"}).status_code == 403
    assert c.post(f"/api/auth/approvals/{aid}/approve", headers={"authorization": f"Bearer {ot}"}).status_code == 200
