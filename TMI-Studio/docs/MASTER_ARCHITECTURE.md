# TMI Studio — Master Architecture (Phase 0 audit)

Date: 2026-11-29. Basis: code at commit `8b7e607` plus uncommitted work in progress. Read alongside
`reference/TMI_MASTER_PROMPT_v0.6.md` (§3) and `reference/TMI_PRODUCTION_READINESS.md`. This file
describes what the code *does*, not what prompts ask for. Packages being built concurrently
(`tmi/orchestrator/`, `tmi/documents/`) are listed as in-progress and were not audited.

## 1. Layers

| Layer | Modules | Notes |
|---|---|---|
| Desktop shell | `desktop_web.py` (frozen entry), `tmi/webapp.py` (pywebview window, free port, one-time bootstrap URL, WebView2 mic grant for own origin), `run_tmi.bat` | `run_tmi.bat` with no args still launches the **Tkinter** UI (`python -m tmi gui`); `run_tmi.bat web` / packaged exe launch the web UI. |
| UI #1 (React, current) | `frontend/` (Vite + React 18 + react-query + zustand + i18n), built to `tmi/web/dist`, served at `/app/` | Screens: Chat, Agents, Studio, Features, Ops, System. Talks to `/api/*` (legacy) via `api/adapter.ts` and `/api/v1/*` via `api/v1.ts`, events via `/ws`. |
| UI #2 (vanilla, legacy web) | `tmi/web/static/` (`app.js`, `code.js`, `timeline.js`, `voice_mode.js`, `vad.js` …) served at `/` | Still feature-complete for chat/voice/timeline; voice mode JS is shared by both web UIs. |
| UI #3 (Tkinter, legacy desktop) | `tmi/gui.py` (3,310 lines) | Kept by master prompt §3. Has its own GUI test groups. |
| Local API | `tmi/web/server.py` (`create_app`, ~76 routes), routers `routes_tasks/timeline/budget_voice/voice_mode/diagnostics/update.py`, `tmi/web/v1.py` (mounts `/api/v1/*` service packages + `/ws`) | Binds 127.0.0.1. `local_session_guard` middleware: Host pin, Sec-Fetch-Site, Origin match, session cookie/Bearer. |
| Composition root | `tmi/studio.py` (`Studio.open`: settings, `Database`, `Gate`, `JobRunner`, transports) | Everything legacy receives `studio`. |
| Model gateway (live path) | `tmi/providers.py` (OpenAI, Gemini, Ollama chat + streaming, ElevenLabs, Tavily, Serper, Wikimedia, Kling, Runway), `tmi/streaming.py`, `tmi/agent_runtime._provider_step` | This is the only path production chat uses. Ollama is fallback/direct when no cloud key. |
| Model gateway (new, unwired) | `tmi/llm/` (`router.py` cheapest-capable routing + fallback, `adapters.py` OpenAI/xAI/OpenRouter/Anthropic/Gemini/Ollama, `prices.py`, `types.py`) | `tmi.agent.studio.studio_router()` builds it but **nothing calls it**; `StudioLLM` delegates to `auto_agent._model_turn` → `providers.py`. No `ANTHROPIC_*`/`XAI_*` names in `config.KEY_NAMES`. |
| Agent runtimes | (a) `tmi/agents.py` + `tmi/agent_runtime.py` — classic chat + documentary tool registry (`run_live_agent`, `dispatch`); (b) `tmi/auto_agent.py` — "Auto" tool loop v1 (tools, pauses, run store, scheduler entry); (c) `tmi/agent/runtime.py` + `tmi/agent/studio.py` — v2 engine (policy engine, untrusted-output fencing, memory v2/skills context) that **wraps** auto_agent's tools and model turn. Default engine = `v2` (`TMI_AGENT_RUNTIME` / `<data>/agent_runtime.json`). | (d) `tmi/orchestrator/` multi-agent — in progress. |
| Tools | `tmi/tools/*` (browser_control + browser_agent [Playwright], desktop_control [pywinauto], terminal + `terminal_stream.py`, code_assist + `code_workspace.py`, image_gen, video_gen, vision, voice, voice_mode, web_research, capabilities), `tmi/mcp_client.py` (stdio + Streamable HTTP MCP) | Registered in `server.TOOL_REGISTRY` (direct owner calls `/api/tools/{name}`) and exposed to the model via `auto_agent.HIGH_LEVEL/EXTRA_TOOLS/DESKTOP_TOOLS/mcp_tools` gated by the agent's `enabled_tools` grants. |
| Memory | (a) `tmi/memory_store.py` → `<data>/memory.db` (FTS5, secret refusal, 500 cap) — used by `memory_add`/`memory_search` tools and `/api/memory`; (b) `tmi/memory/store.py` → `<data>/memory/memory_v2.db` (layered, transcripts, workstreams, extraction) — used by v2 context injection, `recall`/`search_transcripts`, `/api/v1/memory` | **Duplicate**; see §5. |
| Skills | `tmi/skills/registry.py` (installed/drafts/versions under `<data>/skills`), `/api/v1/skills` | v2 injects a skill *index* into context; there is no skill-execution tool. No repo `skills/` builtin dir exists. |
| Scheduling | (a) `tmi/scheduler.py` (`schedules.json`, 30 s tick, runs `auto_agent.run_scheduled` = real agent run, cost cap) — `/api/schedules`, `schedule_*` tools; (b) `tmi/routines/` (cron/interval/once/webhook/event triggers, approval queue, `/api/v1/routines`, public `/api/v1/hooks/{id}/{secret}`) | `RoutineEngine` is constructed in `v1.build_services` **without a runner → `_mock_runner`**; routines do not execute anything real. |
| Jobs/queue | (a) `tmi/jobs.py` `JobRunner` (interactive + production lanes over `studio.db`) — runs all chat/auto/production work; (b) `tmi/queue/` (SQLAlchemy lease-based `JobStore` + `Worker`, `/api/v1/queue`) | `tmi.queue.Worker` is started but **no handlers are registered**; it is idle. |
| Safety / approvals / budgets | `tmi/gate.py` (`run_free/run_metered/run_paid`, spend approvals in `studio.db`), `tmi/budgets.py` (app/project/episode/task/provider limits, anti-splitting), `tmi/preflight.py`, `tmi/safety/` (hard_rules → allow_rules → autoreview → budget; `approvals.build_card`), `tmi/owner_gate.py` (`ApprovalQueue` for v1 packages, persisted in `tmi.db`), per-tool pauses (terminal propose, code patch, desktop confirm, MCP ask, browser handoff) | Three approval stores: `studio.db.approvals` (spend/content), `tmi.db.approvals` (owner_gate), `routines/approvals.json`. |
| Secrets | `tmi/config.py` (`Settings.key()`, `.env` parse/write), `tmi/vault/` (Windows Credential Manager via ctypes, keyring, `.env` fallback, memory for tests), `tmi/redact.py`, `streaming.StreamRedactor` | Auto-migration `.env` → vault only when frozen or `TMI_DESKTOP=1`. `MCP_*` connector secrets stay in `.env`. |
| Storage | `<data>/studio.db` (`tmi/db.py`: agents, conversations, messages, jobs, approvals, ledger, tool_executions, universal_tasks …), `<data>/tmi.db` (`tmi/store`: SQLAlchemy+Alembic: queue_jobs, records, approvals), `memory.db`, `memory/memory_v2.db`, `tasks.db` (`task_records.py`), JSON: `schedules.json`, `connectors.json`, `routines/*.json`, `terminal/*.json(l)`, auto runs dir, `memory_settings.json`, `agent_runtime.json`; media under `episodes/ video_projects/ chat_files/ media/ …` | Data dir: `./data` (dev) or `%LOCALAPPDATA%\TrendMinttStudio\data` (packaged); overrides `TMI_DATA_DIR`, `TMI_ENV_FILE`. |
| v1 service packages (mostly mock) | `tmi/{auth,billing,box,coding,commerce,comms,machines,pages,teammates,voice,library,notifications,events}` | Docstrings state mock providers: billing, box (no host exec), coding cloud agents, commerce merchant, comms channels, machines transport, voice, auth IdP. |
| Media / documentary | `pipeline.py`, `render.py`, `effects.py`, `encoders.py`, `audio_mix.py`, `timeline*.py`, `chat_edit.py`, `media.py`, `video_qc.py`, `acceptance.py`, `reviewed_workflow.py`, `live_script.py`, `live_voice.py`, `production_*.py`, `youtube.py` (private only) | FFmpeg-based; verified for real in mock-content runs. |
| Observability | `tmi/observability/` (structlog logging, audit, metrics, OTel tracing spans), `tmi/diagnostics.py`, `provider_diagnostics.py` | v2 runtime emits spans/audit; v1 does not. |
| Packaging / update | `TMI Studio.spec` (PyInstaller) → `tools/assemble_windows_release.py` → `tools/build_installer.py` (Inno Setup `installer/TMIStudio.iss`) → `releases/TMI-Studio-Setup-<ver>.exe`; `tmi/updater.py` (local `TMI_UPDATE_DIR` only) | Ten stale `TMI Studio 0.4.x.spec` files at repo root. |

