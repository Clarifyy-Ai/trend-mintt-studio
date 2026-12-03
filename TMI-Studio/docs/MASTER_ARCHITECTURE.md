# TMI Studio — Master Architecture (Phase 0 audit)

Date: 2026-11-29, updated 2026-11-30 after the Phase-1 consolidation (uncommitted on top of `42dee7a`; see
§6 "Consolidation status"). Original basis: code at commit `8b7e607` plus uncommitted work in progress. Read alongside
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
| Model gateway (OpenAI / Gemini / Ollama) | `tmi/providers.py` (OpenAI, Gemini, Ollama chat + streaming, ElevenLabs, Tavily, Serper, Wikimedia, Kling, Runway), `tmi/streaming.py`, `tmi/agent_runtime._provider_step` | Ollama is fallback/direct when no cloud key (always disclosed). |
| Model gateway (Anthropic / xAI / OpenRouter) | `tmi/llm/gateway.py` → `tmi/llm/router.py` + `adapters.py` | **Wired (2026-11-30).** Agents with provider `anthropic`/`xai`/`openrouter` take their Auto-chat model turn through `Gate.run_metered` (same chat approval, cap, budgets, ledger as OpenAI) → a one-candidate Router (never re-routes to another paid provider) → disclosed Ollama fallback on no-key/401/403/429/5xx/network. `ANTHROPIC_API_KEY`, `XAI_API_KEY`, `OPENROUTER_API_KEY` are in `KEY_NAMES` (Settings UI, vault, masked). Classic (non-Auto) chat still supports only OpenAI/Gemini/Ollama. Fake-transport tests only; no live call made. |
| Agent runtimes | **One engine (2026-11-30):** `tmi/agent/runtime.py` `AgentRuntime` (policy engine, untrusted-output fencing) driven by `tmi/agent/studio.py`. `tmi/auto_agent.py` keeps the run store, tool handlers, model turn and the `/api/auto/*` contract as a facade; its v1 loop (`_advance_v1/_resolve_v1/_run_call/_feed`) was **deleted** and `engine=v1` is refused/ignored. Classic chat (`tmi/agents.py` + `agent_runtime.run_live_agent`, ≤2 turns, documentary tools only) remains for slash commands, mock mode and the Tkinter/CLI path; its tool calls now go through the same `PolicyEngine` (`guarded_dispatch`) and results are fenced (`fenced_result`). | `tmi/orchestrator/` builds sub-agents on `AgentRuntime`. |
| Tools | `tmi/tools/*` (browser_control + browser_agent [Playwright], desktop_control [pywinauto], terminal + `terminal_stream.py`, code_assist + `code_workspace.py`, image_gen, video_gen, vision, voice, voice_mode, web_research, capabilities), `tmi/mcp_client.py` (stdio + Streamable HTTP MCP) | Registered in `server.TOOL_REGISTRY` (direct owner calls `/api/tools/{name}`) and exposed to the model via `auto_agent.HIGH_LEVEL/EXTRA_TOOLS/DESKTOP_TOOLS/mcp_tools` gated by the agent's `enabled_tools` grants. |
| Memory | **One store (2026-11-30):** `tmi/memory/store.py` → `<data>/memory/memory_v2.db`, opened once per data dir by `tmi/memory/unified.py` (`store_for`). `memory_add`/`memory_search`, `recall`/`search_transcripts`, context injection, "remember that…" extraction, `/api/memory` (legacy shape via `OwnerMemory`) and `/api/v1/memory` all use it; owner/agent writes refuse secret-shaped text (400). `<data>/memory.db` is migrated once on first open (secret-shaped rows skipped) and then left untouched. | `tmi/memory_store.py` remains only as the legacy reader + `secret_reason`/`extract_candidates` helpers. |
| Skills | `tmi/skills/registry.py` (installed/drafts/versions under `<data>/skills`), `/api/v1/skills` | v2 injects a skill *index* into context; there is no skill-execution tool. No repo `skills/` builtin dir exists. |
| Scheduling | (a) `tmi/scheduler.py` (`schedules.json`, 30 s tick, runs `auto_agent.run_scheduled` = real agent run, cost cap) — `/api/schedules`, `schedule_*` tools; (b) `tmi/routines/` (cron/interval/once/webhook/event triggers, approval queue, `/api/v1/routines`, public `/api/v1/hooks/{id}/{secret}`) | `RoutineEngine` is constructed in `v1.build_services` **without a runner → `_mock_runner`**; routines do not execute anything real. |
| Jobs/queue | `tmi/jobs.py` `JobRunner` (interactive + production lanes over `studio.db`) is **the** job system. `tmi/queue/` (`JobStore` + `Worker`) is kept for the `/api/v1/queue` views but its worker is **no longer started** (no handlers). Health (`/api/v1/health/queue`) reports `job_system: tmi.jobs.JobRunner`. Worker events publish as `job.<status>` (the old `job.job.<status>` prefix is fixed; routines still accept both). | Deferred: moving to the lease-based queue (durable retries) — see §6. |
| Safety / approvals / budgets | `tmi/gate.py` (`run_free/run_metered/run_paid`), `tmi/budgets.py`, `tmi/preflight.py`, `tmi/safety/` (hard_rules → allow_rules → autoreview → budget), per-tool pauses. **One approval inbox (2026-11-30):** `studio.db.approvals` (`/api/approvals`, new columns `source/tool/title/detail`) is the source of truth; `tmi/approval_inbox.py` mirrors and resolves `owner_gate` cards (`/api/v1/approvals`, still persisted in `tmi.db` for their resumers), routine approvals (`routines/approvals.json`), desktop-operator cards and Auto-run confirm/edit pauses. `POST /api/approvals/{id}/approve|deny` (used by the React bar and voice mode) settles any of them; deciding in an old endpoint updates the row. Mirrored rows can never be `kind=spend`. | Secret (API-key) cards are never mirrored. |
| Secrets | `tmi/config.py`, `tmi/vault/` (Windows Credential Manager via ctypes, keyring, `.env` fallback, memory for tests), `tmi/redact.py`, `streaming.StreamRedactor` | **2026-11-30:** provider keys **and** `MCP_*` connector secrets are vault-only (`is_secret_name`); `.env` → vault migration runs on every non-test start (opt-out `TMI_VAULT_IMPORT=0`), not only frozen builds. |
| Storage | See §7 for every SQLite file. JSON: `schedules.json`, `connectors.json`, `routines/*.json`, `terminal/*.json(l)`, auto runs dir, `memory_settings.json`, `agent_runtime.json` (ignored now); media under `episodes/ video_projects/ chat_files/ media/ …` | Data dir: `./data` (dev) or `%LOCALAPPDATA%\TrendMinttStudio\data` (packaged); overrides `TMI_DATA_DIR`, `TMI_ENV_FILE`. |
| v1 service packages (mostly mock) | `tmi/{auth,billing,box,coding,commerce,comms,machines,pages,teammates,voice,library,notifications,events}` | Docstrings state mock providers: billing, box (no host exec), coding cloud agents, commerce merchant, comms channels, machines transport, voice, auth IdP. |
| Media / documentary | `pipeline.py`, `render.py`, `effects.py`, `encoders.py`, `audio_mix.py`, `timeline*.py`, `chat_edit.py`, `media.py`, `video_qc.py`, `acceptance.py`, `reviewed_workflow.py`, `live_script.py`, `live_voice.py`, `production_*.py`, `youtube.py` (private only) | FFmpeg-based; verified for real in mock-content runs. |
| Observability | `tmi/observability/` (structlog logging, audit, metrics, OTel tracing spans), `tmi/diagnostics.py`, `provider_diagnostics.py` | v2 runtime emits spans/audit; v1 does not. |
| Packaging / update | `TMI Studio.spec` (PyInstaller) → `tools/assemble_windows_release.py` → `tools/build_installer.py` (Inno Setup `installer/TMIStudio.iss`) → `releases/TMI-Studio-Setup-<ver>.exe` + `.sha256` sidecar; `tmi/updater.py` (local `TMI_UPDATE_DIR` only) verifies the SHA-256 sidecar and the Authenticode status before launching | Ten stale `TMI Studio 0.4.x.spec` files at repo root. |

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
  AA -->|anthropic/xai/openrouter| LLM["tmi/llm gateway + Router"]
  LLM --> GATE
  AA --> TOOLS["tools/*: browser, desktop, terminal, code, image, video, vision, research, voice"]
  AA --> MCP["mcp_client (stdio/http)"]
  AA --> MEM2["memory/unified.py -> memory_v2.db (one store)"]
  RT --> MEM2
  RT --> SK["skills registry"]
  RT --> SAF["safety PolicyEngine"]
  PR --> GATE["gate.py + budgets.py"]
  TOOLS --> GATE
  API --> SCH["scheduler.py (real runs)"]
  V1 --> ROU["routines (mock runner)"]
  V1 --> Q["tmi.queue JobStore (views only; worker not started)"]
  V1 --> OG["owner_gate ApprovalQueue"]
  OG --> INBOX["approval_inbox -> studio.db approvals"]
  ROU --> INBOX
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

