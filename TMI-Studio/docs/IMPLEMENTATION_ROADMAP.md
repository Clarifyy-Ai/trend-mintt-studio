# TMI Studio — Implementation Roadmap (Phase 0 output)

Date: 2026-11-29. Ordered by dependency, then risk. Each item lists its exit criterion. "Owner"
marks steps that need the owner (paid calls, real accounts, deletions). Items marked *in progress*
are being built by other agents now; they should follow the constraints noted.

## Phase 1 — Consolidate the core (unblocks everything)

| # | Item | Depends on | Exit criterion |
|---|---|---|---|
| 1.1 | Force engine v2; refuse `v1` outside tests (closes SECURITY S1) | — | `tests/test_agent_parity.py` + full suite green with v2 only |
| 1.2 | Move `auto_agent._model_turn`, tool handlers, run store into `tmi/agent/` modules; delete `_advance_v1/_resolve_v1/_start_run_v1` shims | 1.1 | `auto_agent.py` reduced to a compatibility facade; no behaviour change in `/api/auto/*` |
| 1.3 | Wire `tmi.llm.Router` behind `StudioLLM` with `Gate.run_metered` around each call; add `ANTHROPIC_API_KEY`, `XAI_API_KEY`, `OPENROUTER_API_KEY` to `KEY_NAMES` + Settings UI | 1.2 | Fake-transport tests for each adapter through the gate; mock mode still makes zero sockets |
| 1.4 | Single approval inbox: `owner_gate.ApprovalQueue` as the store; Gate spend approvals and routine approvals written as cards; React + voice mode read `/api/v1/approvals` | 1.2 | One list shows every pending approval; existing approval tests pass |
| 1.5 | Unify memory on `tmi/memory` (v2): migrate `memory.db`, repoint `/api/memory` and `memory_add/search` tools, retire `memory_store.py` | 1.2 | A fact saved by `memory_add` is returned by `recall` and injected as context |
| 1.6 | Pick one job system: put `auto_chat` and production handlers on `tmi.queue` (or remove it) | 1.2 | Restart mid-run resumes or fails cleanly; one queue view in Ops |
| 1.7 | Security quick fixes: vault for `MCP_*` (S2), vault import for source runs (S3), desktop grant (S5), `TMI_WEB_TOKEN` headless-only (S6), remove duplicate `vault` field (S11), CSP header (S13) | — | Tests per fix in `tests/test_local_api_auth.py`, `test_vault.py`, `test_auto_agent_safety.py` |

## Phase 2 — Agent platform features

| # | Item | Depends on | Exit criterion |
|---|---|---|---|
| 2.1 | Multi-agent orchestrator (*in progress*, `tmi/orchestrator/`) on `AgentRuntime`; sub-agents inherit owner approvals only via the single inbox; per-agent budgets via Gate | 1.2, 1.4, 1.6 | Planner → 2 parallel sub-agents → merged answer, all tool calls audited, spend within one approval |
| 2.2 | Real routines: inject a runner that starts an `AgentRuntime` run with the routine budget; migrate `schedules.json`; retire `scheduler.py` + `/api/schedules` | 1.2, 1.4 | A cron routine fires, runs a free (Ollama) prompt, and queues a paid step as an approval |
| 2.3 | Skills that execute: `run_skill` tool loads SKILL.md into a sub-run; draft-from-run proposals go to `pending_review` | 1.2 | Owner-installed skill is run by name from chat |
| 2.4 | Document generation (*in progress*, `tmi/documents/`): DOCX/PDF/Markdown; then XLSX; then PPTX | — | Files open in Office/LibreOffice; outputs confined to data dir; tests validate structure |
| 2.5 | Reasoning controls: plan step, configurable turn cap, larger tool-result budget with summarisation, provider thinking/effort params via `tmi.llm` | 1.3 | Long task (≥15 tool calls) completes without truncation |
| 2.6 | MCP via policy engine: risk classes from tool annotations, `auto` limited to read-only tools | 1.1 | Prompt-injection test: page text cannot trigger a write tool without a card |

## Phase 3 — Owner-approved live verification (Owner)

Smallest operation first, each with shown cost and an approval, evidence recorded in `reference/`:
OpenAI chat via UI → 1 image → vision → STT/TTS → Gemini → Tavily or Serper → ElevenLabs Telugu TTS
→ Anthropic/xAI via `tmi.llm` (after 1.3) → Runway/Kling last. In-app microphone with a person
speaking; Telugu STT sample. One real MCP connector (GitHub, scoped token). Real-account browser
flows (low volume, supervised).

## Phase 4 — Breadth

| # | Item | Depends on |
|---|---|---|
| 4.1 | OAuth connectors (Google: Gmail/Drive/Calendar) with tokens in the vault | 1.7 |
| 4.2 | Replace comms/commerce/machines mocks with real providers one at a time (each send/purchase still a card); label mocks in UI until then | 1.4 |
| 4.3 | Multimodal: PDF text extraction, audio transcription of attachments into context | 1.3 |
| 4.4 | Screenshot-driven computer use for apps without UIA trees | 1.3, 4.3 |
| 4.5 | Sandbox (`tmi/box` Docker/WSL backend) for autonomous code execution | 1.1 |
| 4.6 | Unified embeddings in memory v2 (local model first) | 1.5 |
| 4.7 | Documentary Studio: real reviewed episode end to end; asset QC/regenerate loop | Phase 3 |

## Phase 5 — Product hardening

| # | Item |
|---|---|
| 5.1 | React parity checklist, then freeze and remove vanilla UI; decide Tkinter fate with owner |
| 5.2 | Converge SQLite files on `tmi.db` + Alembic |
| 5.3 | Code signing, signed update manifest (S14), clean-VM install test |
| 5.4 | Cleanup of old build folders / stale `.spec` files — **Owner approval** per `reference/CLEANUP_MANIFEST.md` |
| 5.5 | Cosmetic render items (logo margin, typewriter re-centre), GPU toggle in Settings |
