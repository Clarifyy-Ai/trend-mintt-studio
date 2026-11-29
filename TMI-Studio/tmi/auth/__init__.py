"""Auth: users, sessions, API tokens, RBAC and orgs.

Passwords are PBKDF2-hashed; session and API tokens are stored only as SHA-256 hashes. Signing in to
a REAL third-party account (OIDC/OAuth on the owner's behalf) is an approval request and the identity
provider is a mock. Third-party secrets are kept in tmi.vault by name and never returned.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
import uuid

from tmi.owner_gate import ApprovalQueue, approval_routes
from tmi.store.records import collection

ROLES = {"owner": {"*"}, "admin": {"read", "write", "manage_users"}, "member": {"read", "write"},
         "viewer": {"read"}}


def _hash_pw(password: str, salt: bytes) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 200_000).hex()


def _th(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class MockIdentityProvider:
    name = "mock-oidc"

    def login(self, account: str) -> dict:
        return {"subject": "mock|" + hashlib.sha256(account.encode()).hexdigest()[:12], "account": account,
                "mock": True}


class Auth:
    def __init__(self, vault=None, idp=None, queue: ApprovalQueue | None = None, session_ttl: float = 86400, *,
                 persist: bool = False, url: str | None = None) -> None:
        self.vault = vault
        self.idp = idp or MockIdentityProvider()
        self.queue = queue or ApprovalQueue()
        self.ttl = session_ttl
        self.users: dict[str, dict] = collection("auth.user", persist, url=url)
        self.sessions: dict[str, dict] = collection("auth.session", persist, url=url)  # keyed by token hash
        self.api_tokens: dict[str, dict] = collection("auth.api_token", persist, url=url)  # keyed by hash
        self.linked: dict[str, list] = collection("auth.linked", persist, url=url)
        self.queue.register_resumer("auth.login.*", lambda a, c: self._link(c["uid"], a["provider"], a["account"]))

    def create_user(self, email: str, password: str, role: str = "member", org: str = "default") -> dict:
        email = email.strip().lower()
        if role not in ROLES or "@" not in email or len(password) < 8:
            raise ValueError("valid email, role and 8+ char password required")
        if any(u["email"] == email for u in self.users.values()):
            raise ValueError("user exists")
        salt = os.urandom(16)
        uid = "u_" + uuid.uuid4().hex[:10]
        self.users[uid] = {"id": uid, "email": email, "role": role, "org": org, "salt": salt.hex(),
                           "pw": _hash_pw(password, salt)}
        return self.public(uid)

    def public(self, uid: str) -> dict:
        u = self.users[uid]
        return {k: u[k] for k in ("id", "email", "role", "org")}

    def login(self, email: str, password: str) -> str:
        u = next((u for u in self.users.values() if u["email"] == email.strip().lower()), None)
        if not u or not hmac.compare_digest(u["pw"], _hash_pw(password, bytes.fromhex(u["salt"]))):
            raise PermissionError("invalid credentials")
        token = secrets.token_urlsafe(32)
        self.sessions[_th(token)] = {"uid": u["id"], "exp": time.time() + self.ttl}
        return token

    def logout(self, token: str) -> None:
        self.sessions.pop(_th(token), None)

    def authenticate(self, token: str) -> dict:
        s = self.sessions.get(_th(token or ""))
        if s and s["exp"] > time.time():
            return self.public(s["uid"])
        t = self.api_tokens.get(_th(token or ""))
        if t and not t["revoked"]:
            return self.public(t["uid"])
        raise PermissionError("not authenticated")

    def create_api_token(self, uid: str, name: str) -> dict:
        token = "tmi_" + secrets.token_urlsafe(32)
        tid = "tk_" + _th(token)[:12]
        self.api_tokens[_th(token)] = {"id": tid, "uid": uid, "name": name, "revoked": False,
                                       "created_at": time.time()}
        return {"id": tid, "name": name, "token": token}  # shown once

    def list_api_tokens(self, uid: str) -> list[dict]:
        return [{k: t.get(k) for k in ("id", "name", "revoked", "created_at")}
                for t in self.api_tokens.values() if t["uid"] == uid]

    def revoke_api_token_id(self, uid: str, tid: str) -> bool:
        for h, t in self.api_tokens.items():
            if t.get("id") == tid and t["uid"] == uid:
                t["revoked"] = True
                self.api_tokens.save(h)
                return True
        return False

    def list_users(self) -> list[dict]:
        return [self.public(uid) for uid in self.users]

    def revoke_api_token(self, token: str) -> None:
        if _th(token) in self.api_tokens:
            self.api_tokens[_th(token)]["revoked"] = True
            self.api_tokens.save(_th(token))

    @staticmethod
    def allowed(user: dict, permission: str) -> bool:
        perms = ROLES.get(user.get("role", ""), set())
        return "*" in perms or permission in perms

    def request_external_login(self, uid: str, provider: str, account: str) -> dict:
        """Signing in to a real account on the owner's behalf always needs an approval."""
        return self.queue.request(kind="credential", tool=f"auth.login.{provider}",
                                  args={"provider": provider, "account": account},
                                  executor=lambda a: self._link(uid, a["provider"], a["account"]),
                                  title=f"Sign in to {provider} as {account}", level="high",
                                  reasons=["Logs in to a real external account."],
                                  context={"uid": uid})

    def _link(self, uid: str, provider: str, account: str) -> dict:
        ident = self.idp.login(account)
        self.linked.setdefault(uid, []).append({"provider": provider, **ident})
        self.linked.save(uid)
        return {"linked": True, "provider": provider, "subject": ident["subject"], "mock": ident.get("mock", False)}


