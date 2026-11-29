"""/api/v1 wiring: every service router mounts behind the local session, the webhook is public but
secret-gated, the unified approvals inbox ignores header claims, and state survives a restart."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from tmi.web.server import create_app

from web_auth import authorize


@pytest.fixture()
def make_client(tmp_path):
    from tmi.studio import Studio

    clients = []

    def _make(auth: bool = True):
        studio = Studio.open(project=tmp_path, data_path=tmp_path / "studio", use_process_env=False,
                             start_workers=False)
        client = TestClient(create_app(studio))
        client.__enter__()  # run startup (queue worker + routine engine)
        clients.append(client)
        if auth:
            authorize(client)
        return client

    yield _make
    for c in clients:
        c.__exit__(None, None, None)


PROBES = {
    "pages": "/api/v1/pages",
    "machines": "/api/v1/machines",
    "comms": "/api/v1/comms/drafts",
    "voice": "/api/v1/voice/memos",
    "billing": "/api/v1/billing/plans",
    "commerce": "/api/v1/commerce/search",
    "memory": "/api/v1/memory/facts",
    "skills": "/api/v1/skills",
    "routines": "/api/v1/routines",
    "library": "/api/v1/library",
    "notifications": "/api/v1/notifications/notifications",
    "queue": "/api/v1/queue/jobs",
    "approvals": "/api/v1/approvals",
}


def test_every_router_mounts(make_client):
    c = make_client()
    mounted = set(c.app.state.v1.mounted)
    assert {"pages", "box", "machines", "comms", "voice", "teammates", "coding", "commerce", "auth", "billing",
            "memory", "skills", "routines", "library", "notifications", "queue", "approvals"} <= mounted
    paths = set(c.app.openapi()["paths"])  # FastAPI keeps included routers nested; openapi flattens
    for name in mounted:
        assert any(p.startswith(f"/api/v1/{name}") for p in paths), name
    assert "/api/v1/hooks/{rid}/{secret}" in paths  # /ws is covered by the websocket tests
    for name, url in PROBES.items():
        r = c.get(url)
        assert r.status_code != 404 and r.status_code < 500, (name, r.status_code, r.text[:200])


def test_auth_required(make_client):
    c = make_client(auth=False)
    for url in [*PROBES.values(), "/api/v1/box", "/api/v1/teammates/bots", "/api/v1/auth/me"]:
        assert c.get(url).status_code == 401, url
    assert c.post("/api/v1/pages", json={"title": "x"}).status_code == 401
    with pytest.raises(WebSocketDisconnect):
        with c.websocket_connect("/ws") as ws:
            ws.receive_json()


def test_ws_with_session(make_client):
    c = make_client()
    with c.websocket_connect("/ws", headers={"Authorization": c.headers["Authorization"]}) as ws:
        assert ws.receive_json()["type"] == "hello"
        c.app.state.v1.notifications.notify("job_finished", "Done", "body")
        ev = ws.receive_json()
        assert ev["type"] == "event" and ev["topic"] == "notification.created"


def test_webhook_public_but_secret_gated(make_client):
    c = make_client()
    r = c.post("/api/v1/routines", json={"name": "hook", "trigger": {"type": "webhook"},
                                         "action": {"kind": "prompt", "prompt": "hi"}})
    assert r.status_code < 300, r.text
    body = r.json()
    rid = body.get("id") or body.get("routine", {}).get("id")
    secret = c.app.state.v1.routines.get(rid, reveal_secret=True)["webhook_secret"] \
        if hasattr(c.app.state.v1.routines, "get") else None
    anon = TestClient(c.app)  # same app, no token
    assert anon.post(f"/api/v1/hooks/{rid}/wrong", content=b"{}").status_code == 404
    assert anon.post(f"/api/v1/hooks/{rid}/{secret}", content=b"{}").status_code < 300


def _checkout(c) -> str:
    c.post("/api/v1/commerce/carts/c1/items", json={"sku": "mic-1"})
    r = c.post("/api/v1/commerce/carts/c1/checkout")
    assert r.json()["status"] == "approval_required"
    return r.json()["approval"]["id"]


def test_header_alone_cannot_approve(make_client):
    c = make_client()
    aid = _checkout(c)
    anon = TestClient(c.app)
    for headers in ({"x-tmi-owner": "1"}, {"x-tmi-owner": "1", "x-tmi-user": "owner"},
                    {"Authorization": "Bearer not-the-token", "x-tmi-owner": "1"}):
        for url in (f"/api/v1/approvals/{aid}/approve", f"/api/v1/commerce/approvals/{aid}/approve"):
            assert anon.post(url, headers=headers).status_code == 401
    assert c.app.state.v1.commerce.merchant.orders == []
    # The package queue and the unified inbox are the same queue.
    ids = [a["id"] for a in c.get("/api/v1/approvals?status=pending").json()["approvals"]]
    assert aid in ids
    assert c.post(f"/api/v1/approvals/{aid}/approve").status_code == 200
    assert len(c.app.state.v1.commerce.merchant.orders) == 1


def test_owner_gate_default_denies_header():
    from fastapi import APIRouter, FastAPI

    from tmi.owner_gate import ApprovalQueue, approval_routes

    q = ApprovalQueue()
    ran = []
    card = q.request(kind="spend", tool="t", args={}, executor=lambda a: ran.append(1))
    app = FastAPI()
    r = APIRouter()
    approval_routes(r, q)
    app.include_router(r)
    tc = TestClient(app)
    assert tc.post(f"/approvals/{card['id']}/approve", headers={"x-tmi-owner": "1"}).status_code == 403
    assert tc.post(f"/approvals/{card['id']}/deny", headers={"x-tmi-owner": "1"}).status_code == 403
    assert ran == []
    with pytest.raises(PermissionError):
        q.approve(card["id"], approver="x", owner="1")  # truthy non-True is not ownership


def test_tmi_auth_owner_role(make_client):
    c = make_client()
    auth = c.app.state.v1.auth
    auth.create_user("boss@example.test", "pw-12345678", role="owner")
    auth.create_user("mem@example.test", "pw-12345678", role="member")
    aid = _checkout(c)
    session = c.app.state.local_session
    from tmi.web import server as srv

    member = TestClient(c.app)
    member.cookies.set(srv.SESSION_COOKIE, session)
    # Cookie holder is the local owner; a tmi.auth bearer token on top resolves the teammate user.
    tok = auth.login("mem@example.test", "pw-12345678")
    member.post("/api/v1/teammates/bots", json={"name": "B"}, headers={"Authorization": f"Bearer {tok}"})
    bots = member.get("/api/v1/teammates/bots", headers={"Authorization": f"Bearer {tok}"}).json()["bots"]
    assert bots and bots[0]["owner"] == "mem@example.test"
    assert member.post(f"/api/v1/approvals/{aid}/approve").status_code == 200


def test_persistence_survives_restart(make_client):
    from tmi import store

    c = make_client()
    pid = c.post("/api/v1/pages", json={"title": "Keep me", "blocks": [{"type": "text", "text": "hi"}]}).json()["id"]
    c.patch(f"/api/v1/pages/{pid}", json={"title": "Kept"})
    bid = c.post("/api/v1/teammates/bots", json={"name": "Bot"}).json()["id"]
    c.post("/api/v1/billing/accounts/a1/usage", json={"meter": "renders", "amount": 2})
    did = c.post("/api/v1/comms/drafts", json={"channel": "email", "to": "x@example.test", "body": "b"}).json()["id"]
    send_aid = c.post(f"/api/v1/comms/drafts/{did}/send").json()["approval"]["id"]
    aid = _checkout(c)
    c.__exit__(None, None, None)  # shutdown -> dispose_all
    store.dispose_all()

    c2 = make_client()
    assert c2.get(f"/api/v1/pages/{pid}").json()["title"] == "Kept"
    assert any(b["id"] == bid for b in c2.get("/api/v1/teammates/bots").json()["bots"])
    assert c2.get("/api/v1/billing/accounts/a1").json()["usage"]["renders"] == 2
    pending = {a["id"] for a in c2.get("/api/v1/approvals?status=pending").json()["approvals"]}
    assert {aid, send_aid} <= pending
    # The executor closure is gone; the registered resumer rebuilds the action.
    assert c2.post(f"/api/v1/approvals/{send_aid}/approve").status_code == 200
    assert c2.get("/api/v1/comms/drafts").json()["drafts"][0]["status"] == "sent"
    assert c2.post(f"/api/v1/approvals/{aid}/approve").status_code == 200
    assert len(c2.app.state.v1.commerce.merchant.orders) == 1


def test_frontend_contract_routes(make_client):
    c = make_client()
    pid = c.post("/api/v1/pages", json={"title": "A"}).json()["id"]
    c.patch(f"/api/v1/pages/{pid}", json={"title": "B"})
    assert c.post(f"/api/v1/pages/{pid}/revert").json()["title"] == "A"
    assert c.delete(f"/api/v1/pages/{pid}").status_code == 200
    bid = c.post("/api/v1/box").json()["id"]
    assert c.get(f"/api/v1/box/{bid}").json()["id"] == bid
    assert any(b["id"] == bid for b in c.get("/api/v1/box").json()["boxes"])
    sid = c.post(f"/api/v1/box/{bid}/sessions").json()["session_id"]
    assert c.post(f"/api/v1/box/{bid}/sessions/{sid}/run", json={"command": "echo hi"}).json()["stdout"] == "hi\n"
    assert c.put(f"/api/v1/box/{bid}/files", json={"path": "a.txt", "text": "x"}).status_code == 200
    mid = c.post("/api/v1/voice/memos", json={"audio_b64": "aGk=", "title": "m"}).json()["id"]
    assert c.delete(f"/api/v1/voice/memos/{mid}").status_code == 200
    jid = c.post("/api/v1/coding/agents", json={"repo": "r", "task": "t"}).json()["id"]
    assert c.get(f"/api/v1/coding/agents/{jid}").status_code == 200
    assert c.get("/api/v1/coding/agents").json()["jobs"] and c.get("/api/v1/coding/workspaces").status_code == 200
    c.post("/api/v1/commerce/carts/k/items", json={"sku": "mic-1", "quantity": 2})
    assert c.get("/api/v1/commerce/carts/k").json()["total_inr"] == 8998.0
    c.post("/api/v1/teammates/rooms", json={"title": "R"})
    assert c.get("/api/v1/teammates/rooms").json()["rooms"]
    did = c.post("/api/v1/comms/drafts", json={"channel": "email", "to": "a@example.test", "body": "b"}).json()["id"]
    assert c.patch(f"/api/v1/comms/drafts/{did}", json={"subject": "S"}).json()["subject"] == "S"
    assert c.get(f"/api/v1/comms/drafts/{did}").json()["subject"] == "S"
    assert c.delete(f"/api/v1/comms/drafts/{did}").status_code == 200
    c.post("/api/v1/billing/accounts/z/plan", json={"plan": "free"})
    assert any(a["account"] == "z" for a in c.get("/api/v1/billing/accounts").json()["accounts"])
    code = c.post("/api/v1/machines/pairing").json()["code"]
    assert c.get(f"/api/v1/machines/pairing/{code}").json()["status"] == "pending"
    assert c.post("/api/v1/machines/pair", json={"code": code, "name": "PC", "platform": "win"}).status_code == 200
    assert c.get(f"/api/v1/machines/pairing/{code}").json()["status"] == "unknown_or_used"


def test_auth_routes_and_routine_deny_alias(make_client):
    from tmi.web import server as srv

    c = make_client()
    auth = c.app.state.v1.auth
    auth.create_user("boss@example.test", "pw-12345678", role="owner")
    u = TestClient(c.app)
    u.cookies.set(srv.SESSION_COOKIE, c.app.state.local_session)
    tok = u.post("/api/v1/auth/login", json={"email": "boss@example.test", "password": "pw-12345678"}).json()["token"]
    h = {"Authorization": f"Bearer {tok}"}
    assert u.get("/api/v1/auth/users", headers=h).json()["users"][0]["email"] == "boss@example.test"
    tid = u.post("/api/v1/auth/tokens", json={"name": "ci"}, headers=h).json()["id"]
    assert u.get("/api/v1/auth/tokens", headers=h).json()["tokens"][0]["id"] == tid
    assert u.delete(f"/api/v1/auth/tokens/{tid}", headers=h).json()["revoked"] is True
    assert u.post("/api/v1/auth/logout", headers=h).status_code == 200
    assert u.get("/api/v1/auth/me", headers=h).status_code == 401
    assert "/api/v1/routines/approvals/{aid}/deny" in c.app.openapi()["paths"]
    r = c.post("/api/v1/routines/approvals/nope/deny")
    assert r.status_code == c.post("/api/v1/routines/approvals/nope/reject").status_code != 405
