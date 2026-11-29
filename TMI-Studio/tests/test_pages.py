import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tmi.pages import PageStore, create_router, render_html


def test_create_update_revert_and_escape():
    s = PageStore()
    p = s.create("Plan", blocks=[{"type": "text", "text": "<script>x</script>"}])
    assert "&lt;script&gt;" in render_html(p) and "<script>" not in render_html(p)
    s.update(p.id, title="Plan v2")
    assert s.get(p.id).version == 2
    assert s.revert(p.id).title == "Plan"
    with pytest.raises(ValueError):
        s.create("bad", blocks=[{"type": "iframe"}])


def test_image_src_sanitised_and_share_links():
    s = PageStore()
    p = s.create("x", blocks=[{"type": "image", "src": "javascript:alert(1)"}])
    assert "javascript" not in render_html(p)
    tok = s.share(p.id)
    assert s.resolve_share(tok).id == p.id
    s.unshare(tok)
    with pytest.raises(KeyError):
        s.resolve_share(tok)


def test_router():
    app = FastAPI()
    app.include_router(create_router())
    c = TestClient(app)
    pid = c.post("/api/pages", json={"title": "T", "blocks": [{"type": "heading", "text": "H"}]}).json()["id"]
    assert "<h2>H</h2>" in c.get(f"/api/pages/{pid}/html").text
    tok = c.post(f"/api/pages/{pid}/share").json()["token"]
    assert c.get(f"/api/pages/shared/{tok}").status_code == 200
    assert c.get("/api/pages/shared/nope").status_code == 404
