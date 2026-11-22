# TMI Studio v0.6.0 - current state audit

Date: 2026-11-23. Branch: master. Last commit: 8e7bea9 (Codex v0.6.0 hardening). This round's work is uncommitted.

## What exists
- FastAPI web app (`tmi/web/server.py`) with a static single-page frontend; packaged as a PyInstaller Windows build.
- v0.6.0 features from 82784a0: voice, Telugu replies, vision, memory, schedules, desktop control, installer script.
- 8e7bea9: release assembly (`tools/assemble_windows_release.py`), strict approval-to-episode binding, reports.
- New, uncommitted this round:
  - `tmi/diagnostics.py`, `tmi/web/routes_diagnostics.py`, `static/diagnostics.js` - Connection Diagnostics page.
  - `tmi/task_records.py`, `tmi/web/routes_tasks.py` - unified task records (17 states, evidence-based final status).
  - `tmi/preflight.py` - blocks a task before any model call when a key, capability or budget is missing, or a mock would be used.
  - `tmi/budgets.py`, `tmi/web/routes_budget_voice.py`, `static/budget_voice.js` - budget limits and voice privacy settings.
  - Changes in `tmi/gate.py`, `tmi/auto_agent.py`, `tmi/tools/voice.py`, `server.py`, `index.html`.

## What has not been verified
- No real paid provider calls (OpenAI, Gemini, ElevenLabs, Runway, Kling, Tavily, Serper).
- No real Instagram/WhatsApp connection.
- No in-app microphone test.
- Ollama runs, but no model is pulled.
- Inno Setup is missing, so no installer was built or clean-installed.
- The packaged window UI was not visually inspected (HTTP checks only).
- Old folders listed in CLEANUP_MANIFEST.md were not deleted (manifest only).
