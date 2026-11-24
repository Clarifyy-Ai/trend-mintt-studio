import pytest

from tmi import memory_store as ms
from tmi.memory_store import MemoryError, MemoryStore, extract_candidates


@pytest.fixture
def store(tmp_path):
    s = MemoryStore(tmp_path / "memory.db")
    yield s
    s.close()


def test_crud(store):
    m = store.add("User prefers Telugu captions", "preference", source_conversation="c1")
    assert m["id"] and m["category"] == "preference" and not m["duplicate"]
    assert store.get(m["id"])["source_conversation"] == "c1"
    up = store.update(m["id"], text="User prefers bold Telugu captions", pinned=True)
    assert up["pinned"] and "bold" in up["text"]
    assert [x["id"] for x in store.list("bold")] == [m["id"]]
    assert store.list(category="fact") == []
    assert store.delete(m["id"]) and not store.delete(m["id"])
    assert store.count() == 0
    with pytest.raises(MemoryError):
        store.add("x", "nonsense")


def test_search_ranking(store):
    store.add("The channel posts cricket news daily", "project")
    store.add("Cricket cricket highlights are the main cricket format", "project")
    store.add("User likes dark mode", "preference")
    res = store.search("cricket highlights")
    assert res and "highlights" in res[0]["text"]
    assert all("dark" not in r["text"] for r in res)
    assert store.search("the a is") == []
    # fts updated on edit
    mid = store.list("dark")[0]["id"]
    store.update(mid, text="User likes light mode")
    assert store.search("light")[0]["id"] == mid and store.search("dark") == []


def test_like_fallback(store):
    store.fts = False
    store.add("Favourite editor is VS Code", "preference")
    assert store.search("editor")[0]["text"].startswith("Favourite")


@pytest.mark.parametrize("text", [
    "my api key is sk-proj-abcdefghijklmnop",
    "AIzaSyA1234567890abcdef",
    "my password is hunter22",
    "the OTP is 482913",
    "card 4111 1111 1111 1111",
    "Bearer abcdefghijklmnopqrstu",
])
def test_secrets_refused(store, text):
    with pytest.raises(MemoryError, match="secret"):
        store.add(text, "fact")
    assert store.count() == 0
    out = ms._handle_add({"memory_store": store}, {"text": text})
    assert out["ok"] is False and out["reason"]


def test_dedupe(store):
    a = store.add("User prefers  short videos!", "preference")
    b = store.add("user prefers short videos", "preference")
    assert b["duplicate"] and b["id"] == a["id"] and store.count() == 1
    c = store.add("Another thing", "fact")
    with pytest.raises(MemoryError, match="duplicate"):
        store.update(c["id"], text="User prefers short videos.")


def test_cap(tmp_path):
    s = MemoryStore(tmp_path / "m.db", max_memories=5)
    for i in range(5):
        s.add(f"fact number {i} alpha", "fact")
    with pytest.raises(MemoryError, match="full"):
        s.add("one too many", "fact")
    assert ms.MAX_MEMORIES == 500
    s.close()


def test_context_block(store):
    assert store.context_block("anything") == ""
    for i in range(40):
        store.add(f"Project video topic {i} about cricket and long descriptive filler text here", "project")
    store.add("User's name is Ravi", "person", pinned=True)
    block = store.context_block("cricket video", max_chars=300)
    assert len(block) <= 300 and block.count("\n- ") >= 2
    assert "Ravi" in block  # pinned always included
    assert len(store.context_block("cricket")) <= 800


def test_extract_candidates():
    c = extract_candidates("Hi! Remember that my channel uploads at 6pm. My name is Ravi. I prefer short intros.")
    texts = [x["text"] for x in c]
    assert "my channel uploads at 6pm" in texts
    assert {"text": "User's name is Ravi", "category": "person"} in c
    assert {"text": "User prefers short intros", "category": "preference"} in c
    assert extract_candidates("What's the weather?") == []
    assert extract_candidates("remember that my password is abc12345") == []


def test_extract_telugu():
    c = extract_candidates("నా ఛానల్ పేరు ట్రెండ్ మింట్ అని గుర్తుంచుకో")
    assert c and "ట్రెండ్ మింట్" in c[0]["text"]
    c2 = extract_candidates("గుర్తుంచుకో: నేను ఉదయం వీడియోలు చేస్తాను")
    assert c2 and c2[0]["text"].startswith("నేను")


def test_tools(store):
    names = {t["name"] for t in ms.TOOLS}
    assert names == {"memory_add", "memory_search", "memory_list", "memory_delete"}
    h = {t["name"]: t["handler"] for t in ms.TOOLS}
    ctx = {"memory_store": store}
    added = h["memory_add"](ctx, {"text": "Uses Kling for video", "category": "fact"})
    assert added["ok"]
    assert h["memory_search"](ctx, {"query": "kling"})["results"]
    assert h["memory_list"](ctx, {})["count"] == 1
    assert h["memory_delete"](ctx, {"id": added["memory"]["id"]})["ok"]


def test_recall_questions_are_not_saved():
    from tmi.memory_store import extract_candidates

    assert extract_candidates("What do you remember about my channel?") == []
    assert extract_candidates("Do you remember my name") == []
    assert extract_candidates("నా ఛానెల్ గురించి ఏమి గుర్తుంది?") == []
    assert extract_candidates("Remember that my channel is Trend Mintt.") == [
        {"text": "my channel is Trend Mintt", "category": "project"}]
