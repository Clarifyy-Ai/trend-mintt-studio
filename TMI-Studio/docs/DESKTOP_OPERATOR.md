# Module 32: Universal Desktop AI Operator

You press a global hotkey over any Windows app. TMI works out which app and window is active, reads it with UI Automation, Windows OCR and (if you have one installed) a local vision model, and opens a small floating overlay. You then type or say what you want. TMI does the work in that app, checks the result and reports back. Everything runs locally, and every step it takes is free.

Package: `tmi/desktop_operator/`. HTTP API: `tmi/web/routes_operator.py` (`/api/v1/operator`). Overlay page: `tmi/web/static/overlay.{html,js,css}`. Tests: `tests/test_desktop_operator.py` and `tests/test_desktop_operator_api.py`.

## Modules

| Spec name | File | Notes |
|---|---|---|
| GlobalHotkeyManager | `hotkey.py` | Uses Win32 `RegisterHotKey` on its own message-loop thread. If the combo is already taken, it tries the configured fallbacks and reports which one is active. Push-to-talk works by polling for key release. A stop hotkey is registered only while the AI is acting. |
| Tray + autostart | `tray.py` | pystray menu: Open, Overlay, Pause screen access, Stop all control, Quit. Start with Windows uses the HKCU `Run` value `TMIStudio` (`--background`). It is only set when you turn it on in settings. |
| FloatingOverlayManager | `overlay.py` | A second pywebview window: frameless, always on top, draggable, compact or expanded. It is excluded from screen capture with `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)`, and hidden during a shot if that call fails. It opens on the monitor of the target app. Focus returns to that app when you dismiss it. While the AI acts, the overlay is made non-activating so it can't steal focus. |
| ActiveWindowTracker + ScreenContextBuilder | `context.py`, `uia.py` | Records the last foreground window that is not TMI, and pins it when the overlay opens. Reads the window's title, process, monitor, DPI, focused element and selected text. It walks a bounded UIA subtree: at most 150 nodes, depth 7, 40 children per container, a 4 s budget and a 2 s cache. It also reports visible text, open dialogs, the app adapter's state and optional OCR or capture. |
| ScreenCaptureManager | `capture.py` | Window shots use `PrintWindow(PW_RENDERFULLCONTENT)`, so they work even when the window is covered. Display and region shots use mss, with PIL as fallback. A region can be picked with a full-screen picker. Captures are only taken on demand. Retention is `delete_after_task` (default), `keep_24h` or `keep`. |
| OCRService | `ocr.py` | Uses the built-in Windows OCR (`Windows.Media.Ocr` via the pip `winrt-*` packages). Returns lines and words with boxes in both image and screen coordinates. OTP and verification codes are masked. |
| VisionAnalysisService | `vision_service.py` | Uses `tools/vision.py` only when an Ollama model reports the `vision` capability. Cloud vision is refused unless an approved spend `approval_id` is supplied. Otherwise it returns: "Visual understanding needs a vision model…". |
| ComputerActionEngine | `actions.py` | Observe → Plan → Permission → Execute → Observe → Verify. See below. |
| PermissionManager | `permissions.py` | Per-app grants: `ask` (default), `session` (in memory only) or `deny` (persisted). It also handles the global pause and an audit log at `<data>/desktop_operator/audit.jsonl`. Typed text is never stored, only its length. |
| ApplicationRegistry | `apps.py` | Adapters for Notepad (UIA Value/Text), File Explorer (Shell COM: folder, selection, items, navigate), Excel (COM through the window's `EXCEL7` native object model: read sheet, write cells, save), Chrome/Edge/Brave/Firefox (address bar via UIA) and creative/DJ apps (OCR plus keyboard). All other apps use the generic adapter. |
| ScreenAwareAgent | `tmi/orchestrator/agents.py` (`screen_aware`) and `tools.py` | Tools: `screen_context`, `screen_ocr`, `screen_capture`, `ui_find`, `ui_click`, `ui_type`, `ui_keys`, `app_open`, `app_switch`, `app_action`, `verify_state`, plus doc and DJ tools. |

## How the action engine works

1. **Execution order.** TMI first uses UIA patterns (Invoke, Toggle, SelectionItem, ExpandCollapse, Value for `mode=replace`, Scroll). If those don't apply, it uses the keyboard (pywinauto `send_keys` into the verified foreground window, typed in 24-character chunks). The last resort is a SendInput mouse click at the centre of a UIA rectangle or OCR box, in DPI-aware physical pixels. Before clicking, it checks which window is under that point.
2. **Refusals.** TMI refuses to act when:
   - the app is on the excluded or private list;
   - the window is blocked (UAC, Windows Security, Task Manager, terminals, regedit…);
   - the PC is locked or on the secure desktop;
   - the UIA context is older than 90 s or belongs to another window;
   - coordinates come without a `capture_id`, or the capture is older than 30 s or was taken before the window moved;
   - focus changes while typing;
   - the target is a password or OTP field (you're asked to type it yourself);
   - the keys are Win, Ctrl+Alt+Del or Alt+Tab.
3. **Approvals.** With an `ask` grant, every state-changing step shows an approval card with a preview. With a `session` grant, routine reversible steps run without asking. External or irreversible steps always show a card, even with a session grant. These include send, publish, pay, submit, delete, share, confirm, install, security or account changes, `+{DEL}`/`%{F4}`/`^{ENTER}`/`^w`, Enter or any click in messaging apps, Excel save, and opening files. When you approve, TMI re-checks that the window still belongs to the same process before acting.
4. **Agent approvals.** When an agent's action needs approval, the runtime pauses with a `confirm` card. If you approve, `execute_action` resolves that exact pending action. Agents can never approve, grant or pause anything.
5. **Stop all.** Available from the overlay STOP button, the tray, `POST /stop-all` or the stop hotkey. It cancels at the next checkpoint (typing stops mid-text), drops pending approvals, revokes session grants, cancels HANDOFF confirms, turns off the desktop-control allow-session setting and cancels tasks started from the overlay.
6. **Verification.** Before and after acting, TMI compares the window title, element value, toggle state, selection state and a hash of the focused element. It can also check an `expect` condition: `title_contains`, `value_contains` or `ocr_contains`. UIA updates lazily, so it re-observes up to 3 times before reporting "not verified".

## Overlay

Press **Ctrl+Shift+Space** (fallbacks: Ctrl+Alt+Space, then Ctrl+Shift+F12) over any app. The overlay offers:
- a context chip, for example "Notepad — notes.txt";
- **Read screen** (UIA + OCR), 📷 to attach a window screenshot and ⬚ to select a region;
- three modes: **Ask about screen**, **Do it on screen** (Screen-Aware agent, `mode=single`) and **Full task** (orchestrator `auto`);
- a mic. Hold **Ctrl+Alt+Shift+Space** for push-to-talk. Speech goes through local faster-whisper via `/api/voice/transcribe`. Spoken "approve/deny/stop" goes through `/api/voice/mode/interpret`, and the card is read aloud first;
- approval cards, task progress and the result;
- an "Allow routine steps in <app>" toggle, Pause and Stop all;
- a red **"AI is controlling your computer"** banner with STOP while TMI acts.

The overlay gets its own one-time bootstrap link, because pywebview windows don't share cookies. That link gives it an HttpOnly session cookie, and it calls only the guarded local API. Text read from the screen is never pasted into the agent's request. The agent reads it through tools, and the runtime marks that output as untrusted.

**Why the default hotkey is Ctrl+Shift+Space.** Windows let us register Ctrl+Space, but globally it would take that key away from VS Code IntelliSense, IME switching and in-app voice push-to-talk.

## API (`/api/v1/operator`, local session required)

| Method | Path | What it does |
|---|---|---|
| GET | `/status` | Engine state, pending approvals, target chip, hotkeys, overlay, tray, OCR, vision, monitors, DPI |
| GET | `/context?hwnd=&ocr=&capture=&tree=&max_nodes=` | Screen context |
| GET | `/windows`, POST `/target {hwnd}` | Choose the target window |
| POST | `/capture {scope: window\|display\|region, hwnd?, region?, monitor?}` | Capture. Display and region shots are refused if an excluded app is visible in the area. |
| GET | `/captures`, `/captures/{id}/image`; DELETE `/captures` | List, view or delete captures |
| POST | `/capture/region-pick`, `/capture/{id}/crop {region}`, `/capture/region-cancel` | Region picker |
| POST | `/ocr {capture_id? \| scope…}`, `/analyze {capture_id, question, approval_id?, provider?}` | OCR or vision |
| POST | `/act {action, hwnd?, ref/context_id \| name/control_type/automation_id \| text_match \| x,y+capture_id, text, keys, mode, op, args, expect}` | Run an action |
| GET/POST | `/approvals`, `/approvals/{id} {decision}` | Owner approvals |
| POST | `/ask {text, mode: ask\|do\|task, capture_id?}` → orchestrator task; GET `/tasks` | Hand work to the orchestrator |
| POST | `/stop-all` | Kill switch |
| GET/POST | `/permissions`, `/permissions {app, mode}`, `/permissions/pause {paused}`, GET `/audit` | Permissions and audit |
| GET/PUT | `/settings` | hotkey, ptt_hotkey, stop_hotkey, hotkey_fallbacks, overlay, tray, keep_running_in_background, start_with_windows, capture_retention, excluded_processes/titles, default_grant, approved_dirs |
| GET | `/apps` | Adapters and their operations |
| POST | `/overlay/show\|hide\|mode` | Control the overlay window |

## Privacy defaults

Some apps are never read, captured or controlled:
- **Processes:** password managers (1Password, Bitwarden, KeePass, LastPass, Dashlane, Enpass, NordPass, RoboForm, Keeper, Proton Pass), authenticators, anything matching `bank` or `wallet`, Exodus, Ledger Live, consent/CredentialUIBroker/LogonUI/LockApp/SecurityHealth/winlogon.
- **Window titles:** UAC, Windows Security, credential prompts, "Sign in…", password manager, net/online banking, "bank", PayPal, crypto wallet.

The system list from `desktop_control.is_blocked` also applies. Windows that DWM has hidden (cloaked UWP windows) are ignored. You can edit both lists in settings.

## DJ / mixer apps ("mix the songs")

DJ software draws its own UI (decks, waveforms, knobs), so UIA sees almost nothing in it. When the active app is a DJ mixer, the Screen-Aware agent uses the free local `dj_render_mix` tool (from `tmi.tools.dj_mix`, also given to the Creative agent). It builds a beatmatched, phrase-aligned, -14 LUFS mix from your track files and verifies it. It does not drag faders it cannot see. The agent then offers to open the result with `app_open(path=…)`.

The DJ tools can read files from the data folder, from your `approved_dirs` setting (for example your Music folder) and from any files attached to the run. Inside the DJ app itself, TMI can read labels such as track names and BPM with OCR, press the app's keyboard shortcuts and click OCR-located text. Understanding knobs and waveforms visually needs a vision model.

## Real Windows E2E (2026-11-30, Windows 11 Pro 26300, PC unlocked)

Machine: one monitor, 1920×1200 at 125% (120 DPI). The process runs DPI-aware (per-monitor v2).

| Check | Result |
|---|---|
| Global hotkeys | Ctrl+Shift+Space, Ctrl+Alt+Shift+Space (PTT) and Ctrl+Space all registered (no OS conflict). Conflict fallback is covered by unit tests. |
| Real Ctrl+Shift+Space over Notepad (full desktop app) | Overlay shown in about 0.4–1.4 s. It is topmost, has capture affinity `0x11` (not present in a raw screen grab), its page connected with its own session, and the chip read "Notepad — tmi_overlay_e2e.txt - Notepad". Hide returned focus to Notepad. The tray was running. |
| Notepad context | 123–136 UIA nodes in about 2–3 s (owner window with about 170 tabs). Quality: good. The focused Document was found, the adapter read the text, and a modal "Keep unsaved changes?" dialog was detected. |
| OCR | Notepad window via PrintWindow: 20–30 lines in about 0.4–0.6 s, and the document text was found. |
| Approved typing | `type` asked first, then ran by keyboard after approval: verified. `click` on Edit menu used `uia_invoke`: verified. OCR `text_match` click landed on "Hello from TMI.". |
| Stop-all mid-typing | A 3000-character type was cancelled after about 80–95 characters. Engine re-armed; session grant revoked. |
| Save + read-back | Adapter `write_text`, then Ctrl+S (approval): the file on disk matched. Our own tab was closed (Ctrl+W after saving). The owner's other tabs were never touched and the Notepad process was never killed. |
| Cross-app workflow | Notepad text → xlsx → opened in Excel (approval) → Excel adapter `read_sheet` returned the same rows → workbook closed and Excel quit. |
| File Explorer | 150 nodes in about 3 s; Shell COM returned the exact folder path. |
| Chrome | 36–37 nodes in about 1 s; address-bar URL read. |
| Edge / VS Code | Not running during the test. VS Code (Electron) and Edge are expected to behave like Chrome (good UIA chrome, partial page content). |
| Display capture privacy | A display shot was refused because a Chrome window with an excluded title (sign-in/bank pattern) was visible. This is the intended behaviour. |
| Vision | Ollama only has `qwen2.5:7b` (capabilities: completion, tools; no vision), so TMI reports that a vision model is needed. |

### Which apps expose good UIA and which need OCR or vision

- **Good UIA:** Notepad (Win11), File Explorer, Chrome/Edge browser frame and address bar, Excel ribbon and frame (cells via COM), Office, Settings-style WinUI apps, VS Code chrome.
- **Partial:** web page content inside Chrome/Edge (prefer TM Browser/Playwright), Electron app content, the Excel grid (use the COM adapter).
- **Poor, needs OCR + keyboard (vision for visual meaning):** DJ software (VirtualDJ, Serato, rekordbox, Traktor, Mixxx), DAWs (FL Studio, Ableton), OBS, DaVinci Resolve, games, Photoshop canvases, any custom-drawn or GPU-rendered UI.

## Limitations (honest)

- UAC, login and the secure desktop are never automated, and nothing happens while the PC is locked.
- In-app modal dialogs (WinUI `ContentDialog`) take keyboard input. The context reports them; TMI answers them only through an explicit action.
- Notepad virtualises its tab list: only about 50 tabs are exposed through UIA, and context walks cap containers at 40 children.
- A blocking UIA call can't be interrupted mid-call. Stop all takes effect at the next checkpoint (typing chunk or step).
- Overlay opacity below 1.0 uses a layered window and can render black with some WebView2 drivers, so the default is 1.0.
- Region select needs the desktop window. Through the API you can crop a display capture with `/capture/{id}/crop`.
- Fader and knob control in DJ apps is not attempted without a vision model. "Mix the songs" is done with `dj_render_mix` on the track files.

## Dependencies

`pip install --use-feature=truststore mss pystray winrt-runtime winrt-Windows.Media.Ocr winrt-Windows.Graphics.Imaging winrt-Windows.Storage.Streams winrt-Windows.Globalization winrt-Windows.Foundation winrt-Windows.Foundation.Collections`

pywinauto, pywin32, Pillow and pywebview are already installed. Every module degrades with a clear message when one of these is missing.
