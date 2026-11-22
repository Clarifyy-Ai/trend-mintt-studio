"""Local input intake must preserve originals and make unsupported work explicit."""

import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from tmi.input_manager import import_input, inspect_input, list_inputs, supported_extensions
from tmi.pipeline import create_episode
from tmi.studio import Studio


def _studio(tmp_path):
    return Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False)


def test_image_import_duplicate_and_project_isolation(tmp_path):
    source = tmp_path / "original.png"
    Image.new("RGBA", (64, 48), (3, 9, 12, 200)).save(source)
    original = source.read_bytes()
    studio = _studio(tmp_path)
    try:
        create_episode(studio, "ep-one", "First")
        create_episode(studio, "ep-two", "Second")
        first = import_input(studio, source, "ep-one")
        second = import_input(studio, source, "ep-two")
        assert first["id"] != second["id"]
        assert first["path"] == second["path"]
        assert second["duplicate_of"] == first["id"]
        assert second["project_id"] == "ep-two"
        assert first["detected_type"] == "image"
        assert first["metadata"]["width"] == 64
        assert first["validation"]["status"] == "PASS"
        assert len(list_inputs(studio, "ep-one")) == 1
        assert source.read_bytes() == original
        with pytest.raises(ValueError, match="does not belong"):
            inspect_input(studio, first["id"], project_id="ep-two")
    finally:
        studio.close()


def test_unsupported_spoofed_and_unsafe_inputs_are_rejected(tmp_path):
    studio = _studio(tmp_path)
    try:
        pdf = tmp_path / "notes.pdf"
        pdf.write_bytes(b"%PDF-1.7\n")
        assert ".pdf" not in supported_extensions()
        with pytest.raises(ValueError, match="Unsupported"):
            import_input(studio, pdf)
        fake = tmp_path / "spoof.png"
        fake.write_bytes(b"not a PNG")
        with pytest.raises(ValueError, match="Image is corrupt"):
            import_input(studio, fake)
        with pytest.raises(ValueError, match="Invalid project ID"):
            import_input(studio, fake, "../../other")
        assert list_inputs(studio) == []
        assert not any((tmp_path / "data" / "input_center").glob("*.importing"))
    finally:
        studio.close()


def test_checksum_tampering_blocks_reinspection(tmp_path):
    source = tmp_path / "notes.md"
    source.write_text("Evidence is not verified yet.", encoding="utf-8")
    studio = _studio(tmp_path)
    try:
        row = import_input(studio, source)
        assert row["validation"]["status"] == "PASS"
        Path(row["path"]).write_text("changed", encoding="utf-8")
        checked = inspect_input(studio, row["id"])
        assert checked["validation"]["status"] == "FAIL"
        assert checked["processing_status"] == "invalid"
        assert source.read_text(encoding="utf-8") == "Evidence is not verified yet."
    finally:
        studio.close()


def test_zip_member_traversal_is_rejected(tmp_path):
    source = tmp_path / "unsafe.zip"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("../escape.txt", "bad")
    studio = _studio(tmp_path)
    try:
        with pytest.raises(ValueError, match="unsafe member"):
            import_input(studio, source)
        assert list_inputs(studio) == []
    finally:
        studio.close()


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg unavailable")
def test_video_import_warns_until_full_decode_succeeds(tmp_path):
    source = tmp_path / "sample.mp4"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                    "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=12", "-t", "1",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(source)], check=True)
    studio = _studio(tmp_path)
    try:
        row = import_input(studio, source)
        assert row["detected_type"] == "video"
        assert row["validation"]["status"] == "WARNING"
        checked = inspect_input(studio, row["id"], full_decode=True)
        assert checked["validation"]["status"] == "PASS"
        assert checked["metadata"]["full_decode_checked"] is True
    finally:
        studio.close()