## 2. Component diagram

```mermaid
flowchart LR
  subgraph Desktop["Desktop shell (pywebview / WebView2)"]
    R["React UI /app/"]
    V["Vanilla UI /"]
  end
  TK["Tkinter gui.py (legacy)"]
  Desktop -->|cookie + same-origin| MW["local_session_guard"]
  MW --> API["server.py /api/*"]
  MW --> V1["v1.py /api/v1/* + /ws"]
  API --> ST["Studio: Settings, Database, Gate, JobRunner"]
  TK --> ST
  API --> AA["auto_agent (v1 loop + tools)"]
  AA -->|engine=v2| RT["agent/runtime + agent/studio (policy, fencing)"]
  RT --> AA
  AA --> AR["agent_runtime._provider_step"]
  AR --> PR["providers.py: OpenAI / Gemini / Ollama"]
  LLM["tmi/llm Router (unwired)"] -.-> RT
  AA --> TOOLS["tools/*: browser, desktop, terminal, code, image, video, vision, research, voice"]
  AA --> MCP["mcp_client (stdio/http)"]
  AA --> MEM1["memory_store.py (memory.db)"]
  RT --> MEM2["memory/store.py (memory_v2.db)"]
  RT --> SK["skills registry"]
  RT --> SAF["safety PolicyEngine"]
  PR --> GATE["gate.py + budgets.py"]
  TOOLS --> GATE
  API --> SCH["scheduler.py (real runs)"]
  V1 --> ROU["routines (mock runner)"]
  V1 --> Q["tmi.queue (no handlers)"]
  V1 --> OG["owner_gate ApprovalQueue"]
  V1 --> MOCKS["auth/billing/comms/commerce/machines/box/coding/voice (mock)"]
  ST --> DB[("studio.db")]
  V1 --> TDB[("tmi.db")]
  ST --> VAULT["vault: Windows Credential Manager / .env"]
```

