# TMI Studio v0.6.0 — voice and speech verification

Date: 2026-11-22. No microphone, speaker, or paid TTS/STT call was used for this report.

## Implemented and tested with fixtures

- `tmi/tools/voice.py` routes transcription through OpenAI, Gemini, or optional local faster-whisper; synthesis through ElevenLabs, OpenAI, or Windows SAPI for English only. Telugu-script input is detected heuristically. The generic ElevenLabs voice default now matches the project's `eleven_v4` setting; Bharadwaj voice ID is preserved.
- `tmi/live_voice.py` retains the documentary-specific Bharadwaj `eleven_v4` path, 1.05× playback speed, character-aligned subtitles, and review stage.
- A transcription input must now be under Studio's data directory or an exact trusted attachment path, have a supported audio extension, and stay within 100 MB. A model-supplied arbitrary path is rejected before a provider call.
- The focused voice/safety selection reported **20 passed, 1 deselected**. Those tests use fake provider bytes, fake local transcription, and fake SAPI output.

## Acceptance still needed

- Record and play audio in the packaged application with an actual microphone and speaker.
- Verify local faster-whisper installation, model availability, and English/Telugu accuracy on owner-approved samples. No model download was initiated.
- Verify Windows SAPI playback and the available English voices on this PC. SAPI is not claimed to support Telugu.
- Test ElevenLabs and OpenAI TTS/STT with the owner's configured account only after a cost estimate and approval. Confirm the returned audio decodes and the Telugu voice sounds correct.

Current status: UI and service paths are **IMPLEMENTED_UNVERIFIED** for hardware and live speech. Fixture outputs are not proof of intelligible audio.
