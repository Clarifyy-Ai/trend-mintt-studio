# TMI Studio v0.6.0: browser and computer verification

Date: 2026-11-22 (IST). This report describes the source tree, not an accepted production release.

## What was checked

- Browser control uses a headed persistent Playwright Chromium context, a dedicated worker thread, URL checks that reject private and local destinations by default, bounded page snapshots, and a direct user handoff for passwords, OTPs and CAPTCHAs.
- The browser agent plans one action at a time from a fresh snapshot. It asks for an explicit affirmative answer before recognized posting, sending, buying, deleting and similar actions. A blank or ambiguous answer is denied.
- Direct browser tools now reject typing into password, OTP, payment and similar fields; those values use the handoff. Snapshots mask those field values. Direct irreversible clicks, composer submissions and Enter presses require confirmation. A target is rechecked immediately before click or type.
- Native desktop control uses pywinauto UI Automation when installed. Short-name launches are allowlisted; protected system and security windows are blocked. State-changing actions require an explicit affirmative answer by default. Control refs and keyboard actions are tied to a revalidated snapshot window.

## Tests actually run

| Command | Result | Scope |
| --- | --- | --- |
| `.venv\Scripts\python.exe -m pytest -q tests\test_browser_control.py tests\test_browser_agent.py` | **37 passed in 182.18 s** | Pure policy tests and local fake HTTP pages through Playwright Chromium. Run outside the restricted loopback sandbox. |
| `.venv\Scripts\python.exe -m pytest -q tests\test_desktop_control.py tests\test_terminal.py` | **63 passed, 1 skipped in 13.37 s** | Desktop fake backend and terminal tests. The skipped case is the opt-in real Notepad desktop test. |

No external website, account, message, publication or payment action was performed. No real Notepad, Excel, Chrome or File Explorer desktop session was controlled. Browser-agent `finish` can still report a model summary without independently proving that the requested external action succeeded; the step log and final screenshot are evidence to review, not proof of completion. Login detection is explicitly best-effort because disappearance of a login form is not authentication proof.

## Release status

Browser and desktop code paths are **implemented but externally unverified**. A clean Windows interactive-session test is still needed for actual app control, login handoff, popup/download behavior, user takeover, and verified external-action outcomes. These checks must use owner-authorized test accounts and exact action approval.
