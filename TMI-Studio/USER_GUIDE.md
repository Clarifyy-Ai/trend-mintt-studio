# Trend Mintt Studio

Trend Mintt Studio is a Windows desktop app for a local Telugu documentary desk. It can prepare a long film, vertical shorts, thumbnails, metadata, a QC report, and a cost ledger. It can also chat, work with documents, and, only after you approve the step, control a browser, a terminal, or the desktop.

The app runs on your computer. Its window talks only to `127.0.0.1`. It does not start a public website.

## Install

Download `TrendMinttStudio-Setup.exe` and run it. You do not install Python yourself. The installer adds a Start menu shortcut and a desktop shortcut, and it includes an uninstaller.

The program files go to `%LOCALAPPDATA%\Programs\TMI Studio`. Your projects, SQLite databases, logs, and settings stay in `%LOCALAPPDATA%\TrendMinttStudio`. Uninstall removes the program and leaves that profile in place.

FFmpeg is included for video work. Chromium for browser tools is included when the build downloaded it. If it is missing, the app tries to download it the first time you use a browser tool. The rest of the app still opens if that download fails.

Offline speech-to-text (`faster-whisper`) is not in the installer. Voice mode says so when that engine is missing.

## Your own AI key

On the welcome screen choose OpenAI or Google Gemini, pick a model, and paste your key. The app sends one short test prompt. If the provider accepts it, the key is saved in the operating system credential store and chat switches to live mode. You pay that provider. Trend Mintt Studio does not resell the tokens.

You can change the provider and model later in Settings. Empty key boxes do not erase a saved key. Mock mode remains available and does not call the provider.

The agent then uses that model’s tool calling. It can browse, read and write files you approve, propose commands, edit video with the bundled FFmpeg, and call ElevenLabs or a REST URL only after the matching approval. If a model cannot call tools, the turn returns the provider error instead of inventing a result.

## First launch

The welcome screens explain:

- what the desk is for
- what the five built-in agents will and will not do
- that paid calls wait for your approval and must fit the budget
- where optional API keys are stored
- whether FFmpeg and Chromium are present

A local test writes one row to the database and reads it back. It does not call a paid provider.

You can skip the welcome and open it again from Help. Keys you leave blank are not cleared.

## What the agents do

The first time the desk opens it creates five agents. They answer when you ask. They do not run a job by themselves.

| Agent | What it does | What it will not do |
| --- | --- | --- |
| Producer | Plans the episode and the usual 10–12 minute 16:9 film | Invent sources, dates, quotes, or licences |
| Research | Returns items the search tools actually returned | Add URLs from memory |
| Telugu script | Drafts narration | Treat an unsupported sentence as verified |
| Picture | Plans shots | Pretend a generated image is a photograph of the place |
| QC | Checks duration, frame size, Telugu text, licences, and `publish_ready` | Call a mock package publishable |

You can create more agents in the app. A new agent needs a name, a provider, a context label, and a system prompt.

## What the app will not do without you

- It will not spend money in mock mode. Mock mode returns local samples and does not open a paid connection.
- In live mode a paid call still needs a granted approval for that spend, and the amount has to fit the budget. Approving a card does not by itself place the call. The call happens only when the job you asked for runs.
- It will not type a password, one-time code, or card number. Browser tools stop and ask you to type those into the page.
- It will not run a dangerous terminal command such as wiping a disk. Other terminal commands are shown first and wait for your approval.
- It will not upload a YouTube video as public or unlisted. The upload command accepts only the privacy value `private`, and only with an approval id.
- It will not invent a licence for a file you import. Empty licence text is rejected.

If a provider returns an error, the desk shows the error. It does not replace it with a made-up paragraph, picture, or clip.

## Documentary and shorts

A full package is a 10–12 minute 16:9 film, the project's approved short count (older projects expect 5 or 6 vertical shorts), thumbnails, metadata, QC, and a cost ledger.

The mock path builds that package with placeholder pictures and a tone instead of a speaking voice. It is a systems test. `publish_ready` stays false. Read the script before you trust it: the mock research file has no real URLs.

The live path can request one approved research search and a capped script draft. Later production stages need reviewed inputs. Drafting runs in the job queue. Narration and rendering do not start from a model draft by themselves.

On the episode board you can:

- create a local project without generating media
- review source leads and record an organisation and an exact passage
- approve a source bundle before a paid script
- review Telugu narration before a voice request
- see a provisional voice cost, then grant it on the Approvals page
- map scenes to images you supply, with a source id and a licence id
- import narration, subtitles, and short beats
- edit a timeline draft and apply it only after a new content review

Wikimedia Commons results are leads. Open the file page, check the licence and the picture, and only then import it as a reviewed image.

