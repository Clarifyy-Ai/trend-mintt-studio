# Using Trend Mintt Studio

The mock path makes a local test package: a 10–12 minute 16:9 film, 5 or 6 vertical shorts, thumbnails, metadata, QC, and a cost ledger. It uses placeholder imagery and tone audio and is not publishable. The live path currently supports reviewed research and a source-bound script draft; later production stages require reviewed inputs.

## Install

On Windows, run `setup.bat`, then `run_tmi.bat`. You need Python 3.11 or newer and FFmpeg on PATH.

For the packaged Windows build, keep the `.exe`, `_internal`, `assets`, `brand`,
`config`, and `tools` together in one folder. Double-click the `.exe`; Python
and FFmpeg are bundled with that build. From version 0.4.7, projects and the
local `.env` persist at `%LOCALAPPDATA%\TrendMinttStudio`, so later test
versions can use the same profile. Earlier test builds stored them beside the
`.exe`; copy an earlier `.env` and `data` folder into that profile if needed.

On Linux or macOS, run `./setup.sh`, then `./run_tmi.sh`.

`python -m tmi doctor` prints the Python version, whether FFmpeg is visible, and which keys are set. It does not print the keys.

## The window

The left bar includes the Episode board, Source review, Agent chat, Jobs, Assets, Approvals, and Manage connections.

**Agent chat.** Pick an agent and type. A mock reply is labeled `[mock · provider · model]` and says no sources were retrieved. `/produce jagannath-temple` queues the film and returns at once. The reply names the job id. Encoding does not start until the visuals are approved.

To edit an existing video, use **Attach video** in Agent chat and confirm that
you may edit it. Then say, for example, “Make this video 30 seconds,” “Trim
first 15 seconds,” or “Remove the portion between 30 and 45 seconds.” The
result is a new version in the local profile. A completed export appears in
chat with a clickable path after stream and full-decode QC. The original stays
intact. The project selector restores prior edit context. Scene replacement,
music, subtitle and cinematic requests are explicitly unsupported for now.

**Agents.** Five agents are created the first time the desk opens: Producer, Research, Telugu script, Picture, and QC. Create another with a name, OpenAI or Gemini, a context label, and a system prompt. Leave the model id blank to use the id in `tmi providers`.

**Episode board.** Create a local project without generating media. You can request one approved Tavily or Serper search, review its source leads, and request a capped OpenAI or Gemini script draft. Drafting runs in the production job queue. The Jagannath mock run remains a separate test path. `publish_ready False` means the package is not ready to publish.

**Source review.** Import search leads or start manually. Open each original URL, record the organisation and an exact passage, then add claims with evidence labels and source IDs. Save and approve the bundle. Changing it later invalidates the prior review for paid scripting. The model draft is saved under `data/episodes/EPISODE_ID/drafts/script/`; it is not an approved script.

**Bharadwaj voice.** On the Episode board, open **Review script** and read the
spoken Telugu text before approving it for voice. **Request voice cost** shows
a provisional local authorization ceiling; check your ElevenLabs account for
its actual rate before granting it in Approvals. **Narrate after approval**
queues an ElevenLabs `eleven_v4` job. Draft audio and provider-aligned subtitles
are saved under `data/episodes/EPISODE_ID/drafts/voice/` for review. Eleven v4
supports at most 10,000 characters in one API request; longer scripts must be
split and reviewed separately. Standalone Short voice tracks remain manual
imports.

**Asset review.** Select an episode with a reviewed scene plan. Use the file
pickers to map each scene to an image, reviewed source ID, and licence ID;
then import narration, provider-aligned subtitle JSON, and five or six Short
beats with their own shots, narration, and cues. The readiness indicator shows
what is still missing. Importing files records your attribution decisions; it
does not independently verify a licence or watermark.

For Wikimedia Commons images, choose a scene and search in the Commons card.
Open a candidate's original file page, review its licence and attribution,
check the image for watermarks or stamped text, and make sure that file page is
a reviewed source in Source review. Select its source and licence IDs before
**Import reviewed image**. The app saves a credit line in `source_list.md`.
Machine-readable Commons metadata is only a lead; it can be incomplete.

**Scene editor.** Move or trim clips, save a draft, then use **Apply to render
inputs** if the changes should affect the next render. Applying edits requires
new content review before rendering.

