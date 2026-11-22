from tmi.paths import project_root
from tmi.render import decode_one_frame, encode_still, encode_still_atomic, probe, scene_still


def test_one_second_still_is_playable(tmp_path):
    image = tmp_path / "still.png"
    scene_still(image, root=project_root(), index=0, title="Probe", narration="ధృవీకరించని ముసాయిదా.", total=1)
    dest = tmp_path / "clip.mp4"
    encode_still(image, dest, 1.0, width=640, height=360, fps=8)
    info = probe(dest)
    decode_one_frame(dest)
    assert info["width"] == 640
    assert info["height"] == 360
    assert info["has_audio"]
    assert 0.5 <= info["duration"] <= 2.0


def test_atomic_render_promotes_only_valid_media(tmp_path):
    image = tmp_path / "still.png"
    scene_still(image, root=project_root(), index=0, title="Atomic", narration="తెలుగు", total=1)
    dest = tmp_path / "final.mp4"
    info = encode_still_atomic(image, dest, 0.5, width=320, height=180, fps=8)
    assert dest.is_file()
    assert not (tmp_path / "final.rendering.mp4").exists()
    assert info["video_codec"] == "h264"
