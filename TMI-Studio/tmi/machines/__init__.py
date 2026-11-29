"""Remote machines: pairing of node agents and gated remote shell/screen/input.

Every remote control action is an approval request (kind machine_control); nothing runs on a paired
PC or phone until the owner approves. The transport is a mock that records commands.
"""

from __future__ import annotations

import hashlib
import secrets
import time
import uuid

from pydantic import BaseModel

from tmi.owner_gate import ApprovalQueue, approval_routes
from tmi.store.records import collection

class PairIn(BaseModel):
    code: str = ""
    name: str = "device"
    platform: str = ""


ACTIONS = ("shell", "screenshot", "input", "files")


class MockNodeTransport:
    name = "mock"

    def __init__(self) -> None:
        self.sent: list[dict] = []

    def send(self, machine_id: str, action: str, payload: dict) -> dict:
        self.sent.append({"machine": machine_id, "action": action, "payload": payload})
        return {"ok": True, "mock": True, "action": action}


class MachineRegistry:
    def __init__(self, transport=None, queue: ApprovalQueue | None = None, *, persist: bool = False,
                 url: str | None = None) -> None:
        self.transport = transport or MockNodeTransport()
        self.queue = queue or ApprovalQueue()
        self.machines: dict[str, dict] = collection("machines.machine", persist, url=url)
        self._codes: dict[str, tuple[str, float]] = {}  # short-lived pairing codes stay in memory
        self.queue.register_resumer("machines.*", lambda a, c: self._dispatch(c["machine_id"], c["action"], a))

    def _dispatch(self, mid: str, action: str, args: dict) -> dict:
        m = self.machines.get(mid)
        if not m or m["revoked"]:
            raise PermissionError("machine was revoked")
        return self.transport.send(mid, action, {k: v for k, v in args.items() if k not in ("machine", "action")})

    def start_pairing(self, ttl: float = 600) -> str:
        code = f"{secrets.randbelow(10**6):06d}"
        self._codes[code] = (uuid.uuid4().hex, time.time() + ttl)
        return code

    def pairing_status(self, code: str) -> dict:
        entry = self._codes.get(code)
        if entry and entry[1] >= time.time():
            return {"code": code, "status": "pending", "expires_at": entry[1]}
        return {"code": code, "status": "unknown_or_used"}

    def complete_pairing(self, code: str, name: str, platform: str) -> dict:
        entry = self._codes.pop(code, None)
        if not entry or entry[1] < time.time():
            raise PermissionError("invalid or expired pairing code")
        token = secrets.token_urlsafe(24)
        mid = "mc_" + uuid.uuid4().hex[:10]
        self.machines[mid] = {"id": mid, "name": name, "platform": platform, "paired_at": time.time(),
                              "token_hash": hashlib.sha256(token.encode()).hexdigest(), "revoked": False}
        return {"machine_id": mid, "token": token}  # token shown once to the node agent

    def public(self, mid: str) -> dict:
        m = self.machines[mid]
        return {k: v for k, v in m.items() if k != "token_hash"}

    def revoke(self, mid: str) -> None:
        self.machines[mid]["revoked"] = True
        self.machines.save(mid)

    def request_action(self, mid: str, action: str, payload: dict) -> dict:
        if action not in ACTIONS:
            raise ValueError(f"unknown action {action}")
        m = self.machines.get(mid)
        if not m or m["revoked"]:
            raise KeyError("machine not paired")
        args = {"machine": m["name"], "action": action, **payload}
        return self.queue.request(kind="machine_control", tool=f"machines.{action}", args=args,
                                  executor=lambda a: self._dispatch(mid, action, a),
                                  title=f"{action} on {m['name']}", level="high",
                                  reasons=["Controls the owner's real device."],
                                  context={"machine_id": mid, "action": action})


def create_router(registry: MachineRegistry, owner_check=None, prefix: str = "/api/machines"):
    from fastapi import APIRouter, HTTPException

    r = APIRouter(prefix=prefix, tags=["machines"])

    @r.get("")
    def list_():
        return {"machines": [registry.public(m) for m in registry.machines]}

    @r.post("/pairing")
    def pairing():
        return {"code": registry.start_pairing()}

    @r.get("/pairing/{code}")
    def pairing_status(code: str):
        return registry.pairing_status(code)

    @r.post("/pair")
    def pair(body: PairIn):
        try:
            return registry.complete_pairing(body.code, body.name, body.platform)
        except PermissionError as ex:
            raise HTTPException(403, str(ex))

    @r.post("/{mid}/actions")
    def action(mid: str, body: dict):
        try:
            card = registry.request_action(mid, body.get("action", ""), body.get("payload", {}))
        except KeyError as ex:
            raise HTTPException(404, str(ex))
        except ValueError as ex:
            raise HTTPException(422, str(ex))
        return {"status": "approval_required", "approval": card}

    @r.post("/{mid}/revoke")
    def revoke(mid: str):
        if mid not in registry.machines:
            raise HTTPException(404, "machine not found")
        registry.revoke(mid)
        return {"revoked": True}

    approval_routes(r, registry.queue, owner_check)
    return r