One process: uvicorn thread + pywebview main thread; `JobRunner` lane threads; `Scheduler` 30 s tick thread; `RoutineEngine` thread; Playwright worker thread (thread-affine); MCP stdio subprocesses (only after the owner approved the exact command line); terminal subprocesses. (`tmi.queue.Worker` is no longer started.)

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

## 6. Consolidation status (2026-11-30)

| Recommendation (§5) | Status | Notes |
|---|---|---|
| One agent loop | **Done** | v1 loop deleted; `engine=v1` refused (`set_engine`) or ignored with a warning (env/json). Parity is kept by `tests/test_agent_parity.py` against v1 views recorded in `tests/fixtures/agent_v1_golden.json` just before deletion. Classic chat kept (≤2 turns, local documentary tools) but its tools now pass `PolicyEngine` and results are fenced. **Deferred:** moving `_model_turn`/tool handlers physically out of `auto_agent.py` into `tmi/agent/` (pure refactor, no safety effect). |
| Two model gateways | **Done for chat** | `tmi/llm` serves Anthropic/xAI/OpenRouter behind `Gate.run_metered`; OpenAI/Gemini/Ollama chat stays on `providers.py` (not migrated, to avoid touching the only live-verified path). |
| Two memory stores | **Done** | One `memory_v2.db`; one-time migration of `memory.db`. |
| Two schedulers | Not in scope | `scheduler.py` and routines both still exist (routines got a real runner earlier). |
| Two job systems | **Done (option "stop the idle one")** | `JobRunner` is the job system; `tmi.queue` worker not started. **Deferred:** durable lease-based queue for crash-resume. |
| Three approval stores | **Done (one inbox)** | studio.db is the source of truth; owner_gate (`tmi.db`) and `routines/approvals.json` remain as adapters/views because their executors/resumers need their own state. |
| Multiple SQLite DBs | **Done (2026-12-03)** | `tasks.db` and `orchestrator.db` consolidated into `studio.db` by a one-time copy migration (old files kept as `*.migrated.bak`); schedules/budgets/routines JSON moved into SQLite; versioned migrations, backups and restore in `tmi/db_core` (docs/DATABASE.md). |