**Approvals.** Spend requests and the content grant are listed here. Grant does not call an API by itself. The contact sheet is the stills you are approving. They are drawings. The words on them say they are not photographs.

**Costs.** Every stage writes a ledger line. Mock lines are $0. The header is recorded spend against the budget.

**Manage connections.** Mode, budget, and keys. A saved key is shown masked. Saving writes `.env` and reloads the settings. OpenAI, Gemini, and ElevenLabs connections can be tested before selecting a model.

## A mock package from the terminal

```bash
python -m tmi episode run jagannath-temple --topic "Jagannath Temple, Puri" --mode mock --approve-visuals
python -m tmi acceptance jagannath-temple
```

The film is `data/episodes/jagannath-temple/renders/long.mp4`. The handoff folder is `data/episodes/jagannath-temple/package/`.

Read the script before you believe it. Every claim is unverified. The research file has no URLs. The voice track is a tone, not a person speaking. `publish_ready` is false on purpose.

## Bringing your own files

```bash
python -m tmi import jagannath-temple --kind narration --file my-take.wav --licence "Recorded by me" --source "Local microphone"
```

Empty licence text is rejected. The desk will not invent a licence.

## A live call

1. Set the key in Settings.
2. Set mode to `live` and, if you intend a live episode command, allow live run.
3. Ask for a spend approval. The amount is an estimate.
4. Grant it on the Approvals page.
5. Only then does the client open a socket.

If the provider returns an error, the desk shows the error. It does not substitute a made-up paragraph, picture, or clip.

Live research and script drafting are separate review stages. The Episode board shows the cost estimate before a script approval is granted. Both stages require a matching stored spend approval; a model draft never starts narration or rendering. The CLI equivalents are `episode research-request`, `episode research-live`, `episode sources-template`, `episode sources-approve`, `episode script-request`, and `episode script-live`.

## YouTube

Uploading is a separate command, and only private:

```bash
python -m tmi youtube-upload jagannath-temple --privacy private --approval APPROVAL_ID
```

`public`, `unlisted`, a blank value, and any other spelling stop before any request. You still need a YouTube OAuth token. See `docs/API_SETUP.md`.

## Web app modes (0.5.0)

Start with `run_tmi.bat web`, `python -m tmi web`, or `TMI Studio.exe`.
Everything runs on your PC; the server only listens on 127.0.0.1.

- **Auto chat** — describe a goal; the agent plans and calls tools one step at
  a time, showing progress live. Paid or risky steps pause for your approval.
  Press Cancel to stop a run.
- **Image** — generate or edit images with OpenAI or Gemini. Results appear in
  the media list.
- **Video** — text/image-to-video with Runway or Kling. Jobs run in the
  background; check, cancel or retry them in Jobs.
- **Research** — web search and page reading; results are sources to review,
  not verified facts.
- **Code workspace** — open a folder, browse and edit files. AI edits arrive as
  proposals you accept or reject; Undo reverts a saved change.
- **Terminal** — commands are proposed first, rated low/medium/high risk, and run
  only after you approve. Dangerous commands (e.g. wiping disks) are always
  blocked. Output is trimmed and secrets are redacted.
- **Browser** — the agent drives a Chromium window (Playwright). It never types
  passwords, OTP/2FA codes or card numbers: a pop-up asks you, and your input
  goes straight into the field without being shown to the AI. If a CAPTCHA
  appears, you solve it yourself in the window, then continue.
- **Connectors / MCP** — add MCP servers (GitHub, Gmail, Drive, Calendar, or
  your own) and test them. Most need Node.js (`npx`) or Docker installed.
- **Settings** — switch **mock** (offline, free) or **live** (real paid API
  calls); set the budget limit; add provider keys; set the Ollama URL/model.
  When no paid key works, the local Ollama model is used as the fallback brain.

### Safety and approvals

Paid calls need live mode, a granted approval, and room in the budget. Terminal
commands, file edits and risky browser actions need your click. Pending items
are listed under Approvals.

### Not yet verified

- No real paid provider calls have been made in testing (mock/fakes only).
- Kling authentication is untested against the real service.
- Connectors need Node.js or Docker and the server's own credentials.
- Automating Instagram (or similar sites) may break their Terms of Service;
  use at your own risk.
