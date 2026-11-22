# TMI Studio v0.6.0 baseline audit

Date: 2026-11-22 (IST). Repository: `TMI-Studio` on branch `master`, commit
`82784a0` (`v0.6.0: voice, Telugu replies, vision, memory, schedules, desktop control, installer`).
The initial working tree had no tracked modifications; three older ZIP files in
the parent folder were untracked and were left untouched.

## Environment and test result

- Windows 11, Python 3.11.16, pytest 9.2.0, anyio 4.16.0.
- Ran `python tools/run_tests_windows.py` using the project `.venv` with local
  loopback permitted for FastAPI/Playwright tests. It separates three Tk GUI
  tests into individual processes.
- Core: **480 passed, 3 skipped, 0 failed**, one Starlette/httpx deprecation
  warning, 549.89 seconds. Three isolated GUI groups: **1 passed each**.
- Total observed: **483 passed, 3 skipped, 0 failed**. Log:
  `reference/v060_baseline_test.log`.
- This run began at the clean commit but source fixes were applied while it was
  progressing. Its counts establish the collected baseline, not a final
  immutable-snapshot result. A second full run is required after changes.

## Repository findings

- Both Tk and web frontends exist. The web interface is FastAPI, static
  HTML/JavaScript and pywebview; SQLite and JSON store state. Mock mode is the
  default. Real paid account calls were not run.
- The pre-existing `dist-web/TMI Studio` package omitted FFmpeg, FFprobe and
  `libfribidi-0.dll`; the installer builder could use stale legacy files.
- Browser direct actions, terminal concurrency, desktop confirmation, paid
  approval operation binding, and upload path scoping needed hardening. These
  were identified from source and focused tests, independently of the passing
  baseline.
- Inno Setup is absent, so a clean installer build and install test are not
  available in this environment. Live OpenAI, Gemini, ElevenLabs, Runway,
  Kling, Tavily, Serper, OAuth/MCP and external account actions remain
  unverified.

No saved owner `.env`, database or media was modified during this audit.
