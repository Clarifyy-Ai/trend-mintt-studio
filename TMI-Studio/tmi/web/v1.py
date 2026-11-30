"""Wire the standalone service packages into the web app under /api/v1/<name>.

Every HTTP route here sits behind the server's local-session guard (launch token cookie or
`Authorization: Bearer`). The one exception is the routines webhook (/api/v1/hooks/{id}/{secret}),
which authenticates by its path secret. The /ws events socket is checked with ``authorize=``.

The owner is whoever holds the valid local session/launch token, or a tmi.auth user whose role is
"owner". No request header is ever trusted as an ownership claim.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable

from fastapi import APIRouter, FastAPI, HTTPException, Request

log = logging.getLogger(__name__)

V1 = "/api/v1"
WEBHOOK_PREFIX = V1 + "/hooks/"


@dataclass
class Services:
    bus: Any
    jobs: Any
    worker: Any
    approvals: Any
    memory: Any
    skills: Any
    routines: Any
    library: Any
    notifications: Any
    pages: Any
    box: Any
    machines: Any
    comms: Any
    voice: Any
    teammates: Any
    coding: Any
    commerce: Any
    auth: Any
    billing: Any
    mounted: list = field(default_factory=list)


def build_services(data_dir) -> Services:
    from tmi.box import BoxManager
    from tmi.billing import Billing
    from tmi.auth import Auth
    from tmi.coding import CodingService
    from tmi.commerce import Commerce
    from tmi.comms import Comms
    from tmi.events import EventBus
    from tmi.library import Library
    from tmi.machines import MachineRegistry
    from tmi.memory.unified import store_for as memory_store_for
    from tmi.notifications import NotificationCenter
    from tmi.owner_gate import ApprovalQueue
    from tmi.pages import PageStore
    from tmi.queue import JobStore, Worker
    from tmi.routines import RoutineEngine
    from tmi.skills import SkillRegistry
    from tmi.teammates import Teammates
    from tmi.voice import VoiceService

    bus = EventBus()

    def publish(topic: str, data: Any) -> None:
        try:
            bus.publish(topic, data)
        except Exception:  # pragma: no cover - the bus never breaks a service
            log.exception("event publish failed: %s", topic)

    approvals = ApprovalQueue(persist=True, on_change=lambda status, item: publish(f"approval.{status}", item))
    jobs = JobStore()
    # Worker events are already named "job.<status>"; publish them as-is (was "job.job.<status>").
    # The worker is NOT started: tmi.queue has no handlers; every job runs on tmi.jobs.JobRunner
    # (studio.db). JobStore stays for the /api/v1/queue views.
    worker = Worker(jobs, on_event=lambda name, job: publish(name, job))
    notifications = NotificationCenter(data_dir / "notifications",
                                       on_created=lambda n: publish("notification.created", n))
    library = Library(data_dir / "library", on_added=lambda item: publish("library.file_added", item))
    # The one routines engine. Its runner starts real agent/orchestrator jobs once the Studio is
    # bound at startup (tmi.routines.runner.bind_studio via tmi.observability.health_api).
    from tmi.routines.runner import default_runner
    routines = RoutineEngine(data_dir / "routines", runner=default_runner(),
                             notifier=lambda ev, title, body, data: notifications.notify(ev, title, body, data=data))
    return Services(
        bus=bus, jobs=jobs, worker=worker, approvals=approvals,
        memory=memory_store_for(data_dir), skills=SkillRegistry(data_dir / "skills"),
        routines=routines, library=library, notifications=notifications,
        pages=PageStore(persist=True), box=BoxManager(data_dir / "box"),
        machines=MachineRegistry(queue=approvals, persist=True),
        comms=Comms(queue=approvals, persist=True), voice=VoiceService(),
        teammates=Teammates(persist=True),
        coding=CodingService(state_dir=data_dir / "coding", queue=approvals, persist=True),
        commerce=Commerce(queue=approvals, persist=True), auth=Auth(queue=approvals, persist=True),
        billing=Billing(queue=approvals, persist=True),
    )


def mount_v1(app: FastAPI, authorized: Callable[[Any], bool], ws_authorized: Callable[[Any], bool],
             data_dir) -> Services:
    from tmi import auth as auth_pkg, billing, box, coding, commerce, comms, machines, pages, teammates, voice
    from tmi.events import create_events_router
    from tmi.library import create_router as library_router
    from tmi.memory import create_router as memory_router
    from tmi.notifications import create_router as notifications_router
    from tmi.owner_gate import approval_routes
    from tmi.routines import create_router as routines_router, create_webhook_router
    from tmi.skills import create_router as skills_router

    s = build_services(data_dir)

    def _bearer(request) -> str:
        h = request.headers.get("authorization", "")
        return h[7:].strip() if h[:7].lower() == "bearer " else ""

    def auth_user(request) -> dict | None:
        token = _bearer(request)
        if not token:
            return None
        try:
            return s.auth.authenticate(token)
        except PermissionError:
            return None

    def is_owner(request) -> bool:
        if authorized(request):
            return True
        user = auth_user(request)
        return bool(user and user.get("role") == "owner")

    def current_user(request) -> str:
        user = auth_user(request)
        return user["email"] if user else "owner"

    def at(name: str) -> str:
        return f"{V1}/{name}"

    routers = {
        "pages": pages.create_router(s.pages, prefix=at("pages")),
        "box": box.create_router(s.box, prefix=at("box")),
        "machines": machines.create_router(s.machines, owner_check=is_owner, prefix=at("machines")),
        "comms": comms.create_router(s.comms, owner_check=is_owner, prefix=at("comms")),
        "voice": voice.create_router(s.voice, prefix=at("voice")),
        "teammates": teammates.create_router(s.teammates, current_user=current_user, prefix=at("teammates")),
        "coding": coding.create_router(s.coding, owner_check=is_owner, prefix=at("coding")),
        "commerce": commerce.create_router(s.commerce, owner_check=is_owner, prefix=at("commerce")),
        "auth": auth_pkg.create_router(s.auth, owner_check=is_owner, prefix=at("auth")),
        "billing": billing.create_router(s.billing, owner_check=is_owner, prefix=at("billing")),
    }
    routers.update({
        "memory": memory_router(lambda: s.memory, prefix=f"{V1}/memory"),
        "skills": skills_router(lambda: s.skills, prefix=f"{V1}/skills"),
        "routines": routines_router(lambda: s.routines, prefix=f"{V1}/routines"),
        "library": library_router(lambda: s.library, prefix=f"{V1}/library"),
        # The package's own paths are /notifications/... and /push/..., so the frontend client calls
        # /api/v1/notifications/notifications/... (kept as agreed with frontend/src/api/v1.ts).
        "notifications": notifications_router(lambda: s.notifications, prefix=at("notifications")),
    })
    for name, router in routers.items():
        app.include_router(router)
        s.mounted.append(name)

    # Queue: read-only job views plus cancel (handlers are registered in-process).
    q = APIRouter(prefix=f"{V1}/queue", tags=["queue"])

    @q.get("/jobs")
    def queue_jobs(status: str | None = None):
        return {"jobs": s.jobs.list(status=status)}

    @q.get("/jobs/{job_id}")
    def queue_job(job_id: str):
        job = s.jobs.get(job_id)
        if job is None:
            raise HTTPException(404, "job not found")
        return job

    @q.post("/jobs/{job_id}/cancel")
    def queue_cancel(job_id: str):
        if s.jobs.get(job_id) is None:
            raise HTTPException(404, "job not found")
        return {"cancelled": bool(s.jobs.cancel(job_id))}

    app.include_router(q)
    s.mounted.append("queue")

    # Unified owner inbox over the one shared ApprovalQueue.
    inbox = APIRouter(prefix=V1, tags=["approvals"])
    approval_routes(inbox, s.approvals, owner_check=is_owner, path="/approvals")
    app.include_router(inbox)
    s.mounted.append("approvals")

    app.include_router(create_events_router(s.bus, path="/ws", authorize=ws_authorized))
    # Public webhook: outside the token guard (see WEBHOOK_PREFIX in the server middleware).
    app.include_router(create_webhook_router(lambda: s.routines), prefix=V1)

    def _startup() -> None:
        # s.worker is deliberately not started (no handlers registered; see build_services).
        s.routines.start()

    def _shutdown() -> None:
        for stop in (lambda: s.worker.stop(timeout=5), s.routines.stop, s.library.close):
            try:
                stop()
            except Exception:  # noqa: BLE001
                log.exception("v1 shutdown step failed")
        from tmi.store import dispose_all

        dispose_all()

    app.router.on_startup.append(_startup)
    app.router.on_shutdown.append(_shutdown)
    return s


__all__ = ["V1", "WEBHOOK_PREFIX", "Services", "build_services", "mount_v1"]
