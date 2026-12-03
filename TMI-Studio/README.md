# Trend Mintt Studio

Local desk for a Telugu documentary package: a 10–12 minute 16:9 film, 5–6 vertical shorts, thumbnails, metadata, a QC report, and a cost ledger. The owner chats with agents and can add more. Paid APIs stay closed until an approval and the budget both allow the call.

This copy defaults to **mock** mode. Mock mode does not open a network connection. The Jagannath Temple film it builds is an unverified template: drawings, not photographs, and a tone, not speech.

## Run it

Windows 10/11: install Python 3.11 and FFmpeg, then double-click `setup.bat` and `run_tmi.bat`.

```powershell
winget install --id Gyan.FFmpeg --exact --source winget
```

Open a new PowerShell window after winget updates PATH. If the standard `py` launcher is unavailable but `uv` is installed, `setup.bat` uses `uv` with Python 3.11. CLI commands can also go through the Windows launcher:

```bat
run_tmi.bat doctor
run_tmi.bat providers
run_tmi.bat episode run jagannath-temple --topic "Jagannath Temple, Puri" --mode mock --approve-visuals
```

The mock run is offline and costs nothing. It is a systems test, not publishable content. See `docs/IMPLEMENTATION_STATUS.md` for the exact live-pipeline gaps.

For a new topic, the Episode board can run one approved Tavily or Serper research
search and save unverified source candidates. This is an early live stage, not a
complete automatic episode workflow. Review the sources before using their claims.

Linux, from this folder:

```bash
./setup.sh
./run_tmi.sh
```

`run_tmi.bat` and `run_tmi.sh` open the desktop window.

## Web app (0.6.0)

Start the web UI (opens a desktop window; the server listens on 127.0.0.1 only):

```bat
run_tmi.bat web
python -m tmi web
```

Or run `TMI Studio.exe` from the built `dist-web\TMI Studio\` folder. To build it:

```powershell
.venv\Scripts\python.exe -m pip install --use-feature=truststore pyinstaller
.venv\Scripts\python.exe -m PyInstaller "TMI Studio.spec" --noconfirm --distpath dist-web --workpath build-web
```

Assemble the complete Windows folder before testing or building an installer:

```powershell
.venv\Scripts\python.exe tools\assemble_windows_release.py
.venv\Scripts\python.exe tools\assemble_windows_release.py --check
```

Run the executable in `dist-web-complete\TMI Studio\`. The raw `dist-web` build
may lack FFmpeg and the FriBiDi DLL needed for Telugu rendering.

The downloadable installer is `releases\TrendMinttStudio-Setup-<version>.exe`
(Start menu shortcut, desktop shortcut, uninstaller). `BUILDING.md` covers a
local build and the GitHub Actions release.

Browser features need Chromium for Playwright:

```powershell
python -m playwright install chromium
```

If pip fails with SSL/certificate errors behind a corporate proxy or antivirus,
add `--use-feature=truststore` to the `pip install` command.

Free local AI with Ollama (used as a fallback when no paid key is set or a call fails):

```powershell
winget install --id Ollama.Ollama --exact --source winget
ollama pull qwen2.5:7b
```

See `docs/USER_GUIDE.en.md` for each mode and the "Not yet verified" list.
## Voice, vision, memory, schedules, desktop (0.6.0)

- **Voice**: the mic button in the composer records speech and puts the text in the box
  (Settings > Voice & desktop can send it automatically). Each reply has a speaker button.
  Paid voices (OpenAI/Gemini speech-to-text, ElevenLabs/OpenAI speech) ask for approval;
  without keys it uses local faster-whisper (`pip install faster-whisper`) and the free
  Windows voice (English only).
- **Vision**: attach an image and ask about it in Auto chat, or type "describe ..." in Image mode.
  Without a key it uses a local Ollama vision model (`ollama pull llava`).
- **Memory**: say "remember that ..." and it is saved (secrets are refused); relevant memories
  are added to each Auto turn. Manage them in Settings > Memory (search, edit, pin, delete, off switch).
- **Telugu**: write in Telugu and the agent replies in Telugu.
- **Schedules**: Settings > Schedules, e.g. "every day at 8am". Runs appear in a "Scheduled" chat.
  Max cost 0 means free local AI only; paid tools and desktop actions still wait for you.
- **Desktop control** (needs `pip install pywinauto`): the agent can read windows and, after you
  confirm each step, click/type/launch apps. "Allow desktop control this session" skips the
  confirms until restart (off by default).

## Commands

```bash
python -m tmi doctor
python -m tmi providers
python -m tmi configure --non-interactive
python -m tmi agents list
python -m tmi agents create --name Desk --provider gemini --context notes --prompt "Do not invent sources."
python -m tmi chat --agent Producer --message "/produce jagannath-temple"
python -m tmi episode run jagannath-temple --topic "Jagannath Temple, Puri" --mode mock --approve-visuals
python -m tmi acceptance jagannath-temple
python -m tmi costs --episode jagannath-temple
python -m tmi youtube-upload jagannath-temple --privacy private --approval APPROVAL_ID
```

`youtube-upload` refuses every privacy value except the literal `private`. It is not part of `episode run`.

Chat and rendering use two job lanes. `/produce` queues the film and returns. It does not wait for FFmpeg.

The Agent chat can also attach a local video and run real versioned edits from
plain language: remove a time range, trim the start, shorten to a duration,
resize, change speed, or extract audio. A production job renders the edit and
validates the output before posting its path back in chat. Other editing
requests are reported as unsupported. See `docs/MASTER_PROMPT_GAP_AUDIT.md`.

## Secrets

Keys live only in `.env`, written by `tmi configure` or the Settings page. `.env` is gitignored. Logs and the window mask values. `.env.example` has empty fields.

## Docs

- [English guide](docs/USER_GUIDE.en.md)
- [Telugu guide](docs/USER_GUIDE.te.md)
- [API setup](docs/API_SETUP.md)
- [Troubleshooting](docs/TROUBLESHOOTING.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Acceptance](docs/ACCEPTANCE.md)

## Tests

On Windows, run `test_windows.bat` from this folder. It runs the complete suite
with the Tkinter GUI tests in separate Python processes because this Windows
Tcl/Tk installation has intermittently crashed when those tests share the long
core-suite process. A failing group returns a nonzero exit code.

On Linux, run `python -m pytest -q` from the environment created by `setup.sh`.

Tests use mock providers and fake HTTP transports. They do not call OpenAI, Gemini, ElevenLabs, or YouTube.