## Other tools

- **Chat.** Auto mode plans and calls tools one step at a time. Paid or risky steps pause. Cancel stops a run.
- **Documents.** Read and create Word, Excel, PowerPoint, PDF, and Markdown on this computer. Telugu in PDFs uses the bundled fonts.
- **Video edits.** Attach a video and ask to trim, cut a range, change length, resize, change speed, or extract audio. The original file stays. The new version is a separate file after QC.
- **Code.** Open a folder. AI edits are proposals you accept or reject. Undo reverts a saved change.
- **Browser.** Playwright drives Chromium. Secrets stay out of the model transcript.
- **Desktop.** On Windows, after you allow it, the agent can read a window and, after each confirmation, click, type, or launch an app.
- **Connectors.** MCP servers for services such as GitHub, Gmail, Drive, or Calendar. Most need Node.js or Docker, which are not part of this installer.
- **Schedules.** A schedule can run at a time you set. A max cost of 0 means free local AI only. Paid tools still wait for you.
- **Memory.** "Remember that…" stores a note. The app refuses to store a secret that way.

## Data, backups, and upgrades

SQLite files live under `%LOCALAPPDATA%\TrendMinttStudio\data`. The main file is `studio.db`. The app creates the schema on first launch and applies versioned migrations on later launches. An upgrade copies the database into `backups` before it changes the schema. The original file is not deleted.

If `studio.db` is not a readable SQLite file, the app renames it to `studio.db.corrupt-<time>` and starts a new empty database so the window can open. The damaged file is kept. Restore a backup from the Database screen if you need the old data.

Logs are in the `logs` folder next to the data (`tmi.jsonl`, rotated). Help and the error screen can open that folder. A screen error is not sent off this computer.

Settings that are not secrets can sit in `.env` in the profile folder. API keys are stored in Windows Credential Manager. The installer does not ship a `.env` or a database.

## Updates

Open Updates and choose Check for updates. The app asks GitHub Releases for a newer `TrendMinttStudio-Setup-<version>.exe`. If GitHub cannot be reached, the current copy keeps working.

A newer build is downloaded only after you click Download. It is saved under your data folder and is not run until the checksum file matches. Then Install opens the installer, which asks you to confirm. Close Trend Mintt Studio first so the upgrade can replace the program files. Your profile is left in place.

You can still point `TMI_UPDATE_DIR` at a folder of installers if you do not want the app to ask GitHub.

## Video, ElevenLabs, and Supabase

Video tools (`video_plan`, `video_render`) trim, cut, join, burn text, replace or mix audio, switch between 16:9 and 9:16, and export a web, HD, vertical, or square preset. The file must already be inside the Trend Mintt data folder. Rendering uses FFmpeg on this computer and does not spend API money. Cancelling the chat run kills that FFmpeg process. Edits started from an attached chat video still use the older project editor.

ElevenLabs uses `ELEVENLABS_API_KEY` from Settings. The agent can list voices and Conversational AI agents, and it can request a signed WebSocket URL. Speaking a line still waits for a spend approval. This desktop build does not join that WebSocket or stream your microphone.

Supabase is optional. Leave it off and everything stays in SQLite. Sync copies small JSON records after they are saved locally. Primary mode reads those records from Supabase and falls back to SQLite when the network fails. The table and row-level security notes are in `supabase/`. Do not paste a service-role key into a website.

Other HTTPS APIs can be added as one REST base URL plus `REST_API_KEY`. The agent must ask before each call. See `INTEGRATIONS.md`.

## Troubleshooting

- **The window does not open.** Another copy may already be running. Use that window, or close it and start again.
- **Port 8765 is busy.** The app picks another free port on this computer. A port you set yourself, if busy, stops startup and tells you.
- **Video commands fail.** Confirm FFmpeg is listed on the welcome or diagnostics screen. The installed build carries `ffmpeg.exe` and `ffprobe.exe` in its `tools` folder.
- **Browser tools fail.** Chromium may still be downloading, or the computer is offline. The error stays on that tool. Chat and documents still work.
- **A provider call fails.** Mock mode never calls it. Live mode needs the key, an approval, and budget. The error text is the provider's error, not a substitute result.
- **Where are the files?** `%LOCALAPPDATA%\TrendMinttStudio`.

## FAQ

**Does the mock film cost money?** No. It does not open a paid connection.

**Can I publish the mock package?** No. It is placeholder material and `publish_ready` is false.

**Will an update erase my episodes?** No. Updates replace the program. The profile folder is not removed by the installer or the uninstaller.

**Are keys stored in the project folder?** No. They go to the operating system credential store.
