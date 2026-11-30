"""/api/v1/operator through the real app with a fake desktop (session guard, approvals, settings, stop-all)."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from test_desktop_operator import El, FakeDesk, FakeImg, FakeInputs, FakeUIA, notepad_tree  # noqa: F401
from tmi.desktop_operator import win32
from tmi.desktop_operator.context import ActiveWindowTracker
from tmi.desktop_operator.service import DesktopOperator, set_operator
from tmi.studio import Studio
from tmi.web import server
from web_auth import authorize

P = "/api/v1/operator"


@pytest.fixture
def client(tmp_path, monkeypatch):
    from test_desktop_operator import desk as _desk_fixture  # noqa: F401 - documented reuse
    d = FakeDesk()
    d.add(100, "notes.txt - Notepad", "Notepad.exe", 10)
    d.add(200, "1Password", "1Password.exe", 20, rect={"left": 1500, "top": 900, "right": 1900, "bottom": 1100,
                                                        "width": 400, "height": 200})
    d.fg = 100
    mon = {"device": "D1", "primary": True, "dpi": 96, "scale": 1.0, "index": 1,
           "rect": {"left": 0, "top": 0, "right": 1920, "bottom": 1080, "width": 1920, "height": 1080},
           "work": {"left": 0, "top": 0, "right": 1920, "bottom": 1040, "width": 1920, "height": 1040}}
    for name, fn in {"is_window": lambda h: h in d.windows, "is_visible": lambda h: True, "is_minimized": lambda h: False,
                     "title": lambda h: d.windows.get(h, {}).get("title", ""),
                     "window_rect": lambda h: dict(d.windows[h]["rect"]), "desktop_locked": lambda: False,
                     "monitors": lambda: [mon], "monitor_for_window": lambda h: dict(mon), "dpi_for_window": lambda h: 96,
                     "virtual_screen": lambda: {"left": 0, "top": 0, "width": 1920, "height": 1080},
                     "root_of": lambda h: h, "foreground": lambda: d.fg, "top_level_windows": lambda: list(d.windows),
                     "ensure_dpi_aware": lambda: "per_monitor"}.items():
        monkeypatch.setattr(win32, name, fn)
    data = tmp_path / "data"
    monkeypatch.setenv("TMI_DATA_DIR", str(data))
    studio = Studio.open(project=tmp_path, data_path=data, use_process_env=False)
    root, els = notepad_tree()
    op = DesktopOperator(studio.settings.data_dir, studio, uia_backend=FakeUIA({100: root}, focused=els["doc"]),
                         inputs=FakeInputs(d), grabber=lambda r: FakeImg((r["width"], r["height"])), ident=d.ident,
                         tracker=ActiveWindowTracker({999}, ident=d.ident, foreground=lambda: d.fg))
    op.els = els
    set_operator(op)
    app = server.create_app(studio)
    with TestClient(app) as c:
        c.op = op
        yield c
    set_operator(None)
    studio.close()


def test_requires_local_session(client):
    assert client.get(f"{P}/status").status_code == 401
    assert client.post(f"{P}/act", json={"action": "keys", "keys": "a"}).status_code == 401
    assert client.post(f"{P}/stop-all").status_code == 401


def test_status_context_capture_ocr(client):
    authorize(client)
    st = client.get(f"{P}/status").json()
    assert st["target"]["label"].startswith("Notepad") and "hotkey" in st["settings"] and st["monitors"]
    ctx = client.get(f"{P}/context").json()
    assert ctx["title"] == "notes.txt - Notepad" and ctx["tree"]
    cap = client.post(f"{P}/capture", json={"scope": "window"}).json()
    assert cap["id"].startswith("cap_") and cap["url"].endswith("/image")
    assert client.get(cap["url"]).status_code == 200
    assert client.post(f"{P}/capture", json={"scope": "window", "hwnd": 200}).status_code == 403
    client.op.ocr.available = lambda: False
    assert client.post(f"{P}/ocr", json={"capture_id": cap["id"]}).json()["available"] is False
    assert client.delete(f"{P}/captures").json()["deleted"] >= 1
    wins = client.get(f"{P}/windows").json()["windows"]
    assert {"(private)", "notes.txt - Notepad"} <= {w["title"] for w in wins}


def test_act_approve_flow_and_permissions(client):
    authorize(client)
    r = client.post(f"{P}/act", json={"action": "click", "name": "Save"}).json()
    assert r["status"] == "needs_approval"
    assert client.get(f"{P}/approvals").json()["approvals"][0]["id"] == r["approval"]["id"]
    assert client.post(f"{P}/approvals/{r['approval']['id']}", json={"decision": "maybe"}).status_code == 400
    done = client.post(f"{P}/approvals/{r['approval']['id']}", json={"decision": "approve"}).json()
    assert done["ok"] and client.op.els["save"].invoked == 1
    assert client.post(f"{P}/permissions", json={"app": "notepad.exe", "mode": "session"}).json()["grants"] == {
        "notepad.exe": "session"}
    assert client.post(f"{P}/act", json={"action": "click", "name": "Word wrap"}).json()["ok"]
    assert client.post(f"{P}/permissions", json={"app": "notepad.exe", "mode": "forever"}).status_code == 400
    client.post(f"{P}/permissions/pause", json={"paused": True})
    assert "paused" in client.post(f"{P}/act", json={"action": "keys", "keys": "a"}).json()["error"]
    client.post(f"{P}/permissions/pause", json={"paused": False})
    events = [e["event"] for e in client.get(f"{P}/audit").json()["events"]]
    assert "action.approved" in events and "screen_access.paused" in events


def test_settings_and_stop_all(client, monkeypatch):
    authorize(client)
    import tmi.desktop_operator.tray as tray
    monkeypatch.setattr(tray, "get_autostart", lambda winreg=None: False)
    calls = []
    monkeypatch.setattr(tray, "set_autostart", lambda on, winreg=None, command=None: calls.append(on) or on)
    assert client.get(f"{P}/settings").json()["hotkey"] == "ctrl+shift+space"
    assert client.put(f"{P}/settings", json={"hotkey": "win+space"}).status_code == 400
    out = client.put(f"{P}/settings", json={"hotkey": "ctrl+alt+space", "start_with_windows": True,
                                            "capture_retention": "keep_24h"}).json()
    assert out["settings"]["hotkey"] == "ctrl+alt+space" and out["start_with_windows"] is True and calls == [True]
    r = client.post(f"{P}/act", json={"action": "keys", "keys": "^b"}).json()
    assert r["status"] == "needs_approval"
    s = client.post(f"{P}/stop-all").json()
    assert s["stopped"] and s["pending_dropped"] == 1
    assert client.get(f"{P}/approvals").json()["approvals"] == []
    assert client.post(f"{P}/overlay/show").status_code == 409  # no desktop window in tests
    assert client.get(f"{P}/apps").json()["apps"][0]["name"] == "notepad"


def test_operator_tools_in_orchestrator_catalog(client):
    authorize(client)
    tools = {t["name"] for t in client.get("/api/v1/orchestrator/tools").json()["tools"]}
    assert {"screen_context", "ui_click", "ui_type", "verify_state", "app_action", "dj_render_mix"} <= tools
    agents = {a["id"]: a for a in client.get("/api/v1/orchestrator/agents").json()["agents"]}
    assert "screen_aware" in agents
    assert "dj_render_mix" in agents["screen_aware"]["tools"] and "dj_render_mix" in agents["creative"]["tools"]


def test_dj_tools_get_owner_approved_dirs(client, tmp_path):
    authorize(client)
    from tmi.orchestrator.tools import dj_approved_dirs, dj_tools
    music = tmp_path / "Music"
    music.mkdir()
    assert client.put(f"{P}/settings", json={"approved_dirs": [str(music)]}).status_code == 200
    studio = client.app.state.studio
    assert dj_approved_dirs(studio) == [str(music)]
    tools = {t.name: t for t in dj_tools(studio)}
    assert set(tools) == {"dj_analyze_tracks", "dj_plan_mix", "dj_render_mix"}
    assert tools["dj_render_mix"].risk_class == "document" and tools["dj_plan_mix"].risk_class == "read"
    outside = tmp_path / "elsewhere" / "a.mp3"
    outside.parent.mkdir()
    outside.write_bytes(b"x")
    res = tools["dj_analyze_tracks"].handler({"ctx": {}}, {"paths": [str(outside)]})
    assert res.get("ok") is False and res["error"]
    assert client.put(f"{P}/settings", json={"approved_dirs": "C:/"}).status_code == 400
