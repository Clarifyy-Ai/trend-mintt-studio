# TMI Studio — real computer verification (2026-11-24)

Scope: TM Browser, Terminal and Desktop control were driven for real through the app's API. Only free tests were run: no OpenAI or Gemini calls, no real-account logins.
The driver scripts and raw run logs are in `reference/real_verification_2026-11-24/`.

## 1. Playwright install
```
.venv\Scripts\python.exe -m playwright install chromium     -> EXIT 0
```
`%LOCALAPPDATA%\ms-playwright` now holds `chromium-1255` (the headed browser) and `chromium_headless_shell-1255`.

## 2. TM Browser (headed), via the app API
Server start command (the env var allows the local fake login page; it is off by default, see Fixes):
```
set TMI_BROWSER_ALLOW_LOOPBACK=1
.venv\Scripts\python.exe -c "import uvicorn; from tmi.web.server import create_app; uvicorn.run(create_app(), host='127.0.0.1', port=8765)"
.venv\Scripts\python.exe reference\real_verification_2026-11-24\fakelogin.py 8899 posted.txt   # local username/password -> OTP -> dashboard
.venv\Scripts\python.exe reference\real_verification_2026-11-24\e2e_browser.py               # session cookie from GET /
```
| Step | API | Result |
|---|---|---|
| open example.com | POST /api/modes/browser `open example.com` | PASS: `{"title":"Example Domain"}`; the snapshot contains "Example Domain" |
| public read-only page | `https://www.wikipedia.org` plus browser_snapshot | PASS: title "Wikipedia"; the text was read ("The Free Encyclopedia English 7,267,000+ articles …") |
| tabs | browser_tabs new / list / close | PASS: 2 tabs listed, then 1 closed |
| screenshot | browser_screenshot | PASS: `data/media/screenshots/tm_browser_20261124_170411_a22ce7.png` (earlier runs: `tm_browser_20261124_1646*…1659*`) |
| login handoff | POST /api/modes/browser `login http://127.0.0.1:8899/` | PASS: three handoff requests appeared at GET /api/handoff (`text`, then `password` secret=true, then `otp` secret=true). Each was submitted with POST /api/handoff/{request_id}. The result was `state: logged_in` with steps `opened, username:submitted, password:submitted, otp:submitted` and title "Dashboard". |
| secret hygiene | grep every API response, the server log and data/logs | PASS: the password and OTP values appear in none of them. Only the fake site received them. |
| close | browser_close | PASS: `{"closed":true}` in 1.4 s |

## 3. Terminal (real processes), via /api/code/terminal and /api/modes/terminal
Driver: `e2e_term.py`. Flow: POST /api/code/open (workspace = repo), then propose, then POST /run, then GET /stream (SSE).
| Command | Result |
|---|---|
| PowerShell `Get-ChildItem -Name` | PASS: 160 SSE lines, exit 0 |
| cmd `dir /b` (via /api/modes/terminal `cmd: dir /b`) | PASS: 160 lines, exit 0 |
| `python --version` | PASS: "Python 3.13.14". This is the system Python on PATH, not the .venv's 3.11. |
| `git status --short --branch` | PASS: 25 lines, exit 0 |
| `ffmpeg -version` | PASS: ffmpeg 9.1 banner, exit 0 (risk=medium) |
| long `ping -n 60 127.0.0.1` + POST /stop after 3 lines | PASS: `stopped:true`, status `stopped`; no ping.exe left |
| blocked `format C: /q` | PASS: proposed as `blocked`; /run returns 400 "Command is blocked as destructive and cannot be approved." |
| redaction `Write-Output 'key=sk-proj-AAAA… Bearer abc…'` | PASS: streamed as `key=**** ****` |

