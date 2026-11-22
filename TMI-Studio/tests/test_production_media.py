from pathlib import Path

import pytest
from PIL import Image

from tmi.errors import RenderError
from tmi.paths import brand_logo, font_bold, project_root
from tmi.production_media import ProductionInputs, ShortBeat, Shot, make_short_cover, render_approved_package
from tmi.media import SubtitleCue


def test_short_beats_refuse_misleading_or_out_of_range_context():
    with pytest.raises(RenderError):
        ShortBeat("hook", 0, 45, False).validate(630)
    with pytest.raises(RenderError):
        ShortBeat("hook", 620, 45, True).validate(630)
    with pytest.raises(RenderError, match="own visual sequence"):
        ShortBeat("hook", 100, 45, True).validate(630)


def test_missing_approved_script_blocks_before_media_work(tmp_path: Path):
    spec = ProductionInputs((), tmp_path / "missing.wav", "", "", (), (), "Test",
                            tmp_path / "missing-script.md", False)
    with pytest.raises(RenderError, match="Approved script"):
        spec.validate(tmp_path)


def test_asset_classification_and_rights_are_required(tmp_path: Path):
    with pytest.raises(RenderError, match="source ID and licence"):
        Shot(tmp_path / "missing.png", 6, "", "", "PUBLIC_DOMAIN_ASSET").validate()


def test_short_cover_renders_telugu_title_in_preview_safe_area(tmp_path: Path):
    frame = tmp_path / "frame.png"
    cover = tmp_path / "cover.png"
    Image.new("RGB", (1080, 1920), "#101010").save(frame)
    logo = brand_logo(project_root())
    assert logo is not None
    make_short_cover(frame, cover, title="జగన్నాథ ఆలయం రహస్యం", logo=logo,
                     font=font_bold(project_root()))
    with Image.open(cover) as image:
        assert image.size == (1080, 1920)
        # The center preview is visibly titled, while the bottom UI area remains clear.
        assert any(all(channel > 220 for channel in image.getpixel((x, y)))
                   for y in range(840, 1260, 20) for x in range(140, 940, 20))
        assert image.getpixel((500, 1600)) == (16, 16, 16)


def test_three_reviewed_standalone_shorts_match_project_plan(tmp_path: Path):
    still = tmp_path / "approved.png"
    Image.new("RGB", (128, 72), "green").save(still)
    narration = tmp_path / "approved.wav"
    narration.write_bytes(b"local-test-placeholder")
    script = tmp_path / "script.md"
    script.write_text("Reviewed script", encoding="utf-8")
    shot = Shot(still, 30, "SRC1", "Owner-approved CC0", "PUBLIC_DOMAIN_ASSET")
    cue = SubtitleCue(0, 2, "తెలుగు")
    shorts = tuple(ShortBeat(f"Story {n}", n * 30, 30, True, (shot,), narration,
                             "Owner voice", "Owner-approved", (cue,)) for n in range(3))
    package = ProductionInputs((shot,) * 20, narration, "Owner voice", "Owner-approved",
                               (cue,), shorts, "Documentary", script, True, shorts_target=3)
    assert package.validate(project_root()) == 600
    with pytest.raises(RenderError, match="Exactly 2"):
        ProductionInputs((shot,) * 20, narration, "Owner voice", "Owner-approved",
                         (cue,), shorts, "Documentary", script, True, shorts_target=2).validate(project_root())


def test_failed_package_render_preserves_previous_export(tmp_path: Path, monkeypatch):
    from tmi import production_media

    output = tmp_path / "reviewed_package"
    output.mkdir()
    (output / "final_video.mp4").write_bytes(b"previous")

    def fail(_inputs, staging, *, root):
        staging.mkdir()
        (staging / "partial.mp4").write_bytes(b"partial")
        raise RenderError("Short failed independent QC")

    monkeypatch.setattr(production_media, "_render_approved_package_at", fail)
    with pytest.raises(RenderError, match="Short failed"):
        render_approved_package(None, output, root=tmp_path)
    assert (output / "final_video.mp4").read_bytes() == b"previous"
    assert len(list(tmp_path.glob("reviewed_package.rendering-*"))) == 1


def test_complete_package_promotes_together_and_versions_previous(tmp_path: Path, monkeypatch):
    from tmi import production_media

    output = tmp_path / "reviewed_package"
    output.mkdir()
    (output / "final_video.mp4").write_bytes(b"previous")

    def complete(_inputs, staging, *, root):
        staging.mkdir()
        (staging / "final_video.mp4").write_bytes(b"validated")
        return {"publish_ready": False, "shorts": [{"file": "short_01.mp4"}]}

    monkeypatch.setattr(production_media, "_render_approved_package_at", complete)
    report = render_approved_package(None, output, root=tmp_path)
    assert (output / "final_video.mp4").read_bytes() == b"validated"
    assert (Path(report["previous_package_path"]) / "final_video.mp4").read_bytes() == b"previous"
    assert report["publish_ready"] is False
