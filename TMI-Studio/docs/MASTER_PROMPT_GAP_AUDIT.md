# Autonomous video agent: current acceptance audit

## 2026-11-21 implementation update

The main chat now has a bounded live tool-calling loop for OpenAI and Gemini.
It can validate and execute local tools to list/create/open/inspect episode
projects, bind project context to a conversation, save and inspect a documentary
plan, inspect an attached video or an owned job, estimate the local budget, and
queue a supported video edit. Model-supplied arguments pass typed
schemas and tool permissions; execution is recorded per conversation. One
approved chat request allows at most two provider turns and three local tool
calls in the first turn. It cannot run model-generated Python or shell commands.
The tool loop has been tested with fake provider transports, not a paid account.

Chat history and local file attachments are now isolated by conversation. Old
agent messages migrate to a **Previous chat** conversation. Image dimensions and
plain-text attachments can be summarized for the model; PDF and audio files are
stored locally with metadata only. The user can switch conversations and attach
reviewed SRT subtitles or a PNG logo to a video project.

The versioned video editor now handles one combined request to trim a source,
crop/reframe to a vertical Reel, add the supplied or brand logo, and burn an
attached SRT. It also handles an explicit keep range, splitting at a specified
time into two validated files, and merging an explicitly attached second clip.
Real FFmpeg tests validated the exports and preserved originals. This remains
a supplied-subtitle workflow, not speech transcription or automatic selection
of interesting segments.

The documentary plan saves requested topic, duration, voice and Short count,
then inspects actual stage files and approvals. It reports the next blocker.
A three-Short plan is flagged as incompatible with the current reviewed renderer,
which expects five or six. The plan itself does not search, draft, narrate, or
render.

Chat can request the existing live Tavily/Serper source search, source-bound
OpenAI/Gemini Telugu script draft, and Bharadwaj ElevenLabs narration draft.
Each produces a conversation-specific pending approval with its cost ceiling.
The owner can approve and queue that specific job in chat; the job reports its
actual result back to the same conversation. Research results remain unverified
leads; script and narration remain review drafts. The source bundle and spoken
script still require explicit editorial review between these stages.

Jobs now record work-unit progress, support queued cancellation and cooperative
running cancellation, and mark work interrupted after a restart. Local video
edits can be manually retried; paid jobs cannot reuse an old spend approval.
An active FFmpeg or provider call cannot be interrupted in the middle of that
call. The chat rail shows the current job and stop/retry actions.

The owner-supplied master prompt asks for one chat that can create and edit many
types of videos, run production tools in background jobs, and return validated
files. This report records the implementation that has actually been exercised.

## Architecture in use

| Component | Current implementation |
| --- | --- |
| Desktop UI | Local Tkinter app with agent chat, video attachment, project selection, production and review pages. |
| State | SQLite agents, messages, approvals, costs, and queued jobs; project files and versions in a stable local profile. |
| Workers | Separate interactive and production job lanes; chat remains responsive during FFmpeg work. |
| Providers | Configurable OpenAI, Gemini, ElevenLabs, Tavily, Serper, Wikimedia Commons, Kling and Runway adapters. Only OpenAI, Gemini and ElevenLabs have read-only account checks in the UI. |
| Media | FFmpeg render and edit utilities; source-bound reviewed episode renderer; Noto Telugu and RAQM/FriBiDi support. |
| Safety | Local `.env`, masked credentials, spend approvals, budget gate, source/claim review and licence records. |

## Working chat video edits

After attaching a video, ordinary chat language can remove a time range, trim
the first N seconds, keep the first N seconds, resize to supported dimensions,
change speed between 0.5x and 2x, and extract audio. Each edit makes a new
version. The original remains intact. The app validates the result with FFprobe
and a full FFmpeg decode before reporting success in chat. Unsupported scene,
cinematic, music and subtitle requests receive an explicit limitation message.

The supplied `final_video_upload_1080p.mp4` was tested without a provider call:
the app produced a five-second 1920x1080 H.264/AAC version, then a four-second
follow-up version from that active project. Both passed stream, duration and
full-decode checks. The 188,509,530-byte source remained unchanged. This proves
those two edit flows, not the complete editing list in the master prompt.

## Production stages available

The separate documentary workflow can create a local project, run one approved
Tavily/Serper source search, review sources and evidence-labeled claims, request
a capped OpenAI/Gemini Telugu script draft, approve the script, request one
Bharadwaj eleven_v4 narration draft, review Commons asset candidates, import
licensed scene and Short media, apply supported timeline changes, render reviewed
media, and run recorded QC. Paid stages were tested with fake transports only.

## Acceptance blockers

- A single chat request can create and inspect a real production plan, but
  cannot yet produce a new finished documentary end to end. Research, script,
  narration, visual selection, licensing and editorial review remain separate
  steps.
- Natural-language editing now supports the six original operation families,
  explicit split/keep-range/second-clip merge, and a combined vertical crop,
  logo, and owner-supplied SRT burn. Scene replacement, transitions, color
  effects, music replacement, noise reduction, and automatic subtitle
  generation are not wired.
- Voice input, drag-and-drop media, and an in-app playing video preview are not
  implemented. The current chat opens media in the system player.
- Gaming highlight detection, multilingual production and broad image/video
  generation are not integrated into an automated pipeline.
- Cancellation and retry are cooperative/manual and limited to safe local work;
  paid-task recovery, storage cleanup, and granular FFmpeg progress need more
  work. Completed edited exports have QC; visual captions,
  black-frame semantics and perceptual audio sync still need review.
- No live paid provider request or full 10–12-minute approved-media run has
  been executed on this machine. The supplied reference video's style is a
  target, not a verified output of the app.

Production ready under the owner's master prompt requires these blockers to be
implemented and tested. The current build is a functional test build.
