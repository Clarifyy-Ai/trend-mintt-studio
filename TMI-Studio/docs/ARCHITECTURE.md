# Architecture

Trend Mintt Studio is one Python package, `tmi`, plus FFmpeg. There is no server and no database beyond a local SQLite file in `data/`.

```
tmi/cli.py            commands
tmi/gui.py            desktop window
tmi/studio.py         wires the pieces
tmi/agents.py         agent records and chat
tmi/jobs.py           interactive lane and production lane
tmi/gate.py           approval and budget, before any socket
tmi/providers.py      live HTTP clients
tmi/youtube.py        private upload only
tmi/pipeline.py       episode stages
tmi/render.py         stills, Telugu text, FFmpeg
tmi/acceptance.py     the 20 checks
tmi/catalog.py        model ids and doc URLs checked on 2026-11-20
tmi/bank.py           unverified Jagannath Temple template
```

## Two lanes

`JobRunner` has an `interactive` lane and a `production` lane. Chat jobs and episode jobs do not share a thread. `/produce` inserts a production job and returns the id. The window keeps polling SQLite.

## Gates

`Gate.run_paid` does four things in order, and it calls the transport only after all four:

1. Provider mode is `live`.
2. The approval id is a granted spend approval for that provider.
3. The estimate is within the approved amount.
4. Spent plus estimate is within `TMI_BUDGET_USD`.

A content approval is separate. FFmpeg does not start the long film until stage `visuals` is granted. `--approve-visuals` writes that grant for a local run.

Mock stages write ledger rows with `mock=1` and `$0`. They do not pass through `run_paid`.

## Episode folder

```
data/episodes/<id>/
  episode.json  research.json  script.md  scenes.json
  timestamps.json  costs.jsonl  metadata.json
  qc_report.json  qc_report.md
  audio/  visuals/  renders/long.mp4
  shorts/  thumbnails/  package/
```

`package/` is the handoff: `LONG/`, `SHORTS/`, `THUMBNAILS/`, the script, metadata, research, costs, and QC.

## What the mock film actually is

Twelve stills are drawn with Pillow for the offline MOCK fixture only. English uses DejaVu Sans and Telugu uses Noto Sans Telugu with Pillow RAQM when available. The long mock fixture is 630 seconds at 1920×1080. Six standalone vertical mock stories are 1080×1920 and 51–59 seconds, each with an explicit hook/context/evidence/payoff/CTA plan and matching cover.

The narration file is a sine wave of the same length, with even-split cues marked `estimated_even_split_not_asr`. It is not speech and not an ElevenLabs alignment.

Research is an empty list with `retrieved: false`. Claims are `unverified`. `publish_ready` stays false.

## Live calls

The clients in `tmi/providers.py` build the documented request and return the provider body. They do not fill missing fields. A video client that gets no file URL sets `file_written` false.

`episode run --mode live` still refuses unless `TMI_ALLOW_LIVE_RUN=1`, and even then the template runner does not auto-spend a full film. Live search, speech, music, and picture calls are the provider functions, each behind its own approval. Import a file with `tmi import` when you already have the media. The licence text is required. The desk does not write "royalty-free" for you.

## What was not available

`reference/INPUTS_NOT_MOUNTED.md` lists the spec, the Episode 001 scripts, and the logo files. They were not on the build machine. This tree is the one above, not a copy of an unread spec. The render code is new. It is not a port of those scripts.

## Web layer (0.5.0)

```mermaid
flowchart LR
  EXE["TMI Studio.exe / desktop_web.py"] --> WA[tmi/webapp.py: uvicorn on 127.0.0.1 + pywebview]
  CLI["python -m tmi web"] --> WA
  WA --> S[tmi/web/server.py FastAPI /api/*]
  UI[tmi/web/static: index.html, app.js, code.js] --> S
  S --> AA[auto_agent.py] --> ST[streaming.py]
  S --> CW[code_workspace.py]
  S --> MCP[mcp_client.py]
  AA --> T[tools/: image_gen, video_gen, web_research, code_assist, terminal, browser_control, browser_agent, capabilities]
  AA --> P[providers.py: OpenAI/Gemini, Ollama fallback]
  T --> G[gate.py: mode, approvals, budget]
  G --> DB[(db.py SQLite)]
```
