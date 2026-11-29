from web_auth import authorize
import json
import os
import sys
import time

import pytest
from fastapi.testclient import TestClient

from tmi.studio import Studio
from tmi.web import server

pytestmark = pytest.mark.skipif(os.name != "nt", reason="uses the cmd shell")
PY = f'"{sys.executable}"'


@pytest.fixture
def client(tmp_path, monkeypatch):
    data = tmp_path / "data"
    monkeypatch.setenv("TMI_DATA_DIR", str(data))
    monkeypatch.delenv("TMI_ENV_FILE", raising=False)
    monkeypatch.delenv("TMI_TERMINAL_AUTO_LOW", raising=False)
    studio = Studio.open(project=tmp_path, data_path=data, use_process_env=False, start_workers=True)
    app = server.create_app(studio)
    with TestClient(app) as c:
        authorize(c)
        ws = tmp_path / "ws"
        ws.mkdir()
        assert c.post("/api/code/open", json={"root": str(ws)}).status_code == 200
        yield c
    studio.close()


def _propose(c, code):
    r = c.post("/api/code/terminal/propose", json={"command": f'{PY} -c "{code}"', "shell": "cmd"})
    assert r.status_code == 200, r.text
    return r.json()["command"]


def _events(c, cmd_id):
    out, ev = [], None
    with c.stream("GET", f"/api/code/terminal/{cmd_id}/stream") as r:
        assert r.status_code == 200
        for line in r.iter_lines():
            if line.startswith("event: "):
                ev = line[7:]
            elif line.startswith("data: "):
                out.append((ev, json.loads(line[6:])))
    return out


def test_stream_lines_in_order_and_exit(client):
    rec = _propose(client, "import time,sys;[(print('line',i,flush=True),time.sleep(0.15)) for i in range(4)];sys.exit(3)")
    assert client.post(f"/api/code/terminal/{rec['id']}/run").status_code == 200
    evs = _events(client, rec["id"])
    lines = [d["text"] for e, d in evs if e == "line" and d["stream"] == "stdout"]
    assert lines == [f"line {i}" for i in range(4)]
    assert evs[-1][0] == "exit" and evs[-1][1]["code"] == 3
    final = client.get(f"/api/code/terminal/{rec['id']}").json()["command"]
    assert final["status"] == "done" and final["exit_code"] == 3 and "line 3" in final["stdout"]


def test_stream_redacts_and_strips_ansi(client):
    rec = _propose(client, "print('MY_API_KEY=supersecret123');print(chr(27)+'[31mred'+chr(27)+'[0m')")
    client.post(f"/api/code/terminal/{rec['id']}/run")
    texts = [d["text"] for e, d in _events(client, rec["id"]) if e == "line"]
    assert "supersecret123" not in "".join(texts)
    assert "MY_API_KEY=****" in texts and "red" in texts


def test_stop_kills_process(client):
    rec = _propose(client, "import time;print('start',flush=True);time.sleep(60)")
    client.post(f"/api/code/terminal/{rec['id']}/run")
    deadline = time.time() + 15
    while time.time() < deadline:
        from tmi import terminal_stream
        run = terminal_stream.get(rec["id"])
        if run and run.events:
            break
        time.sleep(0.1)
    t0 = time.time()
    assert client.post(f"/api/code/terminal/{rec['id']}/stop").json()["stopped"] is True
    evs = _events(client, rec["id"])
    assert time.time() - t0 < 20
    assert evs[-1][0] == "exit" and evs[-1][1]["status"] == "stopped"
    assert run.proc.poll() is not None


def test_unapproved_and_blocked_refused(client):
    rec = _propose(client, "print(1)")
    assert client.get(f"/api/code/terminal/{rec['id']}/stream").status_code == 409
    blocked = client.post("/api/code/terminal/propose", json={"command": "format C:", "shell": "cmd"}).json()["command"]
    assert blocked["status"] == "blocked"
    assert client.post(f"/api/code/terminal/{blocked['id']}/run").status_code == 400
    assert client.get(f"/api/code/terminal/{blocked['id']}/stream").status_code == 409
    assert client.get("/api/code/terminal/nope/stream").status_code == 404
