"""Built-in skills (skills/*.md), the full SKILL.md schema, versioned edits, import/export,
dry-run tests, usage history and saving an approved workflow as a draft skill."""

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tmi.skills import SCHEMA_FIELDS, SkillError, SkillRegistry, create_router, parse_skill_md, validate_skill

BUILTIN = Path(__file__).resolve().parents[1] / "skills"
EXPECTED = {"website-audit", "repository-audit", "bug-fixing", "youtube-publishing", "documentary-production",
            "market-research", "competitor-analysis", "seo-audit", "pdf-analysis", "financial-spreadsheet-analysis",
            "presentation-creation", "email-drafting", "database-diagnostics", "automated-qa", "report-generation"}

NEW_SKILL = """---
name: weekly-digest
description: Summarize the week's notes
version: 1
inputs:
  - folder (folder, required) — Notes folder
  - tone (string) — Optional tone
tools: [memory_search]
permissions: [read_files]
steps:
  - Read the notes
  - Write the digest
validation:
  - Mentions every project
output_format: Markdown bullets
failure_recovery:
  - Ask for the folder if it is missing
examples:
  - Digest my notes folder
---

# Weekly digest

Keep it short.
"""


def reg(tmp_path, **kw):
    return SkillRegistry(tmp_path / "skills", builtin_dir=BUILTIN, **kw)


def test_fifteen_builtins_parse_and_validate_strictly():
    files = sorted(BUILTIN.glob("*/SKILL.md"))
    assert {f.parent.name for f in files} == EXPECTED
    for f in files:
        text = f.read_text(encoding="utf-8")
        meta, body = parse_skill_md(text)
        assert meta["name"] == f.parent.name
        assert validate_skill(meta, body, strict=True) == [], f
        assert all(meta.get(k) for k in SCHEMA_FIELDS)
        simple, _ = parse_skill_md(text, simple=True)  # identical without PyYAML
        assert {**simple, "version": int(simple["version"])} == meta, f


def test_safety_rules_in_sensitive_builtins(tmp_path):
    r = reg(tmp_path)
    yt = r.plan("youtube-publishing", {"video_path": "v.mp4", "title": "t"})
    assert yt["approval_required"] and "youtube_upload" in yt["approval_permissions"]
    assert any(s["needs_approval"] and "private" in s["text"].lower() for s in yt["steps"])
    assert "private" in r.load("youtube-publishing")["body"].lower()
    email = r.load("email-drafting")
    assert "email_send" not in email["permissions"] and "never sends" in email["description"].lower()
    doc = r.plan("documentary-production", {"topic": "Konark"})
    assert doc["approval_required"] and "paid" in doc["cost"]
    assert r.plan("market-research", {"market": "snacks"})["cost"].startswith("free")


def test_parse_validate_errors():
    assert "description is required" in validate_skill({"name": "x"}, "", strict=False)
    errs = validate_skill({"name": "Bad Name", "description": "d", "permissions": ["root"],
                           "inputs": ["a (weird)", "a"], "version": "v2"}, "b", strict=False)
    assert any("name must" in e for e in errs) and any("unknown permissions" in e for e in errs)
    assert any("duplicate input" in e for e in errs) and any("version" in e for e in errs)
    strict = validate_skill({"name": "ok", "description": "d"}, "", strict=True)
    assert any(e.startswith("steps") for e in strict) and any(e.startswith("body") for e in strict)


def test_dry_run_plan_executes_nothing(tmp_path):
    ran = []
    r = reg(tmp_path, runner=lambda s, i: ran.append(s) or {"ok": True})
    p = r.plan("website-audit", {})
    assert p["dry_run"] and not p["would_execute"] and p["missing_inputs"] == ["url"] and not p["ok"]
    assert r.plan("website-audit", {"url": "https://example.com"})["ok"] and ran == []
    assert r.usage("website-audit")[0]["source"] == "test"
    with pytest.raises(SkillError, match="missing required inputs"):
        r.run("website-audit", {})


