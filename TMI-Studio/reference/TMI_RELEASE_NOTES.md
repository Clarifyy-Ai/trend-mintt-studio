# TMI Studio v0.6.0 release notes

Date: 2026-11-23.

## New features
- Connection Diagnostics page: runtimes, ports, provider/connector status, free Test buttons.
- Unified task records with 17 states and evidence-based final status.
- Preflight: stops a task before any model call if a key, capability or budget is missing, or a mock would be used.
- Budget limits at application, project, episode (Rs 5,000 default), task and provider level, with anti-splitting.
- Voice privacy: recordings deleted after transcription by default, retention setting, local STT preferred, consent before cloud STT, transcripts kept out of memory.
- From 82784a0: voice, Telugu replies, vision, memory, schedules, desktop control, installer script.
- From 8e7bea9: release assembly script and reports.

## Fixes
- Approval episode binding: test/acceptance approvals are now scoped to their episode (2 failing tests fixed, 8e7bea9).

## Known issues
- No provider (OpenAI, Gemini, ElevenLabs, Runway, Kling, Tavily, Serper) has been tested with a real paid call.
- Instagram/WhatsApp not tested with real accounts.
- Microphone not tested in the app.
- Inno Setup missing: no installer built.
- Ollama has no model pulled.
- App window not visually checked after packaging.

## Required setup
- Python venv via `setup.bat`; FFmpeg on PATH for media work.
- API keys for any provider you want to use (enter in Settings, then use Diagnostics Test).
- For local AI: install Ollama and pull a model.
- To build an installer: install Inno Setup.

## Migration notes
- New budget and voice privacy settings start with defaults; review them in Settings.
- Recordings are now deleted after transcription unless you change retention.
- Approvals are bound to their episode; an approval from another episode does not carry over.
- Update a source install with `update.bat` (git pull --ff-only, then pip install -r requirements.txt).

## Test result
529 passed, 3 skipped, 0 failed (`tools/run_tests_windows.py`, log `reference/v060_release_test.log`).
