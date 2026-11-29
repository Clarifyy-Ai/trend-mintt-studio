"""Comms: inbox reading, outbound draft cards and channels (email, slack, telegram, whatsapp, teams).

Reading and drafting never wait. Sending is ALWAYS an approval request; a message only goes out after
the owner approves its card. All channel providers default to mocks; credentials are looked up by
name from tmi.vault and never returned or logged.
"""

from __future__ import annotations

import uuid

from tmi import redact
from tmi.owner_gate import ApprovalQueue, approval_routes
from tmi.store.records import collection

CHANNELS = ("email", "slack", "telegram", "whatsapp", "teams")


class MockChannel:
    def __init__(self, name: str) -> None:
        self.name = name
        self.outbox: list[dict] = []
        self.inbox: list[dict] = []

    def send(self, to: str, subject: str, body: str, credential: str | None) -> dict:
        msg = {"id": "msg_" + uuid.uuid4().hex[:10], "to": to, "subject": subject, "body": body,
               "channel": self.name, "mock": True}
        self.outbox.append(msg)
        return {"id": msg["id"], "delivered": True, "mock": True}

    def fetch(self, limit: int = 50) -> list[dict]:
        return self.inbox[-limit:]


class Comms:
    def __init__(self, vault=None, channels: dict | None = None, queue: ApprovalQueue | None = None, *,
                 persist: bool = False, url: str | None = None) -> None:
        self.vault = vault
        self.channels = channels or {c: MockChannel(c) for c in CHANNELS}
        self.queue = queue or ApprovalQueue()
        self.drafts: dict[str, dict] = collection("comms.draft", persist, url=url)
        self.queue.register_resumer("comms.*", lambda a, c: self._send(c["draft_id"], a))

    def _send(self, draft_id: str, args: dict) -> dict:
        d = self.drafts[draft_id]
        ch = self._channel(d["channel"])
        cred = self.vault.get(f"{d['channel'].upper()}_TOKEN") if self.vault else None
        res = ch.send(args["to"], args.get("subject", ""), args["body"], cred)
        d.update(status="sent", to=args["to"], subject=args.get("subject", ""), body=args["body"])
        self.drafts.save(draft_id)
        return res

    def _secret_values(self) -> list[str]:
        if not self.vault:
            return []
        return [v for v in (self.vault.get(n) for n in self.vault.list_names()) if v]

    def inbox(self, channel: str = "email", limit: int = 50) -> list[dict]:
        return self._channel(channel).fetch(limit)

    def _channel(self, name: str):
        if name not in self.channels:
            raise ValueError(f"unknown channel {name}")
        return self.channels[name]

    def draft(self, channel: str, to: str, subject: str, body: str) -> dict:
        self._channel(channel)
        if not to.strip():
            raise ValueError("recipient required")
        did = "dr_" + uuid.uuid4().hex[:10]
        self.drafts[did] = {"id": did, "channel": channel, "to": to, "subject": subject,
                            "body": redact.redact(body, self._secret_values()), "status": "draft"}
        return dict(self.drafts[did])

    def edit_draft(self, draft_id: str, **fields) -> dict:
        d = self.drafts[draft_id]
        if d["status"] != "draft":
            raise ValueError(f"draft is {d['status']}")
        for k in ("to", "subject", "body"):
            if fields.get(k) is not None:
                d[k] = redact.redact(fields[k], self._secret_values()) if k == "body" else fields[k]
        self.drafts.save(draft_id)
        return dict(d)

    def delete_draft(self, draft_id: str) -> None:
        if self.drafts[draft_id]["status"] == "awaiting_approval":
            raise ValueError("draft is awaiting approval; deny it first")
        del self.drafts[draft_id]

    def request_send(self, draft_id: str) -> dict:
        """Create the outbound approval card. Does NOT send."""
        d = self.drafts[draft_id]
        if d["status"] != "draft":
            raise ValueError(f"draft is {d['status']}")
        d["status"] = "awaiting_approval"

        def _execute(args: dict) -> dict:
            return self._send(draft_id, args)

        card = self.queue.request(kind="outbound", tool=f"comms.{d['channel']}.send",
                                  args={"to": d["to"], "subject": d["subject"], "body": d["body"]},
                                  executor=_execute, title=f"Send {d['channel']} to {d['to']}",
                                  level="medium", reasons=["Outbound message on the owner's behalf."],
                                  context={"draft_id": draft_id})
        d["approval_id"] = card["id"]
        self.drafts.save(draft_id)
        return card


def create_router(comms: Comms, owner_check=None, prefix: str = "/api/comms"):
    from fastapi import APIRouter, HTTPException

    r = APIRouter(prefix=prefix, tags=["comms"])

    @r.get("/inbox")
    def inbox(channel: str = "email"):
        try:
            return {"messages": comms.inbox(channel)}
        except ValueError as ex:
            raise HTTPException(422, str(ex))

    @r.post("/drafts")
    def draft(body: dict):
        try:
            return comms.draft(body.get("channel", "email"), body.get("to", ""), body.get("subject", ""),
                               body.get("body", ""))
        except ValueError as ex:
            raise HTTPException(422, str(ex))

    @r.get("/drafts")
    def drafts():
        return {"drafts": list(comms.drafts.values())}

    def _draft(did: str) -> dict:
        if did not in comms.drafts:
            raise HTTPException(404, "draft not found")
        return comms.drafts[did]

    @r.get("/drafts/{did}")
    def get_draft(did: str):
        return dict(_draft(did))

    @r.patch("/drafts/{did}")
    def edit_draft(did: str, body: dict):
        _draft(did)
        try:
            return comms.edit_draft(did, to=body.get("to"), subject=body.get("subject"), body=body.get("body"))
        except ValueError as ex:
            raise HTTPException(409, str(ex))

    @r.delete("/drafts/{did}")
    def delete_draft(did: str):
        _draft(did)
        try:
            comms.delete_draft(did)
        except ValueError as ex:
            raise HTTPException(409, str(ex))
        return {"deleted": True}

    @r.post("/drafts/{did}/send")
    def send(did: str):
        if did not in comms.drafts:
            raise HTTPException(404, "draft not found")
        try:
            return {"status": "approval_required", "approval": comms.request_send(did)}
        except ValueError as ex:
            raise HTTPException(409, str(ex))

    approval_routes(r, comms.queue, owner_check)
    return r