## 3. Data flow — one Auto chat request (live mode, OpenAI agent)

1. React `Chat.tsx` → `POST /api/conversations/{id}/auto {text}` with the HttpOnly session cookie.
2. Middleware: Host must be loopback on the launch port; no `Sec-Fetch-Site: cross-site`; Origin equals host; cookie/Bearer matches the per-launch token.
3. `send_auto` → no `approval_id` → `send_message` estimates cost (`chat_estimate_usd`), checks remaining budget, creates a spend approval via `Gate.request_spend` and returns `approval_required`.
4. Owner approves in the UI (`/api/approvals/{id}/approve`) and resends with `approval_id`; `require_chat_approval` checks provider/operation/input hash tag.
5. `auto_agent.start_run` builds a redacted, history-capped transcript; engine v2 `adopt()` injects memory v2 context + skill index. Run is enqueued on `JobRunner` interactive lane (`auto_chat`).
6. Job → `auto_agent.advance` → `agent.studio.advance` → `AgentRuntime._loop`: `StudioLLM.complete` → `auto_agent._model_turn` → `Gate.run_metered` (estimate vs approval cap) → `_provider_step` → `providers.openai_chat_stream`; tokens pass `StreamRedactor` into `run["tokens"]` (SSE `/api/auto/runs/{id}/stream`). Cloud failure before first token → disclosed Ollama fallback.
7. For each tool call (≤4/turn, ≤8 turns): schema validate → precheck → `PolicyEngine.evaluate` (hard rules → allow rules → autoreview → budget). `deny` is fed back; `ask` defers to the tool's own pause. Tool runs; paid/irreversible tools return `__pause__` (spend / confirm / edit / secret card).
8. Result is redacted, clipped and wrapped in `<untrusted_tool_output>` fences, appended as a tool message; task record evidence is updated (`task_records`).
9. Pause → run `awaiting_approval`; UI shows the card; `/api/auto/runs/{id}/resolve` → `resolve` → re-enqueue.
10. Final text → `_finish` → message saved to `studio.db`, chat approval consumed, memory v2 logs the exchange and extracts facts, ledger updated.

