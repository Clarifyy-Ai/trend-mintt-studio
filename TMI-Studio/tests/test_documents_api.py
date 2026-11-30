"""Document endpoints through the real app + local-session middleware."""

import pytest
from fastapi.testclient import TestClient

from tmi.studio import Studio
from tmi.web import routes_documents, server

TELUGU = "తెలుగు భాష"


@pytest.fixture
def app(tmp_path, monkeypatch):
    data = tmp_path / "data"
    monkeypatch.setenv("TMI_DATA_DIR", str(data))
    monkeypatch.delenv("TMI_ENV_FILE", raising=False)
    studio = Studio.open(project=tmp_path, data_path=data, use_process_env=False, start_workers=False)
    yield server.create_app(studio)
    studio.close()


@pytest.fixture
def client(app):
    with TestClient(app, follow_redirects=False) as c:
        r = c.get(f"/?tmi_bootstrap={app.state.bootstrap_token}")  # session cookie from GET /
        assert r.status_code == 303 and "tmi_local_session" in r.headers["set-cookie"]
        yield c


def test_requires_session(app):
    with TestClient(app) as c:
        assert c.get("/api/documents/deliverables").status_code == 401
        assert c.post("/api/documents/create", json={}).status_code == 401


def test_upload_analyze_create_list_download(client, tmp_path):
    csv_bytes = "name,qty\nmint,3\nlime,5\n".encode()
    up = client.post("/api/documents/upload", files={"file": ("../../stock list.csv", csv_bytes, "text/csv")})
    assert up.status_code == 200, up.text
    body = up.json()
    assert body["name"] == "stock list.csv" and body["analysis"]["tables_preview"][0]["rows"][1] == ["mint", "3"]
    full = client.post("/api/documents/analyze", json={"upload_id": body["upload_id"], "full": True}).json()
    assert full["tables"][0]["rows"][2] == ["lime", "5"]

    spec = {"title": "Stock", "blocks": [{"type": "paragraph", "text": TELUGU},
                                         {"type": "table", "rows": [["name", "qty"], ["mint", "3"]]}]}
    made = client.post("/api/documents/create", json={"format": "pdf", "name": "stock", "spec": spec})
    assert made.status_code == 200, made.text
    rec = made.json()
    assert rec["validation"]["ok"] and "path" not in rec and rec["validation"]["telugu"]
    listed = client.get("/api/documents/deliverables").json()["deliverables"]
    assert [d["id"] for d in listed] == [rec["id"]] and "path" not in listed[0]
    dl = client.get(rec["download_url"])
    assert dl.status_code == 200 and dl.content.startswith(b"%PDF")

    conv = client.post("/api/documents/convert", json={"source": {"upload_id": body["upload_id"]}, "to": "xlsx"})
    assert conv.status_code == 200 and conv.json()["format"] == "xlsx"
    cmp = client.post("/api/documents/compare", json={"a": body["upload_id"], "b": {"deliverable_id": conv.json()["id"]}})
    assert cmp.status_code == 200 and cmp.json()["tables"][0]["identical"]


def test_download_and_analyze_are_path_validated(client, tmp_path):
    for bad in ("..__v1__pdf", "x__v1__pdf", "%2e%2e%2fsecret__v1__pdf"):
        assert client.get(f"/api/documents/deliverables/{bad}/download").status_code == 404
    outside = tmp_path / "outside.txt"
    outside.write_text("nope", encoding="utf-8")
    r = client.post("/api/documents/analyze", json={"path": str(outside)})
    assert r.status_code == 400 and "outside" in r.json()["detail"]
    assert client.post("/api/documents/analyze", json={"upload_id": "zzzz"}).status_code == 400


def test_oversized_upload_rejected(client, monkeypatch):
    monkeypatch.setattr(routes_documents, "MAX_READ_BYTES", 1000)
    r = client.post("/api/documents/upload", files={"file": ("big.txt", b"x" * 5000, "text/plain")})
    assert r.status_code == 413
    from tmi.documents.common import uploads_root
    assert not any(uploads_root({"settings": client.app.state.studio.settings}).iterdir())