def test_edit_versions_builtin_override_and_rollback(tmp_path):
    r = reg(tmp_path)
    assert r.load("seo-audit")["source"] == "builtin" and r.load("seo-audit")["version"] == 1
    v2 = r.edit("seo-audit", description="SEO audit v2")
    assert v2["version"] == 2 and v2["source"] == "user" and v2["overrides_builtin"]
    assert r.get_version("seo-audit", 2)["meta"]["steps"] == r.load("seo-audit")["meta"]["steps"]
    md = r.export_md("seo-audit").replace("SEO audit v2", "SEO audit v3")
    v3 = r.edit("seo-audit", markdown=md)
    assert v3["version"] == 3 and v3["description"] == "SEO audit v3"
    assert v3["meta"]["permissions"] == ["network", "browser"]  # full schema kept across versions
    assert [h["version"] for h in r.versions("seo-audit")] == [2, 3]
    assert r.rollback("seo-audit", 2)["description"] == "SEO audit v2"
    with pytest.raises(SkillError):
        r.edit("seo-audit", markdown=md.replace("name: seo-audit", "name: other"))
    assert r.delete("seo-audit") and r.load("seo-audit")["source"] == "builtin"  # override removed


def test_import_export_roundtrip(tmp_path):
    r = reg(tmp_path)
    draft = r.import_md(NEW_SKILL)
    assert draft["status"] == "pending_review" and draft["problems"] == []
    assert "weekly-digest" not in {s["name"] for s in r.list()}
    s = r.approve("weekly-digest")
    assert s["version"] == 1 and s["spec"]["inputs"][0] == {"name": "folder", "type": "folder", "required": True,
                                                              "description": "Notes folder"}
    exported = r.export_md("weekly-digest")
    other = SkillRegistry(tmp_path / "other")
    imported = other.import_md(exported, install=True)
    assert imported["meta"]["steps"] == s["meta"]["steps"] and imported["body"] == s["body"]
    with pytest.raises(SkillError):
        r.import_md("---\nname: x\n---\nbody")  # no description
    assert r.validate_md(NEW_SKILL, strict=True)["ok"]


def test_usage_history_and_save_workflow_as_draft(tmp_path):
    outcomes = iter([True, False])
    r = reg(tmp_path, runner=lambda s, i: {"ok": next(outcomes)})
    r.run("pdf-analysis", {"file": "a.pdf"})
    r.run("pdf-analysis", {"file": "b.pdf"}, source="routine")
    use = r.usage("pdf-analysis")
    assert [u["ok"] for u in use] == [False, True] and use[0]["source"] == "routine"
    steps = [{"tool": "web_search", "args": {"q": "x"}}, "Write the summary",
             {"tool": "email_send", "text": "Send it", "irreversible": True}]
    with pytest.raises(SkillError):
        r.from_workflow("wf", "d", steps, approved=False, success=True)
    with pytest.raises(SkillError):
        r.from_workflow("wf", "d", steps, approved=True, success=False)
    d = r.from_workflow("wf", "From a run", steps, approved=True, success=True, source_run="run42")
    assert d["status"] == "pending_review" and d["meta"]["tools"] == ["email_send", "web_search"]
    assert d["meta"]["steps"][2]["approval"] is True and "wf" not in {s["name"] for s in r.list()}


def test_skills_manager_api(tmp_path):
    r = reg(tmp_path)
    app = FastAPI()
    app.include_router(create_router(lambda: r))
    c = TestClient(app)
    assert len(c.get("/skills").json()) == 15
    assert c.post("/skills", json={"markdown": NEW_SKILL}).json()["version"] == 1
    assert c.post("/skills/validate", json={"markdown": "---\nname: Bad\n---\n"}).json()["ok"] is False
    ex = c.get("/skills/weekly-digest/export")
    assert ex.status_code == 200 and ex.headers["content-type"].startswith("text/markdown") and "weekly-digest" in ex.text
    assert c.put("/skills/weekly-digest", json={"description": "v2"}).json()["version"] == 2
    assert c.patch("/skills/weekly-digest/enabled", json={"enabled": False}).json()["enabled"] is False
    assert c.post("/skills/weekly-digest/test", json={"inputs": {}}).json()["missing_inputs"] == ["folder"]
    assert c.post("/skills/weekly-digest/execute", json={"inputs": {"folder": "n"}}).json()["ok"]
    assert c.get("/skills/weekly-digest/usage").json()[0]["source"] == "manual"
    assert c.post("/skills/import", json={"markdown": NEW_SKILL.replace("weekly-digest", "dig2")}).json()["status"] == "pending_review"
    wf = c.post("/skills/from-workflow", json={"name": "wf1", "description": "d", "steps": ["a"],
                                               "approved": True, "success": True}).json()
    assert wf["status"] == "pending_review"
    assert c.get("/skills/weekly-digest/versions/1").json()["version"] == 1
