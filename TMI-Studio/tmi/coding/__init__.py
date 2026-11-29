"""Coding workspace + cloud coding agents.

Local browsing reuses tmi.code_workspace.Workspace (path confinement, secret-file guard). Cloud
coding agents are a provider interface with a mock implementation only: launching never contacts a
remote service, and pushing/opening a PR is an approval request.
"""

from __future__ import annotations

import uuid
from pathlib import Path

from tmi.code_workspace import Workspace
from tmi.owner_gate import ApprovalQueue, approval_routes
from tmi.store.records import collection


class MockCloudAgentProvider:
    name, paid = "mock", False

    def launch(self, repo: str, task: str) -> dict:
        return {"remote_id": "mock-" + uuid.uuid4().hex[:8], "status": "completed",
                "summary": f"[mock] planned changes for: {task[:120]}", "diff": "", "mock": True}

    def open_pr(self, remote_id: str, title: str) -> dict:
        return {"url": f"mock://pr/{remote_id}", "title": title, "mock": True}


class CodingService:
    def __init__(self, state_dir: Path | None = None, provider=None, queue: ApprovalQueue | None = None, *,
                 persist: bool = False, url: str | None = None) -> None:
        self.state_dir = state_dir
        self.provider = provider or MockCloudAgentProvider()
        self.queue = queue or ApprovalQueue()
        # Workspaces persist as their root folder and are reopened (same confinement) on load.
        self._roots: dict[str, str] = collection("coding.workspace", persist, url=url)
        self.workspaces: dict[str, Workspace] = {}
        for wid, root in list(self._roots.items()):
            try:
                self.workspaces[wid] = Workspace(Path(root), state_dir=self.state_dir)
            except Exception:  # noqa: BLE001 - folder vanished; drop it
                del self._roots[wid]
        self.jobs: dict[str, dict] = collection("coding.job", persist, url=url)
        self.queue.register_resumer("coding.open_pr", lambda a, c: self.provider.open_pr(c["remote_id"], a["title"]))

    def open(self, root: str) -> dict:
        path = Path(root)
        if not path.is_absolute() or not path.is_dir():
            raise ValueError("use an existing absolute folder")
        ws = Workspace(path, state_dir=self.state_dir)
        wid = "ws_" + uuid.uuid4().hex[:8]
        self.workspaces[wid] = ws
        self._roots[wid] = str(ws.root)
        return {"id": wid, "root": str(ws.root)}

    def tree(self, wid: str, path: str = "") -> list:
        return self.workspaces[wid].tree(path)

    def read(self, wid: str, path: str) -> dict:
        return self.workspaces[wid].read(path)

    def launch_agent(self, repo: str, task: str) -> dict:
        jid = "cj_" + uuid.uuid4().hex[:8]
        res = self.provider.launch(repo, task)
        self.jobs[jid] = {"id": jid, "repo": repo, "task": task, **res}
        return self.jobs[jid]

    def request_pr(self, jid: str, title: str) -> dict:
        job = self.jobs[jid]
        return self.queue.request(kind="outbound", tool="coding.open_pr", args={"repo": job["repo"], "title": title},
                                  executor=lambda a: self.provider.open_pr(job["remote_id"], a["title"]),
                                  title=f"Open PR on {job['repo']}", level="medium",
                                  reasons=["Publishes code to a remote repository."],
                                  context={"remote_id": job["remote_id"]})


def create_router(service: CodingService, owner_check=None, prefix: str = "/api/coding"):
    from fastapi import APIRouter, HTTPException

    from tmi.code_workspace import WorkspaceError

    r = APIRouter(prefix=prefix, tags=["coding"])

    @r.post("/workspaces")
    def open_(body: dict):
        try:
            return service.open(body.get("root", ""))
        except (ValueError, WorkspaceError) as ex:
            raise HTTPException(422, str(ex))

    @r.get("/workspaces")
    def workspaces():
        return {"workspaces": [{"id": w, "root": str(ws.root)} for w, ws in service.workspaces.items()]}

    @r.get("/workspaces/{wid}/tree")
    def tree(wid: str, path: str = ""):
        if wid not in service.workspaces:
            raise HTTPException(404, "workspace not found")
        try:
            return {"entries": service.tree(wid, path)}
        except WorkspaceError as ex:
            raise HTTPException(400, str(ex))

    @r.get("/workspaces/{wid}/file")
    def read(wid: str, path: str):
        if wid not in service.workspaces:
            raise HTTPException(404, "workspace not found")
        try:
            return service.read(wid, path)
        except WorkspaceError as ex:
            raise HTTPException(400, str(ex))

    @r.post("/agents")
    def launch(body: dict):
        return service.launch_agent(body.get("repo", ""), body.get("task", ""))

    @r.get("/agents")
    def jobs():
        return {"jobs": list(service.jobs.values())}

    @r.get("/agents/{jid}")
    def job(jid: str):
        if jid not in service.jobs:
            raise HTTPException(404, "job not found")
        return service.jobs[jid]

    @r.post("/agents/{jid}/pr")
    def pr(jid: str, body: dict):
        if jid not in service.jobs:
            raise HTTPException(404, "job not found")
        return {"status": "approval_required", "approval": service.request_pr(jid, body.get("title", "TMI change"))}

    approval_routes(r, service.queue, owner_check)
    return r
