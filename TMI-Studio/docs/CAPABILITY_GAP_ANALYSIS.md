# TMI Studio — Capability Gap Analysis vs a Grok-Bot-level agent platform

Date: 2026-11-29. "Grok-Bot level" is taken to mean: a frontier-model assistant that reasons, plans
and executes multi-step work across browser, desktop, terminal, code, files and connected accounts;
coordinates sub-agents; remembers the user; runs on schedules; and produces documents, sheets,
decks and media — with real provider integrations, not mocks. Ranked by impact × how much else
depends on it. Effort: S (<1 day), M (days), L (week+).

| Rank | Gap | Current state | Why it matters | Effort |
|---|---|---|---|---|
| 1 | **Single agent runtime** | Three loops; v2 delegates model turns and tools back to `auto_agent.py` | Every new capability (multi-agent, routines, skills) has to be wired 2–3 times; safety parity risk (v1 has no policy engine or untrusted fencing) | L |
| 2 | **Live model gateway with frontier providers** | Production path = `providers.py` (OpenAI, Gemini, Ollama). `tmi/llm` Router with Anthropic/xAI/OpenRouter exists but is unwired; no key names for them | Reasoning quality ceiling is set by the model; routing/fallback/cost accounting already written but dead | M |
| 3 | **Owner-approved live verification** | Only one tiny OpenAI call ever made; image/video/research/STT/TTS/Gemini untested live | Nothing beyond local free paths is proven; "works" claims are fake-transport only | S–M (owner time + small spend) |
| 4 | **Multi-agent orchestration** | In progress (`tmi/orchestrator/`) | Parallel research/coding/production sub-tasks; Grok-style "team" execution | L |
| 5 | **Real routines** | `RoutineEngine` runs `_mock_runner`; `scheduler.py` is the only real path | Scheduled/webhook/event automation is a core agent-platform feature | M |
| 6 | **Document / spreadsheet / presentation generation** | Missing (documents in progress) | Expected baseline output types for an assistant | M each |
| 7 | **Unified memory with retrieval** | Two stores; keyword/FTS only; no embeddings; facts written by one store invisible to the other | Personalisation and long-horizon context | M |
| 8 | **Skills that execute** | Registry + context index only | Reusable procedures, self-improvement loop | M |
| 9 | **Real connectors (OAuth + MCP)** | MCP client is real but no server connected; no OAuth; comms/commerce mock | Email/calendar/drive/GitHub actions are where an agent becomes useful | M–L |
| 10 | **Reasoning controls** | No plan/act/reflect, no thinking budget, fixed 8-turn cap, 1,500-char tool result cap | Long tasks truncate or stop early | M |
| 11 | **Multimodal understanding** | Image vision only (untested live); audio/PDF metadata only | Document Q&A, meeting audio, screenshots-as-input for computer use | M |
| 12 | **Vision-driven computer use** | UIA tree control only; no screenshot→action loop | Apps without accessibility trees cannot be driven | L |
| 13 | **Sandboxed execution** | `tmi/box` mock; terminal runs on host with approval | Lets the agent run code autonomously without per-command approval | L |
| 14 | **Durable job queue in use** | `tmi.queue` idle; `JobRunner` in-process lanes | Crash recovery, retries, parallel workers for orchestrator | M |
| 15 | **Single approval inbox** | Three approval stores | Owner sees one queue; voice approvals apply uniformly | M |
| 16 | **UI consolidation** | React + vanilla + Tkinter | Maintenance cost; voice/approval hooks duplicated | M |
| 17 | **Signed installer + remote updates** | Unsigned; updater reads a local folder only | Distribution beyond this PC | M |
| 18 | **Image/video generation quality loop** | Generators exist (fakes); no review/regenerate/QC loop beyond file evidence | Documentary Studio depends on asset quality | M |

## What is already at or near platform level

- Local-first safety: spend gate before any socket, budgets with anti-splitting, per-action confirmations, password/OTP handoff, secret redaction in streams and logs, untrusted-output fencing (v2).
- Real browser (headed Playwright with handoff), real terminal (approve-to-run, live stream), real desktop control (UIA).
- Hands-free voice with local STT and voice approvals that require the spoken amount.
- FFmpeg media stack (GPU encode, LUTs, Telugu shaping, loudness) verified with real renders.

## Recommended order to close the gaps

1 → 2 → 3 (unblocks everything), then 15 + 14 (infrastructure the orchestrator needs), then 4, 5, 7, 8,
then 6, 9, 11, 10, then 12, 13, 16, 17, 18. See `docs/IMPLEMENTATION_ROADMAP.md`.
