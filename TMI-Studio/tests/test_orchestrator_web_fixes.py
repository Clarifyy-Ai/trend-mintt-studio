"""Web fixes found by the UI: /ws socket available, /api/code/edits without a workspace, /favicon.ico."""

from __future__ import annotations

import importlib.util

import pytest
from fastapi.testclient import TestClient

from tmi.studio import Studio
from tmi.web import server
from web_auth import authorize


@pytest.fixture
def client(tmp_path, monkeypatch):
    data = tmp_path / "data"
    monkeypatch.setenv("TMI_DATA_DIR", str(data))
    studio = Studio.open(project=tmp_path, data_path=data, use_process_env=False)
    with TestClient(server.create_app(studio)) as c:
        yield c
    studio.close()


def test_websockets_library_installed_for_uvicorn():
    # uvicorn serves WebSockets only when websockets or wsproto is installed (otherwise /ws is a 404)
    assert importlib.util.find_spec("websockets") or importlib.util.find_spec("wsproto")


def test_ws_connects_with_session(client):
    authorize(client)
    with client.websocket_connect("/ws") as ws:
        assert ws.receive_json()["type"] == "hello"


def test_code_edits_empty_without_workspace(client, monkeypatch):
    from tmi import code_workspace as cw

    def none():
        raise ValueError("Open a code workspace first")
    monkeypatch.setattr(cw, "current", none)
    authorize(client)
    r = client.get("/api/code/edits")
    assert r.status_code == 200 and r.json() == {"edits": []}


def test_favicon_served_publicly(client):
    r = client.get("/favicon.ico")
    assert r.status_code == 200 and r.content and r.headers["content-type"].startswith("image/")
