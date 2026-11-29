import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tmi.skills import SkillError, SkillRegistry, create_router, parse_skill_md


def _reg(tmp_path, **kw):
    builtin = tmp_path / "builtin"
    (builtin / "documentary").mkdir(parents=True)
    (builtin / "documentary" / "SKILL.md").write_text(
        "---\nname: documentary\ndescription: Telugu documentary pack\ntriggers: [documentary, episode]\nversion: 1\n---\n\n# Steps\nDo it.\n",
        encoding="utf-8")
    return SkillRegistry(tmp_path / "skills", builtin_dir=builtin, **kw)


def test_parse_front_matter():
    meta, body = parse_skill_md("---\nname: x\ndescription: \"d\"\ntools:\n  - web.search\n  - box.run\n---\nBody")
    assert meta == {"name": "x", "description": "d", "tools": ["web.search", "box.run"]} and body == "Body"


def test_index_only_names_and_load_on_demand(tmp_path):
    r = _reg(tmp_path)
    assert r.index() == [{"name": "documentary", "description": "Telugu documentary pack"}]
    assert "Do it." in r.load("documentary")["body"]
    assert r.match("make a new episode") == ["documentary"]
    with pytest.raises(SkillError):
        r.load("missing")


def test_propose_review_approve_version_rollback(tmp_path):
    r = _reg(tmp_path)
    d = r.propose("weekly-report", "Make the weekly report", "1. gather\n2. write", {"helpers/run.py": "print(1)"},
                  triggers=["weekly report"])
    assert d["status"] == "pending_review" and not d["is_update"]
    assert "weekly-report" not in [s["name"] for s in r.list()]  # not active until approved
    s = r.approve("weekly-report")
    assert s["meta"]["version"] == 1 and s["helpers"] == ["helpers/run.py"]
    r.propose("weekly-report", "Make the weekly report v2", "1. gather\n2. write\n3. send draft")
    assert r.get_draft("weekly-report")["is_update"]
    assert r.approve("weekly-report", edits={"body": "edited body"})["body"] == "edited body"
    assert [h["version"] for h in r.versions("weekly-report")] == [1, 2]
    assert r.rollback("weekly-report", 1)["body"].startswith("1. gather")
    assert r.delete("weekly-report") and not r.delete("documentary")  # built-ins can't be deleted


def test_reject_and_validation_and_secret_redaction(tmp_path):
    r = _reg(tmp_path)
    with pytest.raises(SkillError):
        r.propose("Bad Name", "d", "b")
    with pytest.raises(SkillError):
        r.propose("ok", "d", "b", {"../escape.py": "x"})
    d = r.propose("ok", "d", "use key sk-ABCDEFGHIJKLMNOP")
    assert "sk-ABCD" not in d["body"]
    assert r.reject("ok") and r.list_drafts() == []


def test_enable_per_bot(tmp_path):
    r = _reg(tmp_path)
    r.set_enabled("documentary", False, bot="helper-bot")
    assert r.index(bot="helper-bot") == [] and r.index(bot="other") != []
    r.set_enabled("documentary", False)
    assert r.index() == []


def test_quality_loop_flags_after_three_failures(tmp_path):
    outcomes = iter([False, False, True, False, False, False])
    r = _reg(tmp_path, runner=lambda skill, inputs: {"ok": next(outcomes)})
    for _ in range(5):
        r.run("documentary")
    assert not r.list()[0]["flagged"]
    r.run("documentary")
    assert r.list()[0]["flagged"]


def test_helpers_only_run_in_box(tmp_path):
    r = _reg(tmp_path)
    r.install("tool-skill", "has helper", "body", {"run.sh": "echo hi"})
    with pytest.raises(SkillError, match="box"):
        r.run_helper("tool-skill", "run.sh")
    seen = []
    r2 = SkillRegistry(tmp_path / "skills", box_executor=lambda n, p, a: seen.append((n, p.name)) or {"ok": True})
    assert r2.run_helper("tool-skill", "run.sh") == {"ok": True} and seen == [("tool-skill", "run.sh")]


def test_mock_runner_default(tmp_path):
    assert "[mock]" in _reg(tmp_path).run("documentary", {"topic": "Konark"})["output"]


def test_router(tmp_path):
    r = _reg(tmp_path)
    app = FastAPI()
    app.include_router(create_router(lambda: r))
    c = TestClient(app)
    assert c.post("/skills/drafts", json={"name": "s1", "description": "d", "body": "b"}).status_code == 200
    assert c.get("/skills/drafts").json()[0]["name"] == "s1"
    assert c.post("/skills/drafts/s1/approve").json()["name"] == "s1"
    assert {s["name"] for s in c.get("/skills").json()} == {"documentary", "s1"}
    assert c.patch("/skills/s1/enabled", json={"enabled": False}).json()["enabled"] is False
    assert c.post("/skills/s1/run", json={"inputs": {}}).json()["ok"]
    assert c.get("/skills/nope").status_code == 400
