# Changelog

## 0.6.0 — 2026-11-22

- Voice: mic button (MediaRecorder -> `POST /api/voice/transcribe`) and a speaker button on
  replies (`POST /api/voice/speak`, audio served from /media). Paid providers use the approval
  card; free faster-whisper / Windows SAPI fallbacks when no key is set.
- Vision: Auto agent tools `vision_analyze` / `vision_ocr` limited to images attached to the
  current chat (paths come from the app, never the model); `POST /api/vision` for Image-mode
  "describe". Cloud is approval-gated, Ollama vision is free.
- Long-term memory (`<data>/memory.db`): relevant memories are prepended to each Auto turn,
  explicit "remember ..." requests are saved automatically ("Saved to memory" note), agent tools
  `memory_add` / `memory_search`, Settings > Memory (search, edit, pin, delete, on/off).
- Telugu messages add a "reply in Telugu" instruction.
- Scheduler started with the server: schedules run as Auto chats in a "Scheduled" conversation
  with a pre-approved cap of max_cost_usd (0 = free Ollama only, otherwise "skipped: no free AI");
  paid tool steps and handoffs stay pending for the owner. Settings > Schedules and agent tools
  `schedule_create/list/update/delete` (a schedule that may spend money needs owner confirmation).
- Desktop control tools (`desktop_*`, when pywinauto is installed); every state-changing action
  waits for the confirm pop-up unless the owner ticks "Allow desktop control this session".

## 0.5.0 — 2026-11-22

- New web UI (FastAPI + static HTML/JS) served on 127.0.0.1 only. Run it with
  `run_tmi.bat web` / `python -m tmi web`, or the "TMI Studio" desktop exe
  (pywebview window, built from `TMI Studio.spec`).
- Auto chat: a step-by-step agent that picks tools, streams progress, and stops
  for approvals; runs can be cancelled.
- Image (OpenAI / Gemini), video (Runway / Kling) and web research tools.
- Code workspace: open a folder, browse/edit files, review AI edits (accept/
  reject, undo), and an approval-gated terminal with risk levels; dangerous
  commands are blocked outright.
- Browser control and browser agent (Playwright). Passwords, OTPs and card
  fields are handed to the user in a pop-up; CAPTCHAs are solved by the user.
- Connectors via MCP (stdio / HTTP), e.g. GitHub, Gmail, Drive, Calendar.
- Ollama (local, default `qwen2.5:7b`) as a free fallback brain; loopback only
  unless explicitly allowed.
- Settings: live/mock mode, budget, provider keys, Ollama URL/model.
## 0.4.14 — 2026-11-22

- Added a conservative ordinary-language plan/submit path for registered local
  file inspection. Unsupported combined requests are rejected without queuing.
- Added read-only installed-tool diagnostics for Python, FFmpeg, FFprobe and Git
  with fixed argument lists, bounded execution, result verification and SQLite
  history. The Local tools page runs these off the GUI thread.
- Exposed registered-input inspection and fixed local diagnostics to permitted
  chat agents through bounded tool calls.
- Added the consolidated current-state audit and implementation reports under
  `reference/`. General computer/browser control and an unrestricted terminal
  remain unimplemented.

## 0.4.13 — 2026-11-22

- Added a local input register with copied originals, type inspection, hashes,
  duplicate detection, and full media decode validation.
- Added persisted inspection tasks with plans, estimates, state transitions,
  validation records, and background execution.
- Added versioned output registration and mandatory artifact/QC contract checks.
- Added the Inputs & outputs desktop workspace for import, validation, task
  progress, audit details, and registered artifact review.
- The universal executor currently supports local file inspection only. See
  `reference/UNIVERSAL_INPUT_OUTPUT_VALIDATION_RENDERING_REPORT.md` for limits.

## 0.4.12 — 2026-11-22

- Added a dark default desktop shell, live dashboard, project selector, command
  palette, conversation controls, and integration status catalog.
- Added provider health persistence, key-rotation invalidation, and provider
  disable/disconnect handling. Unsupported integrations are labeled unavailable.
- Added a one-checkpoint documentary chat orchestrator, exact planned Short
  counts, stricter source checks, and full-decode package promotion.
- Added safe project duplicate/archive/restore/export, local audio attachment
  inspection, and versioned video rotation.
- Detached SQLite query rows while locked to resolve a GUI/worker concurrency
  crash. Full suite: 121 passed; no paid provider calls or uploads.
- Full autonomous production and owner media acceptance remain incomplete; see
  `docs/V1_RECONCILIATION.md`.

## 0.4.0 — 2026-11-20

- Added named provider setup cards and read-only connection checks for OpenAI, Gemini, and ElevenLabs.
- Persisted active agent selection and added safer chat-driven episode creation, review, and resume.
- Added a local scene timeline draft with clip preview, reordering, trimming, and revision storage.
- Updated the Windows theme and icon using the owner's lime-accented Trend Mintt artwork.
- Inspected the two supplied vertical Shorts as render quality references.

## 0.3.0 — 2026-11-20

- Added a source-driven reviewed episode workflow with research, script, fact-check, scene, asset, voice, render, and QC checkpoints.
- Added an imported-media production manifest and standalone Shorts renderer with burned Telugu subtitles.
- Added persistent per-agent memory, editable provider/model/tools, agent commands, and GUI edit/delete controls.
- Added GUI live-chat spend request and approval ID entry; all rendering uses the CPU `libx264` encoder.
- Windows offline suite: 40 tests passed; all nine GUI pages opened in a smoke test.

## 0.2.0 — 2026-11-20

- Added validated offline research, evidence, script, fact-check, and 120–150-shot planning packages.
- Added Episode 001 mastering, timing, subtitle, RAQM, and atomic-render contracts.
- Added full configuration and prompt trees.
- Expanded safe CLI planning, status, approval, report, and private-upload commands.
- Added Jobs, Assets, QC, Logs, and INR budget views to the desktop UI.
- Installed the real TMi logos and Bharadwaj/eleven_v4 defaults.
- Windows merged test suite: 32 passed with no paid or network provider calls.
