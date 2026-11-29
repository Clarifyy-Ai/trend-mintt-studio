from fastapi import FastAPI
from fastapi.testclient import TestClient

from tmi.memory import MemoryStore, create_router, redact_secrets


def _store(tmp_path, **kw):
    return MemoryStore(tmp_path / "mem", **kw)


def test_redacts_secrets_before_storing(tmp_path):
    s = _store(tmp_path)
    f = s.add_fact("my openai key is sk-proj-ABCDEFGH12345678 and password: hunter22")
    assert "sk-proj" not in f["text"] and "hunter22" not in f["text"]
    raw = (tmp_path / "mem" / "memory_v2.db").read_bytes()
    assert b"ABCDEFGH12345678" not in raw and b"hunter22" not in raw
    m = s.log_message("c1", "user", "token=ghp_abcdefghijklmnop1234")
    assert "ghp_" not in m["text"]
    assert "AKIA" not in redact_secrets("AKIAABCDEFGHIJKLMNOP")


def test_facts_dedupe_pin_edit_delete_and_recall(tmp_path):
    s = _store(tmp_path)
    a = s.add_fact("User prefers Telugu narration", "preference", source="msg1")
    b = s.add_fact("user prefers telugu narration!", "preference", source="msg2")
    assert a["id"] == b["id"] and b["source"] == "msg2"
    s.add_fact("Channel brand is Trend Mintt", "project")
    s.update_fact(a["id"], pinned=True)
    hits = s.recall("telugu narration")
    assert hits and hits[0]["id"] == a["id"] and hits[0]["pinned"]
    s.update_fact(a["id"], text="User prefers English narration")
    assert s.recall("english")[0]["id"] == a["id"]
    assert s.delete_fact(a["id"]) and not s.recall("english")
    assert len(s.list_facts()) == 1


def test_no_row_cap_and_legacy_import(tmp_path):
    s = _store(tmp_path)
    assert s.import_legacy({"text": f"fact number {i}"} for i in range(600)) == 600
    assert len(s.list_facts(limit=1000)) == 600


def test_disabled_memory_stores_nothing(tmp_path):
    s = _store(tmp_path)
    s.set_enabled(False)
    assert s.add_fact("something") is None
    assert s.extract_and_store("remember that I like tea") == []
    assert s.context_block("tea") == ""


def test_injected_extractor_summarizer_embedder(tmp_path):
    calls = []
    s = _store(tmp_path, extractor=lambda t: calls.append(t) or [{"text": "Likes filter coffee", "category": "preference"}],
               summarizer=lambda items: f"SUMMARY {len(items)}",
               embedder=lambda t: [1.0, 0.0] if "coffee" in t.lower() else [0.0, 1.0])
    out = s.extract_and_store("blah api_key=sk-test-1234567890abcdef", source="run9")
    assert out[0]["source"] == "run9" and "sk-test" not in calls[0]
    assert s.recall("coffee drinks")[0]["text"] == "Likes filter coffee"
    s.journal_add("Rendered episode 7", day="2026-11-25")
    s.journal_add("Uploaded shorts", day="2026-11-25")
    assert s.summarize_day("2026-11-25")["summary"] == "SUMMARY 2"


def test_default_mock_extractor_uses_remember_phrases(tmp_path):
    s = _store(tmp_path)
    out = s.extract_and_store("Remember that my channel uploads on Fridays.")
    assert out and "Fridays" in out[0]["text"]


def test_profile_workstreams_transcripts(tmp_path):
    s = _store(tmp_path)
    s.set_profile("timezone", "Asia/Kolkata")
    s.set_profile("name", "Owner")
    assert s.get_profile()["timezone"] == "Asia/Kolkata"
    ws = s.create_workstream("Episode 7 Konark")
    ws = s.update_workstream(ws["id"], add_decision="Use 16:9", next_steps=["script", "voice"], link=("task", "t1"))
    assert ws["decisions"][0]["text"] == "Use 16:9" and ws["links"] == {"task": ["t1"]}
    s.log_message("c1", "user", "Konark temple documentary draft")
    s.log_message("c2", "user", "unrelated")
    assert [m["conversation_id"] for m in s.search_transcripts("konark")] == ["c1"]
    assert "timezone" in s.context_block("anything")
    assert s.export()["workstreams"][0]["title"] == "Episode 7 Konark"


def test_router(tmp_path):
    s = _store(tmp_path)
    app = FastAPI()
    app.include_router(create_router(lambda: s))
    c = TestClient(app)
    f = c.post("/memory/facts", json={"text": "Likes masala dosa"}).json()
    assert c.get("/memory/recall", params={"q": "dosa"}).json()[0]["id"] == f["id"]
    assert c.patch(f"/memory/facts/{f['id']}", json={"pinned": True}).json()["pinned"]
    assert c.put("/memory/profile", json={"key": "language", "value": "te"}).status_code == 200
    w = c.post("/memory/workstreams", json={"title": "TMI refactor"}).json()
    assert c.patch(f"/memory/workstreams/{w['id']}", json={"link_kind": "chat", "link_id": "c9"}).json()["links"]["chat"] == ["c9"]
    c.patch("/memory/settings", json={"enabled": False})
    assert c.post("/memory/facts", json={"text": "x y z"}).status_code == 409
    assert c.delete(f"/memory/facts/{f['id']}").status_code == 200
    assert c.delete("/memory/facts/nope").status_code == 404
