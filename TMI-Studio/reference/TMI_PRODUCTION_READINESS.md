# TMI Studio production readiness

Date: 2026-11-23. Version: v0.6.0 (uncommitted round on top of 8e7bea9). Replaces `TREND_MINTT_PRODUCTION_READINESS.md` (0.4.14 candidate, 2026-11-22), which is out of date: it describes a Tkinter app, while the app is now FastAPI with a web frontend.

**Decision: not production ready.** The local app builds, starts and passes its tests, but no paid provider or real account has been used, and no installer exists.

## Feature matrix

| Feature | Frontend | Backend | Real integration | Validation | Tests | Status |
| --- | --- | --- | --- | --- | --- | --- |
| Chat | Yes | Yes | No real provider call made | Preflight + task records | Yes (fakes) | BLOCKED_BY_CONNECTION |
| Streaming | Yes | Yes | No real provider call made | Task records | Yes (fakes) | BLOCKED_BY_CONNECTION |
| Image | Yes | Yes | No real provider call made | File evidence checks | Yes (fakes) | BLOCKED_BY_CONNECTION |
| Video | Yes | Yes (Runway, Kling JWT) | No real provider call made | File evidence checks | Yes (fakes) | BLOCKED_BY_CONNECTION |
| Research | Yes | Yes (Tavily, Serper) | No real provider call made | Result checks | Yes (fakes) | BLOCKED_BY_CONNECTION |
| Browser | Yes | Yes | Not verified end to end this round | Task records | Yes | IMPLEMENTED_UNVERIFIED |
| Desktop | Yes | Yes | Not verified this round | Approval gate | Yes | IMPLEMENTED_UNVERIFIED |
| Terminal | Yes | Yes | Local only | Result checks | Yes | IMPLEMENTED_UNVERIFIED |
| Voice | Yes | Yes + privacy controls | No mic test; no paid STT/TTS call | Consent + retention | Yes (privacy) | IMPLEMENTED_UNVERIFIED |
| Memory | Yes | Yes | Local | API 200 in packaged app | Yes | IMPLEMENTED_UNVERIFIED |
| Schedules | Yes | Yes | Local | Task records | Yes | IMPLEMENTED_UNVERIFIED |
| MCP | Yes | Yes | No real connector account tested | Diagnostics status | Yes | BLOCKED_BY_CONNECTION |
| Documentary | Yes | Yes | Depends on paid providers | QC + budgets | Yes (fakes) | BLOCKED_BY_CONNECTION |
| Installer | n/a | Inno Setup script | Inno Setup missing: no installer built, no clean install | None | None | BLOCKED_BY_CONNECTION |
| Updater | n/a | `update.bat` only | Runs git pull --ff-only and pip install -r requirements.txt for source installs; no in-app or packaged-exe updater | None | None | PARTIAL |

Notes:
- "Yes (fakes)" means automated tests use fake transports; they prove the code path, not the provider.
- Voice is BLOCKED_BY_HARDWARE because the microphone path was never exercised; cloud STT/TTS is also unconnected.
- Packaged exe: HTTP checks only (health, diagnostics, settings, tasks, budgets, memory, static files all 200). Window not visually inspected.

## Safety controls in place
- Preflight blocks before any model call (zero tokens) on missing key, capability, budget, or mock use.
- Budgets at app, project, episode (Rs 5,000), task and provider level, with anti-splitting.
- Approvals bound strictly to their episode.
- Voice: delete-after-transcription default, consent for cloud STT, transcripts not stored in memory.

## To reach production
1. Run one small real call per provider through Diagnostics Test and a real task, and record the evidence.
2. Test the microphone in the app.
3. Install Inno Setup, build the installer, do a clean install and uninstall.
4. Pull an Ollama model and test local chat.
5. Visually check the packaged window.
6. Commit this round; delete old folders per CLEANUP_MANIFEST.md after review.
