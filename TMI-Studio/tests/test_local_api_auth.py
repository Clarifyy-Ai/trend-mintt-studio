"""Per-launch local API token: bootstrap handshake, 401/403 split, React mount."""

import pytest
from fastapi.testclient import TestClient

from tmi.studio import Studio
from tmi.web import server


@pytest.fixture
def app(tmp_path, monkeypatch):
    data = tmp_path / "data"
    monkeypatch.setenv("TMI_DATA_DIR", str(data))
    monkeypatch.delenv("TMI_ENV_FILE", raising=False)
    studio = Studio.open(project=tmp_path, data_path=data, use_process_env=False, start_workers=False)
    yield server.create_app(studio)
    studio.close()


def test_token_is_per_launch(app, tmp_path):
    other = server.create_app(app.state.studio)
    assert app.state.local_session != other.state.local_session
    assert app.state.bootstrap_token != other.state.bootstrap_token
    assert len(app.state.local_session) >= 32


def test_api_requires_token(app):
    with TestClient(app) as c:
        assert c.get("/api/health").status_code == 200
        r = c.get("/api/settings")
        assert r.status_code == 401
        assert app.state.local_session not in r.text
        assert c.get("/api/settings", headers={"Authorization": "Bearer nope"}).status_code == 401
        ok = c.get("/api/settings", headers={"Authorization": f"Bearer {app.state.local_session}"})
        assert ok.status_code == 200
        assert app.state.local_session not in ok.text
        assert app.state.local_session not in c.get("/").text


def test_bootstrap_sets_cookie_once_and_redirects_to_react(app):
    with TestClient(app, follow_redirects=False) as c:
        r = c.get(f"/?tmi_bootstrap={app.state.bootstrap_token}")
        assert r.status_code == 303
        assert r.headers["location"] == ("/app/" if server.DIST_DIR.is_dir() else "/")
        assert "httponly" in r.headers["set-cookie"].lower()
        assert "samesite=strict" in r.headers["set-cookie"].lower()
        assert c.get("/api/settings").status_code == 200  # cookie now authenticates
    with TestClient(app, follow_redirects=False) as again:
        assert again.get(f"/?tmi_bootstrap={app.state.bootstrap_token}").status_code == 403


def test_untrusted_origin_is_403_even_with_token(app):
    good = {"Authorization": f"Bearer {app.state.local_session}"}
    with TestClient(app) as c:
        assert c.get("/api/settings", headers={"Origin": "https://evil.example", **good}).status_code == 403
        assert c.get("/api/settings", headers={"Host": "evil.example", **good}).status_code == 403


@pytest.mark.skipif(not server.DIST_DIR.is_dir(), reason="React build (tmi/web/dist) not present")
def test_react_app_served_and_legacy_reachable(app):
    with TestClient(app) as c:
        r = c.get("/app/")
        assert r.status_code == 200
        assert r.text == (server.DIST_DIR / "index.html").read_text(encoding="utf-8")
        legacy = c.get("/?legacy=1")
        assert legacy.status_code == 200 and "Trend Mintt" in legacy.text
