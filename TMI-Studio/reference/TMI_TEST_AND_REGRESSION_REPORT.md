# Test and regression report

Date: 2026-11-23. Log: `reference/v060_release_test.log`.

## Automated suite
Command: `tools/run_tests_windows.py`.

| Group | Passed | Skipped | Failed |
| --- | --- | --- | --- |
| Core (905.81 s) | 526 | 3 | 0 |
| Isolated GUI groups (3, 1 test each) | 3 | 0 | 0 |
| **Total** | **529** | **3** | **0** |

New test files: `test_budgets.py`, `test_diagnostics.py`, `test_preflight.py`, `test_task_records.py`, `test_voice_privacy.py`; `test_auto_agent.py` updated.

## Regression found and fixed
After the Codex hardening, 2 tests failed on approval episode binding. Fixed by scoping test/acceptance approvals to their episode (commit 8e7bea9). The full suite above passes after that fix and this round's changes.

## Packaged app smoke test
Launched the packaged exe. `/api/health` returned 200. With the session cookie from `/`: `/api/diagnostics`, `/api/settings`, `/api/tasks`, `/api/budgets`, `/api/memory` returned 200. Static `app.js`, `code.js`, `diagnostics.js`, `budget_voice.js` and the logo returned 200.

## Not tested
- Real paid provider calls and real social connectors (tests use fakes).
- Microphone in the app.
- Visual inspection of the app window.
- Installer build and clean install (Inno Setup missing).
- Ollama with a real model (none pulled).
