"""Registered outputs must exist, survive versioning, and satisfy contracts."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from tmi.output_manager import list_outputs, register_output, validate_output_contract


def _context(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    return SimpleNamespace(settings=SimpleNamespace(data_dir=data))


def test_report_versions_and_contract_detects_tampering(tmp_path):
    ctx = _context(tmp_path)
    source = ctx.settings.data_dir / "inspection.json"
    source.write_text(json.dumps({"file": "sample", "checks": [{"status": "PASS"}]}), encoding="utf-8")
    first = register_output(ctx, task_id="task-1", project_id="project-1", source=source,
                            logical_name="inspection_report", kind="report",
                            tool="local-inspector", source_input_ids=["input-1"])
    assert first["validation_status"] == "PASS"
    assert first["source_input_ids"] == ["input-1"]
    assert first["version"] == 1
    contract = [{"name": "inspection_report", "kind": "report", "required": True}]
    assert validate_output_contract(ctx, "task-1", "project-1", contract)["ready"]
    source.write_text(json.dumps({"file": "new", "checks": [{"status": "PASS"}]}), encoding="utf-8")
    second = register_output(ctx, task_id="task-1", project_id="project-1", source=source,
                             logical_name="inspection_report", kind="report")
    assert second["version"] == 2
    assert len(list_outputs(ctx, "project-1", "task-1")) == 2
    Path(second["path"]).write_text("tampered", encoding="utf-8")
    result = validate_output_contract(ctx, "task-1", "project-1", contract)
    assert result["status"] == "FAIL"
    assert result["checks"][0]["code"] == "OUTPUT_INVALID"
    assert Path(first["path"]).is_file()


def test_optional_missing_is_skipped_and_mandatory_missing_fails(tmp_path):
    ctx = _context(tmp_path)
    optional = validate_output_contract(ctx, "task-1", "project-1",
                                        [{"name": "preview", "kind": "image", "required": False}])
    assert optional["ready"]
    assert optional["checks"][0]["status"] == "SKIPPED"
    required = validate_output_contract(ctx, "task-1", "project-1",
                                        [{"name": "final_video", "kind": "video", "required": True}])
    assert not required["ready"]
    assert required["checks"][0]["status"] == "FAIL"


def test_invalid_or_external_artifacts_cannot_be_registered(tmp_path):
    ctx = _context(tmp_path)
    invalid = ctx.settings.data_dir / "bad.json"
    invalid.write_text("{bad", encoding="utf-8")
    with pytest.raises(ValueError, match="JSON"):
        register_output(ctx, task_id="task-1", project_id="project-1", source=invalid,
                        logical_name="inspection_report", kind="report")
    external = tmp_path / "outside.json"
    external.write_text('{"ok": true}', encoding="utf-8")
    with pytest.raises(ValueError, match="inside"):
        register_output(ctx, task_id="task-1", project_id="project-1", source=external,
                        logical_name="inspection_report", kind="report")
    assert list_outputs(ctx, "project-1") == []


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg required")
def test_video_output_requires_full_decode_and_expected_shape(tmp_path):
    ctx = _context(tmp_path)
    source = ctx.settings.data_dir / "clip.mp4"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                    "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=10",
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
                    "-t", "1", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                    str(source)], check=True)
    with pytest.raises(ValueError, match="Video QC"):
        register_output(ctx, task_id="task-1", project_id="project-1", source=source,
                        logical_name="final_video", kind="video", expected={"expected_width": 1920})
    record = register_output(ctx, task_id="task-1", project_id="project-1", source=source,
                             logical_name="final_video", kind="video",
                             expected={"expected_width": 320, "expected_height": 180})
    assert record["validation"]["video_qc"]["decode_checked"] is True
    assert record["validation"]["video_qc"]["passed"] is True
    gated = validate_output_contract(ctx, "task-1", "project-1",
                                     [{"name": "final_video", "kind": "video", "require_qc": True}])
    assert gated["checks"][0]["code"] == "QC_NOT_APPROVED"
