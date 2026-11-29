"""Teammates: bots, group rooms, messaging, delegation, sharing and templates (in-process, no network)."""

from __future__ import annotations

from fastapi import Request  # noqa: F401 - resolves route annotations

import copy
import time
import uuid

from pydantic import BaseModel

from tmi.store.records import collection


class ShareIn(BaseModel):
    user: str = ""


class Teammates:
    def __init__(self, *, persist: bool = False, url: str | None = None) -> None:
        self.bots: dict[str, dict] = collection("teammates.bot", persist, url=url)
        self.rooms: dict[str, dict] = collection("teammates.room", persist, url=url)
        self.templates: dict[str, dict] = collection("teammates.template", persist, url=url)
        self.delegations: dict[str, dict] = collection("teammates.delegation", persist, url=url)

    def create_bot(self, name: str, owner: str, instructions: str = "", tools: list | None = None) -> dict:
        if not name.strip():
            raise ValueError("bot name required")
        bid = "bot_" + uuid.uuid4().hex[:10]
        self.bots[bid] = {"id": bid, "name": name, "owner": owner, "instructions": instructions,
                          "tools": list(tools or []), "shared_with": []}
        return self.bots[bid]

    def share_bot(self, bid: str, user: str, *, by: str) -> dict:
        bot = self.bots[bid]
        if bot["owner"] != by:
            raise PermissionError("only the bot owner can share it")
        if user not in bot["shared_with"]:
            bot["shared_with"].append(user)
            self.bots.save(bid)
        return bot

    def can_use(self, bid: str, user: str) -> bool:
        b = self.bots.get(bid)
        return bool(b) and (b["owner"] == user or user in b["shared_with"])

    def save_template(self, bid: str, title: str) -> dict:
        b = self.bots[bid]
        tid = "tpl_" + uuid.uuid4().hex[:10]
        self.templates[tid] = {"id": tid, "title": title, "instructions": b["instructions"], "tools": list(b["tools"])}
        return self.templates[tid]

    def from_template(self, tid: str, name: str, owner: str) -> dict:
        t = copy.deepcopy(self.templates[tid])
        return self.create_bot(name, owner, t["instructions"], t["tools"])

    def create_room(self, title: str, members: list[str]) -> dict:
        rid = "room_" + uuid.uuid4().hex[:10]
        self.rooms[rid] = {"id": rid, "title": title, "members": list(dict.fromkeys(members)), "messages": []}
        return self.rooms[rid]

    def post(self, rid: str, sender: str, text: str) -> dict:
        room = self.rooms[rid]
        if sender not in room["members"]:
            raise PermissionError("sender is not a room member")
        msg = {"id": "m_" + uuid.uuid4().hex[:8], "from": sender, "text": text, "at": time.time(),
               "mentions": [m for m in room["members"] if f"@{m}" in text]}
        room["messages"].append(msg)
        self.rooms.save(rid)
        return msg

    def delegate(self, from_bot: str, to_bot: str, task: str) -> dict:
        if from_bot not in self.bots or to_bot not in self.bots:
            raise KeyError("unknown bot")
        did = "dl_" + uuid.uuid4().hex[:10]
        self.delegations[did] = {"id": did, "from": from_bot, "to": to_bot, "task": task,
                                 "status": "queued", "result": None}
        return self.delegations[did]

    def complete_delegation(self, did: str, result: str) -> dict:
        d = self.delegations[did]
        d.update(status="done", result=result)
        self.delegations.save(did)
        return d


def _local_owner(_request) -> str:
    return "owner"


def create_router(team: Teammates | None = None, current_user=_local_owner, prefix: str = "/api/teammates"):
    """``current_user(request)`` names the caller. It must come from server-side auth (the web
    server maps the local session to "owner" and a tmi.auth bearer token to that user's email);
    it is never read from a client-supplied header."""
    from fastapi import APIRouter, HTTPException, Request

    team = team or Teammates()
    r = APIRouter(prefix=prefix, tags=["teammates"])

    @r.post("/bots")
    def bot(body: dict, request: Request):
        try:
            return team.create_bot(body.get("name", ""), current_user(request), body.get("instructions", ""),
                                   body.get("tools"))
        except ValueError as ex:
            raise HTTPException(422, str(ex))

    @r.get("/bots")
    def bots(request: Request):
        u = current_user(request)
        return {"bots": [b for b in team.bots.values() if team.can_use(b["id"], u)]}

    @r.post("/bots/{bid}/share")
    def share(bid: str, body: ShareIn, request: Request):
        if bid not in team.bots:
            raise HTTPException(404, "bot not found")
        try:
            return team.share_bot(bid, body.user, by=current_user(request))
        except PermissionError as ex:
            raise HTTPException(403, str(ex))

    @r.get("/rooms")
    def rooms(request: Request):
        u = current_user(request)
        return {"rooms": [rm for rm in team.rooms.values() if u in rm["members"]]}

    @r.post("/rooms")
    def room(body: dict, request: Request):
        return team.create_room(body.get("title", "Room"), [current_user(request), *body.get("members", [])])

    @r.post("/rooms/{rid}/messages")
    def post(rid: str, body: dict, request: Request):
        if rid not in team.rooms:
            raise HTTPException(404, "room not found")
        try:
            return team.post(rid, current_user(request), body.get("text", ""))
        except PermissionError as ex:
            raise HTTPException(403, str(ex))

    @r.get("/rooms/{rid}")
    def get_room(rid: str):
        if rid not in team.rooms:
            raise HTTPException(404, "room not found")
        return team.rooms[rid]

    return r