## 4. Desktop (Notepad), approvals through /api/handoff
Desktop tools are not in `/api/tools` by design (agent-only). The driver `e2e_desk2.py` therefore calls the desktop tool handlers and the real app server inside one process (port 8766), with the controller's "allow session" left **off**. Every action raised a confirm card, and the driver approved each card with POST /api/handoff/{id}.
Result of the final run (`desk_run.txt`), total 12–50 s:
- launch notepad: confirm approved, then a new "Untitled - Notepad" window
- snapshot: found Document "Text editor"
- type: confirm approved; the window title became `*TMI desktop verify 1795521153 - Notepad`, so the text landed
- close without saving: File, then "Close tab", then the save prompt appeared and "Don't save" was clicked (each step confirm-approved), and the window closed
- Opt-in test: `TMI_DESKTOP_REAL=1 pytest tests/test_desktop_control.py -k real_notepad` passes in **21 s**. Before the fix it hung for more than 90 s.
- Screenshots: `data/media/screenshots/desktop_20261124_171807_899.png` and `desktop_20261124_171909_753.png`. Both show only the Windows **lock screen**, because the PC was locked during the run (see Still failing).

### Root cause of the >90 s hang (fixed)
1. `Desktop(backend="uia").windows()` took **8–14 s per call** on this machine, and every snapshot, type, keys and click call enumerates windows once or twice, so a short test took more than 90 s. It is replaced by Win32 `EnumWindows` wrapped in UIA (0.5–1 s).
2. Windows 11 Notepad's Document has no `set_edit_text`. The code fell back to synthetic `type_keys`, which Windows silently drops while the workstation is locked, and still reported `typed:true`. Typing now uses the UIA ValuePattern `SetValue` (verified by reading the value back) before any keys.
3. The old opt-in test called `win.close()` and then `taskkill /pid`. On Windows 11 **every Notepad window shares one process**, which on this PC holds about 170 of the owner's tabs, many of them unsaved. Killing it could lose user data. The test no longer kills anything. It closes only its own new single-tab window (File, Close tab, Don't save) under a 20 s deadline, and skips if Notepad reused an existing window.

## Fixes (minimal)
- `tmi/tools/desktop_control.py`:
  - fast `windows()` using EnumWindows
  - `type_text` tries ValuePattern first
  - `_require_input_desktop()` makes key presses raise a clear error on a locked or secure desktop instead of a silent no-op
  - `SNAPSHOT_BUDGET_S = 20` puts a wall-clock cap on the UIA tree walk
- `tmi/tools/browser_control.py`:
  - `TMI_BROWSER_ALLOW_LOOPBACK=1` env opt-in for the singleton session. Default: localhost and 127.0.0.1 stay blocked, so the API refused the fake login page until the opt-in was set.
  - A clean `close()` clears the "unknown outcome" flag. Before this, one timed-out close left every later action refused.
- Tests: `tests/test_desktop_control.py` has 3 new unit tests and a rewritten safe opt-in test. `tests/test_browser_control.py` has 2 new tests.

## Still failing / caveats
- **The PC was locked** during the desktop run, so the desktop screenshots captured the lock screen or failed (`OSError: screen grab failed`), and keyboard shortcuts cannot be delivered. Typing via UIA and clicks via Invoke worked. Re-run `e2e_desk2.py` while unlocked to get a real Notepad screenshot.
- Once, a `browser_close` timed out after 30 s ("outcome unknown") right after a login run. This happened after earlier aborted runs had left state behind, and it did not reproduce on a clean server (1.4 s). The new close-clears-flag fix means recovery is now just calling close or snapshot again.
- **Leftover from the earlier hung test, not touched:** the owner's main Notepad window still has a modified tab titled "hello from TMI". It sits in the window with about 170 user tabs, so it was deliberately not closed automatically. Close that tab by hand and choose "Don't save".
- `python` on PATH is 3.13, not the 3.11 .venv.

## Final unit run
```
.venv\Scripts\python.exe -m pytest tests/test_browser_control.py tests/test_browser_agent.py tests/test_terminal.py tests/test_terminal_stream.py tests/test_desktop_control.py -q
109 passed, 1 skipped, 1 warning in 141.93s
```