## 7. SQLite files (single data dir)

All live under the one data dir (`./data` dev, `%LOCALAPPDATA%\TrendMinttStudio\data` packaged, `TMI_DATA_DIR` override).
Full details, ER diagram, migrations and backup/restore: **docs/DATABASE.md**. All files open through
`tmi/db_core` (WAL, foreign keys, busy timeout, synchronous=NORMAL) and are versioned by its migration runner.

| File | Owner module | Contents |
|---|---|---|
| `studio.db` (**application DB**) | `tmi/db.py` + `tmi/db_core` | agents, conversations, messages, jobs (JobRunner), **approvals (the one inbox)**, ledger, tool_executions, audit_events, model_usage, universal_tasks, `task_records` (was `tasks.db`), `orch_*` (was `orchestrator.db`), `json_documents` (schedules, budgets, routines; the JSON files are rollback mirrors) |
| `tmi.db` | `tmi/store` (SQLAlchemy + Alembic) | queue_jobs (views), records, owner_gate approval cards (mirrored into `studio.db`) |
| `memory/memory_v2.db` | `tmi/memory/store.py` via `tmi/memory/unified.py` | the one memory store: facts, profile, journal, workstreams, transcripts |
| `memory.db` | `tmi/memory_store.py` (legacy) | read once for migration, then unused |
| `tasks.db` → `tasks.db.migrated.bak` | (legacy) | copied once into `studio.db` `task_records`, kept read-only |
| `orchestrator.db` → `orchestrator.db.migrated.bak` | (legacy) | copied once into `studio.db` `orch_*`, kept read-only |
| `library/library.db` | `tmi/library/store.py` | library index (blobs under `library/blobs`) |
| `notifications/notifications.db` | `tmi/notifications/store.py` | notifications |

Rule for new work: no new standalone SQLite files; new tables go to `studio.db` as a numbered migration in
`tmi/db_core/schemas.py` (or `tmi.db` via Alembic for the SQLAlchemy store).

Test run (2026-11-30, `tools/run_tests_windows.py`): core 1064 passed, 4 skipped, 2 failed; GUI groups 3/3 passed.
Both failures (`test_web_api::test_terminal_mode_propose_approve_run_and_block`,
`test_voice_mode::test_real_local_stt_on_sapi_english`) also fail on a clean `42dee7a` checkout on this PC:
Windows PowerShell took ~2 minutes to start (empty `python --version` output / SAPI TTS 300 s timeout). They are
environmental, not regressions.
