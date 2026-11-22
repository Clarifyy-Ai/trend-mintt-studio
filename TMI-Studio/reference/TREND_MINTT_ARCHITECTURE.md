# Trend Mintt Studio architecture

Date: 2026-11-22. Source target: **0.4.14 candidate**. This describes the application actually present in the repository and the migration boundary required by the consolidated prompt. Full release acceptance is pending.

## Current runtime

```mermaid
flowchart LR
  UI[Tkinter desktop GUI] --> S[Studio service composition]
  CLI[Operator CLI] --> S
  S --> DB[(SQLite profile database)]
  S --> G[Spend and content gate]
  S --> J[Interactive and production job lanes]
  J --> A[Agent and reviewed episode services]
  J --> U[Local inspection task executor]
  A --> P[Provider transport when approved]
  A --> F[FFmpeg and FFprobe]
  U --> I[Input register]
  U --> O[Output register and QC contract]
  S --> FS[Local episode and media files]
```

The desktop launcher prepends bundled `tools/` to PATH, then opens `tmi/gui.py`. `Studio` opens a local profile database, marks previously running jobs interrupted, seeds agent definitions if none exist, and starts the job lanes. The GUI polls the database and uses background threads for import and connection checks. Chat work and production work have separate lanes. SQLite holds agents, conversations, messages, jobs, approvals, ledger, tool executions, provider health and universal task/validation events. Project media and editorial manifests remain in the profile filesystem; the universal input/output registries store their own manifests there.

## Boundaries that already exist

- **Provider boundary:** `tmi/providers.py`, `tmi/provider_diagnostics.py` and `tmi/http_client.py` use configured keys. `tmi/gate.py` checks mode, a granted operation-specific approval and budget before a paid transport call.
- **Agent tool boundary:** `tmi/agent_runtime.py` validates a small declared argument schema and agent permission before dispatch. It records tool executions. The loop is bounded; it is not arbitrary code execution.
- **Media boundary:** `tmi/chat_edit.py`, `tmi/render.py`, `tmi/production_media.py` and `tmi/video_qc.py` work with local FFmpeg/FFprobe and validate supported outputs. Original imports are preserved.
- **Documentary boundary:** `tmi/reviewed_workflow.py`, `tmi/production_plan.py`, `tmi/live_script.py`, `tmi/live_voice.py` and `pipeline/` manage evidence, script, voice, assets, render and QC with editorial gates.
- **Universal inspection boundary:** `tmi/input_manager.py`, `tmi/universal_tasks.py`, `tmi/output_manager.py` and the corresponding SQLite tables provide one real local file-inspection route. Other task categories must be registered only after an executor and validator exist.
- **Local instruction boundary:** `tmi/task_orchestrator.py` recognizes only inspection/validation of explicitly selected registered files. It returns an honest blocker for other intent and queues only the supported zero-cost task.
- **Diagnostic command boundary:** `tmi/local_commands.py` runs exact `--version`/`-version` argument arrays for Python, FFmpeg, FFprobe and Git, with a fixed timeout, reduced child environment, output limit and persisted observed status. Permitted agents can call `list_local_diagnostics` and `run_local_diagnostic` through `agent_runtime.py`; the GUI has a Local tools page. This is not a shell or modifying command executor.

## Compatibility decision

Keep the current Python/Tkinter desktop application as the primary delivery until a replacement UI has a working API, startup lifecycle, migration path and parity tests. React/FastAPI/pywebview are proposals in the owner prompt, not installed components. Adding a second disconnected shell would increase regression risk. A future local API can wrap existing services and stream job events, but must enforce permissions and validate filesystem references server-side. The frontend should never receive arbitrary file access or credentials.

## Target integration order

1. Preserve the current profile and test fixtures; run copy-based migrations and backup verification before schema changes.
2. Give each new task adapter a typed input contract, declared permissions, a bounded plan, an executor, output contract and validation evidence. Reject unsupported intent instead of generating a mock success.
3. Move existing episode/media jobs behind the shared task state and output contract incrementally, keeping the editorial and paid-call gates.
4. Add a restricted local command adapter and then controlled browser/desktop adapters with observe-act-verify records, explicit session ownership, allowlists, authentication handoff and idempotency.
5. Add versioned skills, knowledge retrieval, workflows and optional plugin/MCP connectors only after their permission and provenance models are tested.
6. Introduce a typed local HTTP API and responsive frontend only when it can invoke the real back-end services and pass parity acceptance tests; package one desktop shell.

## Failure and recovery model

The current job runner persists status and marks in-flight jobs interrupted on startup. Cancellation is cooperative at work checkpoints. It does not kill an active provider request or FFmpeg process. Paid approvals are consumed after uncertain failures to avoid reuse. The universal inspection executor writes an atomic report and verifies its registered copy before completion. Broader resumability, external-action reconciliation, process-level workers and automated rollback remain target work.
