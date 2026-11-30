"""One owner approval inbox: the studio.db ``approvals`` table (``/api/approvals``) is the source of truth.

Row ``source`` says who owns the action behind a card:

    gate              spend / content approvals (tmi.gate) - resolving grants/denies the row (unchanged)
    owner_gate        tmi.owner_gate.ApprovalQueue cards (/api/v1/approvals: comms, commerce, machines, ...)
    routine           tmi.routines.RoutineEngine queued steps (/api/v1/routines/approvals, approvals.json)
    desktop_operator  tmi.desktop_operator action cards (/api/operator/...)
    auto_run          Auto-chat pause cards (confirm / edit) waiting in a run (/api/auto/runs/{id}/resolve)

The other stores are views/adapters: each mirrors its cards into this table as they are created and
decided (listeners), and each registers a resolver here, so a decision taken anywhere — the React
approvals bar, voice mode (``/api/approvals/{id}/approve|deny``), ``/api/v1/approvals``, the routines
or operator endpoints, or the run card itself — settles the same row. Secret cards (API key entry)
are never mirrored: their value only ever goes through the run's own masked card.

Mirrored rows use ``kind`` = the card kind (never "spend"), so they can never satisfy ``Gate.run_paid``
or ``run_metered``; a paid action still needs its own spend row.
"""

from __future__ import annotations

import json
import logging
import threading
from typing import Any, Callable

log = logging.getLogger("tmi.approval_inbox")

# source-specific status -> inbox status (pending | granted | denied | failed | consumed | expired)
_STATUS = {"pending": "pending", "approved": "granted", "granted": "granted", "done": "granted",
           "denied": "denied", "rejected": "denied", "deny": "denied", "failed": "failed",
           "expired": "expired", "consumed": "consumed", "cancelled": "denied"}

Resolver = Callable[[str, bool], Any]


class ApprovalInbox:
    def __init__(self, studio):
        self.studio = studio
        self.db = studio.db
        self._resolvers: dict[str, Resolver] = {}
        self._lock = threading.RLock()

    # ---------------------------------------------------------------- adapters
    def register(self, source: str, resolver: Resolver) -> None:
        self._resolvers[source] = resolver

    def upsert(self, source: str, item_id: str, *, kind: str = "action", title: str = "", detail: Any = "",
               tool: str = "", amount_usd: float = 0.0, provider: str = "", operation: str = "",
               status: str = "pending", note: str = "") -> dict | None:
        """Create the mirrored row, or move its status. Never raises (adapters must not break sources)."""
        try:
            from tmi.redact import redact

            secrets = self.studio.settings.secret_values()
            if not isinstance(detail, str):
                detail = json.dumps(detail, ensure_ascii=False, default=str)
            detail = redact(detail, secrets)[:4000]
            title = redact(str(title or tool or kind), secrets)[:300]
            status = _STATUS.get(status, status)
            with self._lock:
                row = self.db.get_approval(item_id)
                if row is None:
                    if kind == "spend":
                        kind = "action"  # only tmi.gate writes spend rows
                    return self.db.request_approval(kind=kind, provider=provider, operation=operation,
                                                    amount_usd=amount_usd, note=note or title, status=status,
                                                    source=source, tool=tool, title=title, detail=detail,
                                                    approval_id=item_id)
                if row.get("source", "gate") != source:
                    return row  # never let an adapter overwrite another source's row
                if row["status"] != status:
                    self.db.set_approval_status(item_id, status)
                return self.db.get_approval(item_id)
        except Exception:  # noqa: BLE001
            log.exception("approval inbox mirror failed (%s %s)", source, item_id)
            return None

    def mark(self, item_id: str, status: str) -> None:
        try:
            row = self.db.get_approval(item_id)
            if row is not None and row["status"] != _STATUS.get(status, status):
                self.db.set_approval_status(item_id, _STATUS.get(status, status))
        except Exception:  # noqa: BLE001
            log.exception("approval inbox mark failed (%s)", item_id)

    # ---------------------------------------------------------------- owner decision
    def resolve(self, item_id: str, decision: str) -> dict:
        """The owner approves/denies one card, whatever store it came from. Returns {approval, result}."""
        if decision not in ("approve", "deny"):
            raise ValueError("decision must be approve or deny")
        row = self.db.get_approval(item_id)
        if row is None:
            raise KeyError(f"unknown approval {item_id}")
        approved = decision == "approve"
        source = row.get("source") or "gate"
        if source == "gate":
            (self.studio.gate.grant if approved else self.studio.gate.deny)(item_id)
            return {"approval": self.db.get_approval(item_id), "result": None}
        if row["status"] != "pending":
            raise ValueError(f"approval {item_id} is {row['status']}")
        resolver = self._resolvers.get(source)
        if resolver is None:
            self.mark(item_id, "expired")
            raise ValueError("this approval's action is no longer available; request it again")
        try:
            result = resolver(item_id, approved)
        except Exception as exc:  # noqa: BLE001
            self.mark(item_id, "failed")
            raise ValueError(str(exc)[:300]) from exc
        current = self.db.get_approval(item_id)
        if current and current["status"] == "pending":  # adapter did not report back: settle it here
            self.mark(item_id, "granted" if approved else "denied")
        return {"approval": self.db.get_approval(item_id), "result": result}

    def pending(self) -> list[dict]:
        return self.db.approvals(status="pending")


