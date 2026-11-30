"""Owner approval gate shared by the later-phase packages (comms, commerce, machines, auth, billing,
coding).

Risky actions (outbound messages, purchases, payments, real-account logins, remote control) are
never executed directly. They are parked as an approval card (tmi.safety.approvals schema) together
with an executor callable, and only run when the owner explicitly approves that card.

Ownership is never taken from a request header. Routes decide it with an injected ``owner_check``
(the web server passes "holds the valid local session/launch token, or is a tmi.auth owner");
without one, every approval attempt is refused.

With ``persist=True`` cards live in the tmi.store ``approvals`` table and survive a restart. The
executor closure cannot be stored, so services register a *resumer* per tool
(``register_resumer(tool, fn(args, context))``) that rebuilds the action from the stored context.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from fastapi import Request  # module level: route annotations resolve against these globals

from tmi.safety.approvals import build_card


class ApprovalRequired(Exception):
    """Raised by helpers that refuse to act without an approved card."""


@dataclass
class Pending:
    card: dict
    executor: Callable[[dict], Any] | None
    args: dict
    status: str = "pending"  # pending | approved | denied | failed
    result: Any = None
    error: str = ""
    approver: str = ""
    tool: str = ""
    context: dict = field(default_factory=dict)
    events: list = field(default_factory=list)


def _jsonable(value: Any) -> Any:
    try:
        json.dumps(value)
        return value
    except (TypeError, ValueError):
        return repr(value)[:1000]


class ApprovalQueue:
    def __init__(self, secrets: list[str] | None = None, *, persist: bool = False, url: str | None = None,
                 on_change: Callable[[str, dict], None] | None = None) -> None:
        self._items: dict[str, Pending] = {}
        self._lock = threading.RLock()
        self._secrets = secrets or []
        self._resumers: dict[str, Callable[[dict, dict], Any]] = {}
        self.persist, self.url = persist, url
        self.on_change = on_change  # e.g. publish "approval.<status>" on the event bus
        self._listeners: list[Callable[[str, dict], None]] = []  # e.g. the one inbox (tmi.approval_inbox)
        if persist:
            self._load()

    # -- persistence ---------------------------------------------------------------
    def _load(self) -> None:
        from tmi.store import session_scope
        from tmi.store.models import Approval

        with session_scope(self.url) as s:
            for row in s.query(Approval).order_by(Approval.created_at):
                self._items[row.id] = Pending(card=row.card, executor=None, args=dict(row.args or {}),
                                              status=row.status, result=row.result, error=row.error or "",
                                              approver=row.approver or "", tool=row.tool, context=dict(row.context or {}))

    def _save(self, approval_id: str) -> None:
        p = self._items[approval_id]
        if self.persist:
            from tmi.store import session_scope
            from tmi.store.models import Approval

            now = time.time()
            with session_scope(self.url) as s:
                row = s.get(Approval, approval_id)
                if row is None:
                    row = Approval(id=approval_id, tool=p.tool, created_at=now)
                    s.add(row)
                row.card, row.args, row.context = p.card, _jsonable(p.args), _jsonable(p.context)
                row.status, row.result, row.error = p.status, _jsonable(p.result), p.error
                row.approver, row.updated_at = p.approver, now
        for fn in ([self.on_change] if self.on_change else []) + list(self._listeners):
            try:
                fn(p.status, self.status(approval_id))
            except Exception:  # noqa: BLE001 - observers never break the gate
                pass

    def add_listener(self, fn: Callable[[str, dict], None]) -> None:
        """``fn(status, item)`` on every card change (creation, approval, denial, failure)."""
        self._listeners.append(fn)

    def register_resumer(self, tool: str, fn: Callable[[dict, dict], Any]) -> None:
        """``fn(args, context)`` executes ``tool`` for a card whose closure was lost in a restart.
        A tool ending in ``*`` matches by prefix."""
        self._resumers[tool] = fn

    def _resumer(self, tool: str):
        if tool in self._resumers:
            return self._resumers[tool]
        for key, fn in self._resumers.items():
            if key.endswith("*") and tool.startswith(key[:-1]):
                return fn
        return None

    # -- api -------------------------------------------------------------------------
    def request(self, *, kind: str, tool: str, args: dict, executor: Callable[[dict], Any],
                title: str = "", summary: str = "", level: str = "high", estimate_usd: float = 0.0,
                reasons: list[str] | None = None, context: dict | None = None) -> dict:
        card = build_card(kind=kind, tool=tool, args=args, level=level,
                          reasons=reasons or ["Needs explicit owner approval."], title=title,
                          summary=summary, estimate_usd=estimate_usd, secrets=self._secrets)
        with self._lock:
            self._items[card["id"]] = Pending(card=card, executor=executor, args=dict(args), tool=tool,
                                              context=dict(context or {}))
            self._save(card["id"])
        return card

    def get(self, approval_id: str) -> Pending:
        try:
            return self._items[approval_id]
        except KeyError:
            raise KeyError(f"unknown approval {approval_id}") from None

    def status(self, approval_id: str) -> dict:
        p = self.get(approval_id)
        return {"id": approval_id, "status": p.status, "error": p.error, "card": p.card}

    def list(self, status: str | None = None) -> list[dict]:
        with self._lock:
            ids = [i for i, p in self._items.items() if status is None or p.status == status]
        return [self.status(i) for i in ids]

    def approve(self, approval_id: str, *, approver: str, owner: bool, edits: dict | None = None) -> Any:
        """Run the parked action. Only an explicit owner approval executes anything."""
        if owner is not True:
            raise PermissionError("only the owner can approve this action")
        with self._lock:
            p = self.get(approval_id)
            if p.status != "pending":
                raise ValueError(f"approval {approval_id} is {p.status}")
            executor = p.executor
            if executor is None:
                resumer = self._resumer(p.tool)
                if resumer is None:
                    p.status, p.error = "failed", "action expired after restart; request it again"
                    self._save(approval_id)
                    raise ValueError(p.error)
                ctx = dict(p.context)
                executor = lambda a, _r=resumer, _c=ctx: _r(a, _c)  # noqa: E731
            p.status = "approved"
            p.approver = approver
            self._save(approval_id)
        args = dict(p.args)
        for k, v in (edits or {}).items():
            if k in p.card.get("editable_fields", []):
                args[k] = v
        try:
            p.result = executor(args)
        except Exception as exc:  # noqa: BLE001 - surfaced as status
            p.status, p.error = "failed", str(exc)[:300]
            self._save(approval_id)
            raise
        self._save(approval_id)
        return p.result

    def deny(self, approval_id: str, *, approver: str = "") -> dict:
        with self._lock:
            p = self.get(approval_id)
            if p.status == "pending":
                p.status, p.approver = "denied", approver
                self._save(approval_id)
        return self.status(approval_id)


def deny_all(_request) -> bool:
    return False


def approval_routes(router, queue: ApprovalQueue, owner_check: Callable[[Any], bool] | None = None,
                    path: str = "/approvals") -> None:
    """Attach list/approve/deny endpoints for a queue to an APIRouter.

    ``owner_check(request)`` must return True for the owner. With none supplied nobody can approve
    (no header or other client-supplied claim is ever trusted)."""
    from fastapi import HTTPException

    check = owner_check or deny_all

    def _is_owner(request: Request) -> bool:
        try:
            return check(request) is True
        except Exception:  # noqa: BLE001 - a failing check is a "no"
            return False

    @router.get(path)
    def _list(status: str | None = None):
        return {"approvals": queue.list(status)}

    @router.post(path + "/{approval_id}/approve")
    def _approve(approval_id: str, request: Request, body: dict | None = None):
        if not _is_owner(request):
            raise HTTPException(403, "owner approval required")
        try:
            result = queue.approve(approval_id, approver="owner", owner=True, edits=(body or {}).get("edits"))
        except KeyError as e:
            raise HTTPException(404, str(e))
        except ValueError as e:
            raise HTTPException(409, str(e))
        return {"status": "approved", "result": _jsonable(result)}

    @router.post(path + "/{approval_id}/deny")
    def _deny(approval_id: str, request: Request):
        if not _is_owner(request):
            raise HTTPException(403, "owner decision required")
        try:
            return queue.deny(approval_id, approver="owner")
        except KeyError as e:
            raise HTTPException(404, str(e))
