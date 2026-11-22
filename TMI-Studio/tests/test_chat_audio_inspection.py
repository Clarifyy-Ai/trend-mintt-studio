"""Audio attachments are validated locally and isolated by conversation."""

import shutil
import wave

import pytest

from tmi.chat_files import attach_chat_file, list_chat_files
from tmi.studio import Studio


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="FFprobe unavailable")
def test_audio_attachment_has_real_stream_metadata(tmp_path):
    source = tmp_path / "sample.wav"
    with wave.open(str(source), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(8000)
        handle.writeframes(b"\0\0" * 8000)
    studio = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False)
    try:
        agent = studio.active_agent()["id"]
        first = studio.db.active_conversation_id(agent)
        item = attach_chat_file(studio, agent, source)
        assert item["kind"] == "audio"
        assert item["metadata"]["codec"] == "pcm_s16le"
        assert abs(item["metadata"]["duration_s"] - 1) < 0.01
        assert "Transcription is not available" in item["summary"]
        studio.db.create_conversation(agent)
        assert list_chat_files(studio, agent) == []
        assert len(list_chat_files(studio, agent, first)) == 1
    finally:
        studio.close()


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="FFprobe unavailable")
def test_fake_audio_is_rejected(tmp_path):
    source = tmp_path / "fake.mp3"
    source.write_bytes(b"not an mp3 stream")
    studio = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False)
    try:
        with pytest.raises(ValueError, match="audio"):
            attach_chat_file(studio, studio.active_agent()["id"], source)
    finally:
        studio.close()
