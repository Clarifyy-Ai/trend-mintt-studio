# Changelog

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
