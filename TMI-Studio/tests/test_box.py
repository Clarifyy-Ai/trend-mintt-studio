import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tmi.box import BoxManager, MockBoxBackend, create_router


def test_mock_shell_never_executes(tmp_path):
    m = BoxManager(tmp_path, MockBoxBackend())
    b = m.create()
    sid = b.open_session()
    res = b.run(sid, "rm -rf /")
    assert res["mock"] and "would run" in res["stdout"]
    assert b.run(sid, "echo hi")["stdout"] == "hi\n"
    m.stop(b.id)
    with pytest.raises(RuntimeError):
        b.run(sid, "echo x")


def test_files_confined(tmp_path):
    b = BoxManager(tmp_path).create()
    b.write_file("a/b.txt", "hello")
    assert b.read_file("a/b.txt") == "hello" and b.list_files() == ["a/b.txt"]
    with pytest.raises(PermissionError):
        b.read_file("../../etc/passwd")


def test_router(tmp_path):
    app = FastAPI()
    app.include_router(create_router(BoxManager(tmp_path)))
    c = TestClient(app)
    bid = c.post("/api/box").json()["id"]
    sid = c.post(f"/api/box/{bid}/sessions").json()["session_id"]
    assert c.post(f"/api/box/{bid}/sessions/{sid}/run", json={"command": "pwd"}).json()["stdout"] == "/workspace\n"
    assert c.put(f"/api/box/{bid}/files", json={"path": "x.txt", "text": "1"}).status_code == 200
    assert c.get(f"/api/box/{bid}/file", params={"path": "../x"}).status_code == 400