## 4. Process/threads

One process: uvicorn thread + pywebview main thread; `JobRunner` lane threads; `Scheduler` 30 s tick thread; `RoutineEngine` thread; `tmi.queue.Worker` thread (idle); Playwright worker thread (thread-affine); MCP stdio subprocesses; terminal subprocesses.

## 5. Duplications and recommendations

| Duplication | Evidence | Recommendation |
|---|---|---|
| **Three agent loops** (agents.py/agent_runtime.py classic chat, auto_agent v1, agent/runtime v2) | v2 calls back into v1 (`_model_turn`, tool handlers, `_finish`); classic chat still serves mock/slash/`send_message` | Make `tmi.agent.runtime` the only loop. Move `_model_turn`/tool handlers out of `auto_agent.py` into `tmi/agent/` modules; delete `_advance_v1/_resolve_v1` after a parity suite (`tests/test_agent_parity.py`) passes; keep classic chat only for slash commands. The new orchestrator must build on `AgentRuntime`, not on `auto_agent`. |
| **Two model gateways** (`providers.py` live; `tmi/llm` unused) | `studio_router` has no callers | Route `StudioLLM` through `tmi.llm.Router` with the Gate wrapped around `Router.complete`; add `ANTHROPIC_API_KEY`/`XAI_API_KEY`/`OPENROUTER_API_KEY` to `KEY_NAMES`; keep `providers.py` for media/search only. |
| **Two memory stores** (`memory.db` vs `memory/memory_v2.db`) | v2 runs expose *both* `memory_add`/`memory_search` (v1 store) and `recall` (v2 store); a fact saved by `memory_add` is invisible to `recall` and to context injection | Migrate `memory.db` rows into memory v2, point `/api/memory` and the `memory_*` tools at v2, then retire `memory_store.py`. |
| **Two schedulers** (`scheduler.py` real; `routines/` mock runner) | `v1.build_services` passes no `runner` | Give `RoutineEngine` a runner that calls the agent runtime (with routine budget → spend gate), migrate `schedules.json` into routines, then retire `scheduler.py` and `/api/schedules`. |
| **Two job systems** (`jobs.JobRunner` real; `tmi.queue` idle) | no `worker.register` call | Pick one. `tmi.queue` (leases, retries, durable) is the better base; move `auto_chat`/production handlers onto it, or remove it until needed. |
| **Three approval stores** | `studio.db.approvals`, `tmi.db.approvals` (owner_gate), `routines/approvals.json` | One inbox: owner_gate `ApprovalQueue` as the single store, with Gate spend approvals written as cards; UI reads `/api/v1/approvals` only. |
| **Three UIs** (React, vanilla, Tkinter) | All maintained; voice hooks duplicated in `app.js` and `Chat.tsx` | React is primary. Freeze vanilla `/` (bug fixes only) and remove after React parity checklist; keep Tkinter only if the owner still uses it, otherwise deprecate `run_tmi.bat` default to `web`. |
| **Multiple SQLite DBs** | `studio.db`, `tmi.db`, `memory.db`, `memory_v2.db`, `tasks.db`, plus `orchestrator.db` incoming | Converge on `tmi.db` (SQLAlchemy + Alembic) for new tables; no new standalone DB files. |
| Stale build specs | ten `TMI Studio 0.4.*.spec` | Delete after owner approval (gitignored, harmless). |