# ---------------------------------------------------------------- per-studio singleton + wiring
_INBOXES: dict[int, ApprovalInbox] = {}
_LOCK = threading.Lock()


def inbox_for(studio) -> ApprovalInbox:
    with _LOCK:
        box = getattr(studio, "_approval_inbox", None)
        if box is None:
            box = ApprovalInbox(studio)
            try:
                studio._approval_inbox = box
            except Exception:  # noqa: BLE001
                _INBOXES[id(studio)] = box
        return box


def wire_owner_gate(inbox: ApprovalInbox, queue) -> None:
    """owner_gate.ApprovalQueue -> inbox (mirror every card + resolver that executes it)."""
    def on_change(status: str, item: dict) -> None:
        card = item.get("card") or {}
        action = card.get("action") or {}
        inbox.upsert("owner_gate", item["id"], kind=card.get("kind") or "action", title=card.get("title", ""),
                     detail={"summary": card.get("summary", ""), "args": action.get("args_preview"),
                             "cost": card.get("cost")},
                     tool=str(action.get("tool") or ""), status=status)

    def resolver(item_id: str, approved: bool):
        if approved:
            return queue.approve(item_id, approver="owner", owner=True)
        return queue.deny(item_id, approver="owner")

    queue.add_listener(on_change)
    inbox.register("owner_gate", resolver)
    for item in queue.list("pending"):
        on_change("pending", item)


def wire_routines(inbox: ApprovalInbox, engine) -> None:
    def on_change(status: str, item: dict) -> None:
        step = item.get("step") or {}
        inbox.upsert("routine", item["id"], kind="routine",
                     title=f"Routine '{item.get('routine_name', '')}' needs approval",
                     detail=f"{step.get('tool') or step.get('summary') or 'an action'}: {item.get('reason', '')}",
                     tool=str(step.get("tool") or ""), status=status)

    def resolver(item_id: str, approved: bool):
        return engine.approve(item_id) if approved else engine.reject(item_id)

    engine.add_approval_listener(on_change)
    inbox.register("routine", resolver)
    for item in engine.list_approvals("pending"):
        on_change("pending", item)


def wire_operator(inbox: ApprovalInbox, studio, engine) -> None:
    """Desktop operator cards. If an Auto run is paused on the card, the decision goes through the run."""
    def on_change(status: str, item: dict) -> None:
        inbox.upsert("desktop_operator", item["id"], kind="desktop", title=item.get("title", ""),
                     detail=f"{item.get('preview', '')}\nWhy approval: {item.get('reason', '')}",
                     tool=f"desktop:{item.get('app', '')}", status=status)

    def resolver(item_id: str, approved: bool):
        run_id = _run_waiting_on(lambda p: (p.get("action") or {}).get("do") == "operator_approval"
                                 and (p.get("action") or {}).get("id") == item_id)
        if run_id:
            return _resolve_run(studio, run_id, approved)
        return engine.resolve(item_id, "approve" if approved else "deny", origin="owner")

    engine.add_approval_listener(on_change)
    inbox.register("desktop_operator", resolver)


def _run_waiting_on(match: Callable[[dict], bool]) -> str | None:
    from tmi import auto_agent

    for run_id, run in list(auto_agent.RUNS.items()):
        pending = run.get("pending") if isinstance(run, dict) else None
        if run.get("status") == "awaiting_approval" and pending and match(pending):
            return run_id
    return None


def _resolve_run(studio, run_id: str, approved: bool) -> dict:
    from tmi import auto_agent

    view = auto_agent.resolve(studio, run_id, "approve" if approved else "deny")
    try:
        studio.jobs.enqueue("auto_chat", {"run_id": run_id}, lane="interactive")
    except Exception:  # noqa: BLE001 - no job runner (tests/CLI): advance inline
        view = auto_agent.advance(studio, run_id)
    return {"run_id": run_id, "status": view.get("status")}


def run_card_id(run_id: str, call_id: str) -> str:
    return f"run_{run_id}_{call_id}"[:64]


def mirror_run_pause(studio, run: dict, pending: dict) -> None:
    """Auto-run confirm/edit cards appear in the one inbox (spend has its own gate row; secrets never)."""
    if pending.get("kind") in ("spend", "secret"):
        return
    call = pending.get("call") or {}
    inbox = inbox_for(studio)
    item_id = run_card_id(run["id"], str(call.get("id") or ""))
    inbox.upsert("auto_run", item_id, kind=pending.get("kind") or "confirm", title=pending.get("title", ""),
                 detail=pending.get("detail", ""), tool=pending.get("tool", ""), status="pending",
                 note=f"run:{run['id']}")
    pending["inbox_id"] = item_id


def settle_run_pause(studio, run: dict, pending: dict, approved: bool) -> None:
    if pending.get("inbox_id"):
        inbox_for(studio).mark(pending["inbox_id"], "granted" if approved else "denied")


def register_auto_runs(studio) -> None:
    def resolver(item_id: str, approved: bool):
        run_id = _run_waiting_on(lambda p: p.get("inbox_id") == item_id)
        if not run_id:
            raise ValueError("the run waiting on this approval has finished or expired")
        return _resolve_run(studio, run_id, approved)

    inbox_for(studio).register("auto_run", resolver)


__all__ = ["ApprovalInbox", "inbox_for", "wire_owner_gate", "wire_routines", "wire_operator",
           "register_auto_runs", "mirror_run_pause", "settle_run_pause", "run_card_id"]
