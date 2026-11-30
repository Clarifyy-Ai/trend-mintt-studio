# TMI Studio — Feature Audit (Phase 0)

Date: 2026-11-29. Status words:
- **VERIFIED-REAL** — exercised for real on this PC (evidence in `reference/`), free paths only unless stated.
- **FAKES-ONLY** — code exists and is wired; automated tests use fake transports/mocks; no real provider/account call.
- **MOCK-BACKEND** — code exists but the only backend is an in-process mock (no real effect possible yet).
- **MISSING** — no implementation.

Live cloud evidence on record: a single OpenAI text call ($0.0000048, master prompt §4). No paid image,
video, research, STT/TTS, Gemini, ElevenLabs, Runway or Kling call has been made.

| Capability | What exists (files) | Status | Evidence / caveats |
|---|---|---|---|
| AI Chat | `tmi/web/server.py` (`/api/conversations/*`, `/auto`, SSE stream), `auto_agent.py`, `agents.py`, `providers.py`, `streaming.py`, `frontend/src/screens/Chat.tsx` | VERIFIED-REAL (Ollama qwen2.5:7b local; one OpenAI text call). Gemini FAKES-ONLY | `reference/TMI_LOCAL_AI_VERIFICATION_2026-11-24.md` (plain chat, token streaming, Telugu). Cloud chat needs a per-message spend approval. |
| Reasoning | Bounded tool loop (≤8 turns, ≤4 calls/turn), `preflight.py`, `tools/capabilities.py` | PARTIAL | No reasoning-model controls (effort/thinking budget), no planning/reflection step, no self-verification beyond `task_records` evidence. `tmi/llm` adapters (incl. Anthropic) unwired. |
| Multi-agent | `tmi/orchestrator/agents.py`, `store.py` (in progress by another agent); `tmi/teammates/` (in-process bots/rooms, no LLM) | MISSING (in progress) | No delegation between `AgentRuntime` runs exists in shipped code. `agents.py` "agents" are persona records, one per chat. |
| Computer Use (desktop) | `tools/desktop_control.py` (pywinauto UIA: list/snapshot/focus/click/type/keys/launch/screenshot), `auto_agent.DESKTOP_TOOLS`, `/api/desktop/session` | VERIFIED-REAL (Notepad) | `reference/TMI_REAL_COMPUTER_VERIFICATION_2026-11-24.md`. Each state-changing action needs confirm (or "allow session"); security windows/password fields blocked. Screenshots/keys untested on unlocked PC. No pixel/vision-driven control. |
| Browser Agent | `tools/browser_control.py` (headed Playwright Chromium, tabs, snapshot refs, screenshot, SSRF/private-IP block, password/OTP/CAPTCHA handoff), `tools/browser_agent.py` (LLM step loop), `/api/handoff/*` | VERIFIED-REAL (public pages + local fake login with handoff) | Same report. Real-account flows (Instagram, WhatsApp Web) not done. Planner loop with a cloud model not exercised live. |
| Terminal Agent | `tools/terminal.py` (propose → approve → run; blocked/high/medium/low; output redaction), `terminal_stream.py` (live output, stop), `/api/code/terminal/*` | VERIFIED-REAL | Real processes run via API; agent only proposes (`run_terminal_command`) and never sees output unless owner runs it. |
| Persistent Memory | `memory_store.py` (memory.db, FTS5, secret refusal) + `tmi/memory/` (memory_v2.db: layered facts, transcripts, workstreams, extraction) | VERIFIED-REAL (v1 store via Ollama); v2 store FAKES-ONLY | Duplicate stores: `memory_add` writes v1, v2 `recall`/context injection reads v2. See MASTER_ARCHITECTURE §5. No embeddings in production (embedder hook unused). |
| Skills | `tmi/skills/registry.py` (install/draft/version/enable-per-bot), `/api/v1/skills`, v2 context index | FAKES-ONLY / PARTIAL | Index text is injected into context but there is no "run skill" tool, no built-in skills directory, no skill authoring from runs in production. |
| Scheduled Routines | `scheduler.py` + `schedule_*` agent tools + `/api/schedules` (real agent runs, cost cap); `tmi/routines/` (cron/interval/once/webhook/event, approvals) | scheduler: VERIFIED-REAL (creation; a timed fire not evidenced). routines: MOCK-BACKEND | `RoutineEngine` uses `_mock_runner` in the app (`tmi/web/v1.py` passes no runner). |
| MCP | `mcp_client.py` (stdio spawn + Streamable HTTP, per-tool ask/auto/off, tool cache), `/api/connectors/*`, `auto_agent.mcp_tools` | FAKES-ONLY | `reference/TMI_MCP_CONNECTOR_REPORT.md`; no real server (GitHub/Gmail/Drive) connected. Only exposed to agents granted `mcp`. |
| Connectors | `integrations.py` (catalog + health), `provider_diagnostics.py` (read-only key checks), MCP presets (GitHub, Gmail, Drive, Calendar, WhatsApp, filesystem), `tmi/comms/` (email/slack/telegram/whatsapp/teams) | Diagnostics FAKES-ONLY; comms MOCK-BACKEND | No OAuth flow implemented (Google client id/secret names exist only). Comms send is always an approval card to a mock channel. |
| Document Generation | none in shipped code (`tmi/pages/` = block docs + safe HTML render; `tmi/documents/` in progress) | MISSING (in progress) | No python-docx/PDF dependency in `requirements.txt`. |
| Spreadsheet Generation | none | MISSING | No openpyxl/xlsx writer. |
| Presentation Generation | none | MISSING | No python-pptx. |
| Coding Agent | `code_workspace.py` (path-confined workspace, .env/.git protected, code mode tools), `tools/code_assist.py` (list/read/search/propose diff/apply after owner confirm), `/api/code/*`, `static/code.js`; `tmi/coding/` cloud agents | File ops VERIFIED-REAL; LLM edits FAKES-ONLY; cloud agents MOCK-BACKEND | Patches need owner confirmation of the exact diff; tests run via terminal approval. |
| Voice Agent | `tools/voice.py` (STT/TTS: OpenAI/Gemini/ElevenLabs/SAPI/local whisper), `tools/voice_mode.py`, `routes_voice_mode.py`, `static/vad.js`, `static/voice_mode.js`, `live_voice.py`; `tmi/voice/` (mock) | VERIFIED-REAL (local faster-whisper on SAPI audio, SAPI TTS, WebView2 mic permission) | `reference/TMI_VOICE_MODE_2026-11-29.md`. Live human mic loop not automated; Telugu STT untested; cloud STT/TTS FAKES-ONLY. |
| Multimodal AI | `tools/vision.py` (Ollama vision capability check, OpenAI/Gemini vision), `/api/vision`, `vision_analyze`/`vision_ocr` tools, chat attachments (`chat_files.py`, `input_manager.py`) | Text-only-model blocking VERIFIED-REAL; vision FAKES-ONLY | No audio/PDF understanding (metadata only, per `agent_runtime` prompt). |
| Image Generation | `tools/image_gen.py` (OpenAI images generate/edit, Gemini image), `providers.gemini_image` | FAKES-ONLY | Spend approval per call. |
| Video Generation | `tools/video_gen.py` (Runway, Kling JWT), `providers.gemini_video` | FAKES-ONLY | Spend approval per call. |
| Documentary Studio | `pipeline.py`, `acceptance.py` (20 checks), `render.py`, `effects.py`, `encoders.py`, `audio_mix.py`, `timeline_editor.py`, `chat_edit.py`, `video_qc.py`, `reviewed_workflow.py`, `production_plan.py`, `live_script.py`, `youtube.py` (private only), `frontend/src/screens/Studio.tsx` | Render/edit VERIFIED-REAL with mock content; live research/script/voice FAKES-ONLY | `reference/TMI_RENDER_REAL_VERIFICATION_2026-11-24.md` (mock episode QC 20/20, Telugu shaping, LUTs, ducking). No reviewed real episode end to end. |
| Security and Approvals | `gate.py`, `budgets.py`, `preflight.py`, `tmi/safety/*`, `owner_gate.py`, web middleware, vault, redaction | VERIFIED-REAL (local guard, vault, terminal/desktop/browser confirmations); spend gate FAKES-ONLY + one real call | See `docs/SECURITY_AUDIT.md`. |

## Other packages present but not in the matrix

| Package | Status |
|---|---|
| `tmi/auth` (users, RBAC, tokens; mock IdP) | MOCK-BACKEND for external login; local token hashing real |
| `tmi/billing`, `tmi/commerce` | MOCK-BACKEND (no payments, by design) |
| `tmi/machines` (remote PCs) | MOCK-BACKEND transport |
| `tmi/box` (sandbox) | MOCK-BACKEND — commands never executed |
| `tmi/library`, `tmi/notifications`, `tmi/events` (bus + `/ws`) | Real, local; FAKES-ONLY tests |
| Installer / updater | VERIFIED-REAL (install/upgrade/uninstall in temp folder, `reference/TMI_INSTALLER_VERIFICATION_2026-11-24.md`); updater is local-folder only, unsigned |
