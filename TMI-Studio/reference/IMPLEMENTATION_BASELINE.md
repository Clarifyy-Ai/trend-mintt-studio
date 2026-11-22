# TMI Studio v1 implementation baseline

Date: 2026-11-22. This baseline describes the source and installed 0.4.11 build
before the three new v1 implementation prompts were applied. It is a status
record, not an acceptance certificate.

## Inputs and precedence

The repository contains `reference/TMI_STUDIO_SPEC.md`,
`reference/PRODUCTION_PROTOCOL.md`, `reference/MASTER_SYSTEM.md`, Episode 001
script/research/source/QC material, and the preserved Episode 001 Python
pipeline. `docs/MASTER_PROMPT_GAP_AUDIT.md` lists the current acceptance gaps.
Some historical reference documents conflict: `MASTER_SYSTEM.md` mentions a
different narrator and regional Telugu. The owner's later direct instructions
require standard spoken Telugu and Bharadwaj (`RoLT1qx7XJRXxWSIG5hS`) with
`eleven_v4`; those take precedence.

## Implemented

- Windows Python 3.11 Tkinter desktop application, SQLite state, local project
  files, FFmpeg/FFprobe rendering utilities, bundled brand assets, and a
  PyInstaller onedir executable.
- Separate agent conversations, project context, bounded OpenAI/Gemini tool
  calls, typed tool permissions, and background chat/production queues.
- Cost approvals, budget ledger, masked local `.env` configuration, and a
  private-only YouTube upload guard. No automatic publishing.
- One approved Tavily/Serper source search, source/evidence review, an
  OpenAI/Gemini source-bound Telugu script draft, and one ElevenLabs narration
  draft, each gated and kept pending review.
- A reviewed-media renderer, local video editing (trim, split, merge, vertical
  crop, resize, speed, logo, owner-provided subtitles), QC with full decode in
  the chat editor, and a mock Episode 001-shaped end-to-end fixture.
- Agent and production tests: the last full 0.4.11 run passed 99 tests in
  212.34 seconds. The installed executable launched with an isolated profile.

## Partial or missing

- One chat message cannot drive a complete new documentary from topic through
  verified research, licensed visuals, narration, three standalone Shorts,
  final render, and editorial QC. Source and rights review remain manual.
- Source search results are unverified leads. Automated source retrieval,
  passage matching, contradiction analysis, and independent factual
  verification are incomplete.
- The active renderer depends on supplied and approved media. Generalized
  visual selection, image/video generation, music/SFX production, standalone
  Short narration, and full Episode 001 quality matching are unproven.
- PDF/audio attachment intelligence, in-app video preview, broad editing tools,
  advanced scene canvas, dashboard, comprehensive integrations, plugin/MCP
  management, and project import/export are incomplete or absent.
- Current renderer and manifest expect five or six Shorts. The new prompt's
  three-Short example is therefore blocked until count handling is generalized.

## Providers and costs

OpenAI, Gemini, ElevenLabs, Tavily, Serper, Wikimedia Commons, Kling, and
Runway have adapter shapes or limited live paths. Only OpenAI, Gemini, and
ElevenLabs have read-only account checks exposed in the UI. Paid providers
have mock/fake-transport coverage; no paid owner-account acceptance run has
been performed. Model availability and pricing must be checked before any
paid generation. The default episode ceiling is ₹5,000, but an estimate is
not proof of the eventual provider charge.

## Rendering and packaging

Local FFmpeg edits and mock rendering have real media tests. The supplied
Episode 001 reference is an external quality benchmark, not an output
reproduced by this app. A 10–12-minute new approved-media run has not been
validated. PyInstaller 0.4.11 was smoke-tested on Windows 11 with Python
3.11.16 and FFmpeg; the installed filename remains `TMI Studio 0.4.8.exe` for
shortcut compatibility. The Windows profile lives under
`%LOCALAPPDATA%\TrendMinttStudio`.

## Security and environment assumptions

The owner's existing database was copied to `data/backups/` before v1 schema
work. Code changes must preserve conversations, projects, and `.env`. API
credentials are currently local `.env` values, not a Windows credential
vault. No model-generated shell command is executed. Local attachment
copies are conversation-scoped, but PDF/audio content inspection is limited.
The build assumes writable local profile storage, bundled or PATH FFmpeg,
Pillow with Telugu shaping support, and internet access for live providers.

## Acceptance still required

Run the updated suite and a clean packaged-app smoke check; test connection
checks with the owner's configured accounts without generating content;
complete owner review of Telugu, research, licensing, visual frames, and audio
before any real episode can be called publishable. No live paid call or upload
may be inferred from a mock test.
