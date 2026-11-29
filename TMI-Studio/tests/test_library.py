import io

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tmi.library import Library, LibraryError, create_router


def _lib(tmp_path, **kw):
    return Library(tmp_path / "lib", **kw)


def _png():
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (800, 600), "red").save(buf, "PNG")
    return buf.getvalue()


def test_add_read_versions_checksums(tmp_path):
    lib = _lib(tmp_path)
    it = lib.add("notes.md", b"Konark sun temple script", folder="episodes/ep7", tags=["Script", "ep7"])
    assert it["folder"] == "/episodes/ep7" and it["tags"] == ["ep7", "script"] and it["mime"] == "text/markdown"
    assert lib.add_version(it["id"], b"Konark sun temple script")["version"] == 1  # identical: no new version
    v2 = lib.add_version(it["id"], b"Konark script v2", note="edit")
    assert v2["version"] == 2 and lib.read(it["id"]) == b"Konark script v2"
    assert lib.read(it["id"], version=1) == b"Konark sun temple script"
    assert [v["version"] for v in lib.versions(it["id"])] == [1, 2] and lib.verify(it["id"])
    blob = tmp_path / "lib" / "blobs" / v2["sha256"][:2] / v2["sha256"]
    blob.write_bytes(b"tampered")
    with pytest.raises(LibraryError, match="checksum"):
        lib.read(it["id"])
    assert not lib.verify(it["id"])


def test_search_tags_folders_visibility(tmp_path):
    lib = _lib(tmp_path)
    a = lib.add("a.txt", b"temple architecture notes", folder="/research", tags=["temple"])
    lib.add("b.txt", b"grocery list", folder="/home", visibility=["home-bot"])
    lib.add("c.bin", b"\x00\x01", folder="/research/raw")
    assert [i["id"] for i in lib.search("architecture")] == [a["id"]]
    assert lib.search("grocery", bot="work-bot") == [] and len(lib.search("grocery", bot="home-bot")) == 1
    assert len(lib.list(folder="/research")) == 1 and len(lib.list(folder="/research", recursive=True)) == 2
    assert [i["name"] for i in lib.list(tag="temple")] == ["a.txt"]
    assert lib.folders() == ["/home", "/research", "/research/raw"]
    lib.update(a["id"], name="renamed.txt", tags=["x"], folder="/archive")
    assert lib.search("renamed")[0]["folder"] == "/archive"


def test_secrets_not_indexed(tmp_path):
    lib = _lib(tmp_path)
    lib.add("env.txt", b"OPENAI=sk-ABCDEFGHIJKLMNOPQR")
    assert lib.search("ABCDEFGHIJKLMNOPQR") == []


def test_thumbnail_and_injected_previewer(tmp_path):
    lib = _lib(tmp_path)
    img = lib.add("pic.png", _png())
    from PIL import Image
    assert img["has_thumbnail"] and max(Image.open(io.BytesIO(lib.thumbnail(img["id"]))).size) <= 320
    lib2 = _lib(tmp_path / "2", previewer=lambda n, m, d: b"PNGDATA" if m.startswith("video/") else None)
    v = lib2.add("clip.mp4", b"fakevideo")
    assert lib2.thumbnail(v["id"]) == b"PNGDATA"


def test_bad_names_and_delete(tmp_path):
    added = []
    lib = _lib(tmp_path, on_added=added.append)
    with pytest.raises(LibraryError):
        lib.add("x.txt", b"", folder="../etc")
    it = lib.add("../../evil.txt", b"data")
    assert it["name"] == "evil.txt" and added[0]["id"] == it["id"]
    other = lib.add("same.txt", b"data")
    assert lib.delete(it["id"]) and lib.get(it["id"]) is None
    assert lib.delete(other["id"], purge=True)
    sha = other["sha256"]
    # first item (soft-deleted) still references the blob, so purge must keep it
    assert (tmp_path / "lib" / "blobs" / sha[:2] / sha).exists()


def test_router(tmp_path):
    lib = _lib(tmp_path)
    app = FastAPI()
    app.include_router(create_router(lambda: lib))
    c = TestClient(app)
    it = lib.add("doc.txt", b"hello library", tags=["t"])
    assert c.get("/library").json()[0]["id"] == it["id"]
    assert c.get(f"/library/{it['id']}/content").content == b"hello library"
    assert c.get("/library/search", params={"q": "hello"}).json()[0]["id"] == it["id"]
    assert c.patch(f"/library/{it['id']}", json={"tags": ["new"]}).json()["tags"] == ["new"]
    assert c.get(f"/library/{it['id']}/thumbnail").status_code == 404
    assert c.delete(f"/library/{it['id']}").status_code == 200
    assert c.get(f"/library/{it['id']}").status_code == 404
    try:
        import python_multipart  # noqa: F401
    except ImportError:
        try:
            import multipart  # noqa: F401
        except ImportError:
            return
    up = c.post("/library", files={"file": ("u.txt", b"uploaded text", "text/plain")}, data={"folder": "/in", "tags": "a,b"})
    assert up.status_code == 200 and up.json()["folder"] == "/in"
