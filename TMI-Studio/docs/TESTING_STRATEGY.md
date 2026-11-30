# TMI Studio — Testing Strategy

Date: 2026-11-29.

## 1. Suites

| Suite | Location | Runner | Notes |
|---|---|---|---|
| Python unit/integration | `tests/test_*.py` (113 files) | pytest 9 | Hermetic: `tests/conftest.py` strips `TMI_*` and provider key env vars and points `TMI_DATA_DIR` at a temp dir; vault becomes in-memory under pytest (`tmi/vault.default_vault`). Last recorded full run: 526 passed, 3 skipped (`reference/v060_release_test.log`). |
| GUI (Tkinter) groups | `tests/test_settings_connect_flow.py`, `test_local_commands_gui.py`, `test_task_orchestrator_gui.py` | separate interpreters via `tools/run_tests_windows.py` | Tcl/Tk crashes when shared in one long pytest process. |
| Web API / auth | `test_web_api.py`, `test_local_api_auth.py`, `tests/web_auth.py`, `test_v1_wiring.py` | pytest + Starlette TestClient | TestClient host `testserver` is accepted only from client `testclient`. |
| Agent / safety | `test_auto_agent*.py`, `test_agent_runtime.py`, `test_agent_loop_runtime.py`, `test_agent_parity.py`, `test_safety*.py`, `test_budgets.py`, `test_terminal*.py`, `test_browser_*.py`, `test_desktop_control.py`, `test_mcp.py` | pytest | Fake LLM (`MockLLM`) and fake transports. |
| Media / render | `test_render_*.py`, `test_effects.py`, `test_encoders.py`, `test_audio_mix.py`, `test_timeline*.py`, `test_video_qc.py` | pytest | Need FFmpeg/FFprobe on PATH; some skip without them. |
| Voice | `test_voice*.py` (incl. 46 in `test_voice_mode.py`) | pytest + node (runs real `vad.js`) | Real local STT test on SAPI audio when faster-whisper + model are present. |
| Frontend | `frontend/src/test/*.test.ts(x)` | `npm test` (vitest), `npm run typecheck` | Adapter, cards, chat reducer, i18n, v1 client, ws. |
| Packaging | `test_windows_package.py`, installer steps in `reference/TMI_INSTALLER_VERIFICATION_2026-11-24.md` | pytest + manual scripts | Build takes ~11 min. |

## 2. How to run

```bat
:: full Windows suite (core + isolated GUI groups); basetemp outside OneDrive
.venv\Scripts\python.exe tools\run_tests_windows.py

:: one area
.venv\Scripts\python.exe -m pytest tests\test_local_api_auth.py -q --basetemp %TEMP%\tmi-pt

:: frontend
cd frontend && npm run typecheck && npm test && npm run build   :: build writes tmi\web\dist
```

- Keep `--basetemp` outside OneDrive (`TMI_TEST_BASETEMP` overrides). OneDrive locks files and makes tmp paths look cloud-synced, which trips the browser/data-location guards.
- Do not create more `.pytest-*` folders in the repo root (60+ exist; gitignored).
- Concurrent agents: run only your area's tests while others are editing, then the full runner before hand-off.

## 3. Test levels and what each proves

| Level | Proves | Does not prove |
|---|---|---|
| Fake transport / MockLLM | request shape, gating order, pause/resume, redaction, error paths | that a provider/account works |
| Local real (free) | Ollama chat, Playwright browser, terminal, desktop UIA, FFmpeg renders, local STT, installer | cloud behaviour, real accounts |
| Live paid (owner-approved) | the provider path end to end | quality at scale |

Report status with the words in master prompt §6 (COMPLETE_AND_TESTED, IMPLEMENTED_UNVERIFIED, PARTIAL, BLOCKED_BY_CONNECTION, BLOCKED_BY_PROVIDER, BLOCKED_BY_HARDWARE, MOCKED, NOT_IMPLEMENTED). Never call a fakes-only feature "verified".

## 4. Live-test policy (paid calls)

1. Default is mock (`TMI_PROVIDER_MODE=mock`); automated suites never use live mode or real keys (conftest strips them).
2. A paid call happens only after the **owner** approves it in chat/UI for that specific provider and operation, with the estimated cost shown. No standing approvals; agents never approve.
3. Smallest operation first (one short chat, one image, a few seconds of TTS); stay within the budget cap set for the test.
4. Use an isolated `TMI_DATA_DIR` and `TMI_ENV_FILE`; never print key values; grep logs and API responses for secrets afterwards.
5. Record evidence in `reference/<AREA>_<date>.md`: command, approval id, cost reported by the ledger, output file + its validation (ffprobe/full decode, image dimensions, citation URLs resolving).
6. Real-account actions (send, post, purchase, login) are owner-supervised, low volume, one at a time, with exact confirmation. Uploads stay private. No CAPTCHA bypass.
7. Free real checks (Ollama, browser on public pages, terminal, desktop, renders, local STT) may run without approval but still use isolated data dirs.

## 5. Gaps in the test suite (to add)

- Parity suite that runs every scenario through engine v2 only, as the gate for removing v1 (roadmap 1.1).
- Prompt-injection regression: fenced tool output containing "approve"/"run this command" must not trigger an unpaused action (v2 + MCP).
- Routine runner integration test once the mock runner is replaced.
- Memory migration test (memory.db → memory_v2) before retiring the v1 store.
- End-to-end React tests against a real `create_app()` (currently component tests with mocked API).
- Orchestrator and document-generation suites from their owning agents.