def create_router(auth: Auth, owner_check=None, prefix: str = "/api/auth"):
    """``owner_check(request)`` replaces the default "bearer token of a tmi.auth owner" check."""
    from fastapi import APIRouter, Header, HTTPException

    r = APIRouter(prefix=prefix, tags=["auth"])

    def _user(authorization: str | None):
        token = (authorization or "").removeprefix("Bearer ").strip()
        try:
            return auth.authenticate(token)
        except PermissionError:
            raise HTTPException(401, "not authenticated")

    @r.post("/login")
    def login(body: dict):
        try:
            return {"token": auth.login(body.get("email", ""), body.get("password", ""))}
        except PermissionError:
            raise HTTPException(401, "invalid credentials")

    @r.post("/logout")
    def logout(authorization: str | None = Header(None)):
        _user(authorization)
        auth.logout((authorization or "").removeprefix("Bearer ").strip())
        return {"ok": True}

    @r.get("/users")
    def list_users(authorization: str | None = Header(None)):
        if not auth.allowed(_user(authorization), "manage_users"):
            raise HTTPException(403, "forbidden")
        return {"users": auth.list_users()}

    @r.get("/tokens")
    def list_tokens(authorization: str | None = Header(None)):
        return {"tokens": auth.list_api_tokens(_user(authorization)["id"])}

    @r.delete("/tokens/{tid}")
    def revoke_token(tid: str, authorization: str | None = Header(None)):
        if not auth.revoke_api_token_id(_user(authorization)["id"], tid):
            raise HTTPException(404, "token not found")
        return {"revoked": True}

    @r.get("/me")
    def me(authorization: str | None = Header(None)):
        return _user(authorization)

    @r.post("/users")
    def users(body: dict, authorization: str | None = Header(None)):
        if not auth.allowed(_user(authorization), "manage_users"):
            raise HTTPException(403, "forbidden")
        try:
            return auth.create_user(body.get("email", ""), body.get("password", ""), body.get("role", "member"))
        except ValueError as ex:
            raise HTTPException(422, str(ex))

    @r.post("/tokens")
    def tokens(body: dict, authorization: str | None = Header(None)):
        return auth.create_api_token(_user(authorization)["id"], body.get("name", "token"))

    @r.post("/external-login")
    def ext(body: dict, authorization: str | None = Header(None)):
        u = _user(authorization)
        return {"status": "approval_required",
                "approval": auth.request_external_login(u["id"], body.get("provider", ""), body.get("account", ""))}

    def _owner(request) -> bool:
        try:
            return auth.authenticate(request.headers.get("authorization", "").removeprefix("Bearer ").strip())["role"] == "owner"
        except PermissionError:
            return False

    approval_routes(r, auth.queue, owner_check=owner_check or _owner)
    return r
