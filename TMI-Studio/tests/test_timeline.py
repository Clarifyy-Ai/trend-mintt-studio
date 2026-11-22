import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from tmi.config import Settings
from tmi.db import Database
from tmi.timeline import CanvasItem, TimelineClip, TimelineProject, apply_timeline_draft


def test_timeline_edits_persist_and_reject_out_of_frame_canvas(tmp_path: Path):
    for name in ("a.png", "b.png"):
        Image.new("RGB", (100, 100)).save(tmp_path / name)
    clips = [TimelineClip("s1", "a.png", 5, "src", "lic", "PUBLIC_DOMAIN_ASSET"),
             TimelineClip("s2", "b.png", 6, "src", "lic", "PUBLIC_DOMAIN_ASSET")]
    project = TimelineProject("EP002", "9:16", clips)
    project.move_clip("s2", 0)
    project.trim_clip("s1", 7)
    project.add_overlay(CanvasItem("label", "text", 70, 300, 600, 130, 0, 4, text="తెలుగు"))
    saved = tmp_path / "timeline.json"
    project.save(saved, tmp_path)
    loaded = TimelineProject.load(saved, tmp_path)
    assert [clip.scene_id for clip in loaded.clips] == ["s2", "s1"]
    assert loaded.duration_s == 13 and loaded.revision == 3
    with pytest.raises(ValueError, match="beyond frame"):
        loaded.add_overlay(CanvasItem("bad", "text", 1000, 100, 200, 100, 0, 2, text="X"))


def test_timeline_rejects_external_asset(tmp_path: Path):
    outside = tmp_path.parent / "outside.png"
    Image.new("RGB", (20, 20)).save(outside)
    project = TimelineProject("EP002", "16:9", [TimelineClip("s1", "../outside.png", 5, "src", "lic", "PUBLIC_DOMAIN_ASSET")])
    with pytest.raises(ValueError, match="inside the episode"):
        project.validate(tmp_path)


def _reviewed_timeline(tmp_path: Path):
    root = tmp_path / "data" / "episodes" / "ep002"
    root.mkdir(parents=True)
    Image.new("RGB", (20, 20)).save(root / "still.png")
    scenes = [{"scene_id": f"s{i:03d}", "duration_s": 5.0, "start_s": (i - 1) * 5.0,
               "visual_class": "PUBLIC_DOMAIN_ASSET"} for i in range(1, 121)]
    shots = [{"scene_id": row["scene_id"], "image": "still.png", "source_id": "src",
              "licence_id": "lic", "licence": "Public domain", "asset_type": "PUBLIC_DOMAIN_ASSET"}
             for row in scenes]
    (root / "owner_input.json").write_text(json.dumps({"scenes": scenes}), encoding="utf-8")
    (root / "production_manifest.json").write_text(json.dumps({"shots": shots}), encoding="utf-8")
    clips = [TimelineClip(row["scene_id"], "still.png", 5.0, "src", "lic", "PUBLIC_DOMAIN_ASSET") for row in scenes]
    project = TimelineProject("ep002", "16:9", clips)
    project.move_clip("s120", 0)
    project.trim_clip("s001", 4.5)
    project.trim_clip("s002", 5.5)
    project.save(root / "timeline_draft.json", root)
    db = Database(tmp_path / "studio.db")
    grant = db.request_approval(kind="content", episode_id="ep002", stage="render", status="granted")
    ctx = SimpleNamespace(settings=Settings(tmp_path, tmp_path / "data"), db=db)
    return root, ctx, grant


def test_applied_timeline_changes_render_input_order_and_duration(tmp_path: Path):
    root, ctx, grant = _reviewed_timeline(tmp_path)
    report = apply_timeline_draft(ctx, "ep002")
    owner = json.loads((root / "owner_input.json").read_text(encoding="utf-8"))
    manifest = json.loads((root / "production_manifest.json").read_text(encoding="utf-8"))
    assert report["duration_s"] == 600
    assert owner["scenes"][0]["scene_id"] == manifest["shots"][0]["scene_id"] == "s120"
    assert owner["scenes"][1]["duration_s"] == manifest["shots"][1]["duration_s"] == 4.5
    assert owner["scenes"][2]["duration_s"] == manifest["shots"][2]["duration_s"] == 5.5
    assert owner["scenes"][3]["start_s"] == 15.0
    assert ctx.db.get_approval(grant["id"])["status"] == "superseded"
    ctx.db.close()


def test_apply_rejects_attribution_change_without_writing(tmp_path: Path):
    root, ctx, grant = _reviewed_timeline(tmp_path)
    draft = json.loads((root / "timeline_draft.json").read_text(encoding="utf-8"))
    draft["clips"][0]["source_id"] = "invented"
    (root / "timeline_draft.json").write_text(json.dumps(draft), encoding="utf-8")
    before_owner = (root / "owner_input.json").read_bytes()
    before_manifest = (root / "production_manifest.json").read_bytes()
    with pytest.raises(ValueError, match="attribution differs"):
        apply_timeline_draft(ctx, "ep002")
    assert (root / "owner_input.json").read_bytes() == before_owner
    assert (root / "production_manifest.json").read_bytes() == before_manifest
    assert ctx.db.get_approval(grant["id"])["status"] == "granted"
    ctx.db.close()


def test_apply_restores_both_inputs_if_second_replace_fails(tmp_path: Path, monkeypatch):
    import tmi.timeline as timeline

    root, ctx, grant = _reviewed_timeline(tmp_path)
    original_owner = (root / "owner_input.json").read_bytes()
    original_manifest = (root / "production_manifest.json").read_bytes()
    real_replace = timeline.os.replace
    failed = False

    def fail_once(source, target):
        nonlocal failed
        if Path(target).name == "production_manifest.json" and not failed:
            failed = True
            raise OSError("simulated write failure")
        return real_replace(source, target)

    monkeypatch.setattr(timeline.os, "replace", fail_once)
    with pytest.raises(OSError, match="simulated write failure"):
        apply_timeline_draft(ctx, "ep002")
    assert (root / "owner_input.json").read_bytes() == original_owner
    assert (root / "production_manifest.json").read_bytes() == original_manifest
    assert ctx.db.get_approval(grant["id"])["status"] == "granted"
    ctx.db.close()
