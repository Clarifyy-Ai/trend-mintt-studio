from fastapi import FastAPI
from fastapi.testclient import TestClient

from tmi.coding import CodingService, create_router


def test_workspace_reuse_and_pr_gate(tmp_path):
    (tmp_path / "proj").mkdir()
    (tmp_path / "proj" / "a.py").write_text("print(1)\n")
    svc = CodingService(state_dir=tmp_path / "state")
    wid = svc.open(str(tmp_path / "proj"))["id"]
    assert "print(1)" in str(svc.read(wid, "a.py"))
    job = svc.launch_agent("org/repo", "add tests")
    assert job["mock"] and job["status"] == "completed"
    card = svc.request_pr(job["id"], "Add tests")
    assert svc.queue.status(card["id"])["status"] == "pending"
    assert svc.queue.approve(card["id"], approver="owner", owner=True)["url"].startswith("mock://")


def test_router(tmp_path):
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "x.txt").write_text("hi")
    app = FastAPI()
    app.include_router(create_router(CodingService(state_dir=tmp_path / "s")))
    c = TestClient(app)
    assert c.post("/api/coding/workspaces", json={"root": "relative"}).status_code == 422
    wid = c.post("/api/coding/workspaces", json={"root": str(tmp_path / "p")}).json()["id"]
    assert c.get(f"/api/coding/workspaces/{wid}/tree").status_code == 200
    assert c.get(f"/api/coding/workspaces/{wid}/file", params={"path": "../../x"}).status_code == 400
