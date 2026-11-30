# Orchestrator API (multi-agent tasks)

Base path: `/api/v1/orchestrator`. Every route sits behind the local-session guard (the
`tmi_local_session` cookie set by the window, or `Authorization: Bearer <launch token>`).
All bodies are JSON. Errors are FastAPI `{"detail": "..."}` with 400 (bad input), 403
(forbidden, e.g. editing a built-in agent), 404 (unknown id) or 409 (wrong state).

The orchestrator does not run its own model loop: every subtask is one run of the
existing `tmi.agent.AgentRuntime` with a role-specific system prompt and tool subset.
Tool approvals use the same pause/resolve flow as Auto chat (spend / confirm / edit /
secret cards) and bubble up to the parent task.

## Concepts

### Task status (state machine)

```
received -> understanding -> planning -> awaiting_approval -> ready -> executing -> validating -> completed
                                    \-> ready (no approval needed)       |
side states: paused, cancelled, blocked, failed, needs_user_input
```

* `awaiting_approval`: either the plan needs the owner's OK (`approval.kind == "plan"`, also
  used when cloud spend must be approved up front) or a running subtask paused on a tool approval
  (`approval.kind == "tool"`; see `approvals`).
* `paused`: owner pressed Pause, or the app restarted while the task was running
  (`resumable: true`). Completed subtasks are checkpointed and never re-run.
* `blocked`: no subtask can make progress (e.g. a dependency failed permanently).
* `needs_user_input`: the planner could not understand the request (empty/ambiguous).
* `failed`: subtasks failed after retries, a limit was hit, or QA rejected the output.
  `POST /retry` re-runs only the non-completed subtasks.
* Terminal: `completed`, `failed`, `cancelled`.

### Subtask status

`pending | running | awaiting_approval | completed | failed | cancelled | skipped`
(`skipped` = a dependency failed or the task was cancelled before it ran).

### Task object

```jsonc
{
  "id": "ot_1a2b3c4d5e6f",
  "parent_id": null,                 // set for a retry/child task
  "conv_id": "",                     // chat conversation that escalated it (optional)
  "request": "Research X and write a summary doc",
  "mode": "orchestrated",            // "orchestrated" | "single"
  "status": "executing",
  "progress": 0.5,                   // 0..1, completed subtasks / total
  "plan": {
    "summary": "Research then write",
    "subtasks": [Subtask, ...]       // see below
  },
  "agents": ["research", "document"],  // agent ids used by the plan
  "tools": ["web_research", "memory_search"],
  "approval": {"state": "none|pending|approved|denied", "kind": "plan|tool|", "reason": "",
               "spend": [{"provider": "openai", "approval_id": "...", "amount_usd": 0.5, "status": "pending"}]},
  "limits": {"max_steps": 8, "max_retries": 1, "max_seconds": 600, "max_tokens": 200000,
             "max_spend_usd": 0.0, "parallel_workers": 3, "max_subtasks": 12},
  "usage": {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0},
  "errors": [{"subtask_id": "s2", "error": "...", "at": 1730000000.0}],
  "outputs": {"final": "markdown answer assembled from the subtasks"},
  "deliverables": [Deliverable, ...],
  "qa": {"passed": true, "checks": [{"id": "s1.non_empty", "passed": true, "detail": "..."}]},
  "resumable": true,                 // true when paused/failed/blocked with work left
  "notice": "",
  "created_at": 1730000000.0, "updated_at": 1730000000.0,
  "started_at": 1730000000.0, "finished_at": null
}
```

### Subtask object

```jsonc
{
  "id": "s1",
  "title": "Find sources",
  "agent_id": "research",
  "agent_name": "Research",
  "inputs": "What to do (text). Outputs of depends_on are added as context automatically.",
  "depends_on": [],
  "expected_output": "5 bullet points with sources",
  "validation": {"non_empty": true, "min_chars": 40, "must_include": ["source"], "json": false},
  "status": "completed",
  "attempts": 1,
  "provider": "ollama", "model": "qwen2.5:7b",     // selected provider/model (updated per model turn)
  "output": "text",
  "error": "",
  "steps": [{"name": "web_research", "status": "done", "args": "...", "result": "..."}],
  "pending": null,                  // approval card while awaiting_approval (no secrets, no raw action)
  "evidence": [{"tool": "generate_image", "id": "file_exists", "passed": true, "detail": "..."}],
  "usage": {"input_tokens": 10, "output_tokens": 5, "cost_usd": 0.0},
  "started_at": 1730000000.0, "finished_at": 1730000001.0
}
```

### Agent object

```jsonc
{
  "id": "research", "builtin": true,
  "name": "Research", "role": "research", "avatar": "🔎", "color": "#2563eb",
  "description": "Finds and cites sources",
  "instructions": "system prompt text",
  "tools": ["web_research", "browser_open", "memory_search"],
  "model": "auto",                  // routing hint: "auto" | "local" | "<provider>" | "<provider>/<model>"
  "permissions": ["read"],          // informational tags; approvals are still enforced by tools/safety
  "memory_scope": "shared",         // "shared" | "agent" | "none"
  "budget_usd": 0.0,                // per-subtask spend cap for this agent (0 = free/local only)
  "max_steps": 8
}
```

Built-in agents (ids): `chief_of_staff`, `research`, `coding`, `browser`, `computer`,
`document`, `spreadsheet`, `presentation`, `marketing`, `creative`, `voice`,
`data_analyst`, `operations`, `security_qa`. `security_qa` has no tools and can never
approve anything.

### Deliverable object

```jsonc
{"task_id": "ot_..", "subtask_id": "s2", "agent_id": "document", "kind": "text|file|media",
 "title": "Summary", "text": "...", "path": "deliverables/weekly-report/weekly-report_v1.docx",
 "deliverable_id": "weekly-report__v1__docx",   // file only: id in the document deliverables store
 "url": "/media/...", "created_at": 1730000000.0}
```

`kind: "file"` deliverables come from the document tools (`doc_create_word/excel/pptx/pdf`,
`doc_convert`); `path` is relative to the data folder and a `file_exists` evidence check is
recorded for QA.

### Tools available to agents

Auto chat tools (`web_research`, `browser_*`, `code_*`, `generate_*`, `memory_*`, `vision_*`,
`schedule_*`, `desktop_*` on Windows), v2 memory tools (`recall`, `search_transcripts`) and the
document tools from `tmi.documents.tools` (`doc_read`, `doc_extract_tables`, `doc_compare`,
`doc_create_word`, `doc_create_excel`, `doc_create_pptx`, `doc_create_pdf`, `doc_convert`).
Built-in grants: Document, Spreadsheet, Presentation, Data Analyst, Research and Chief of Staff
get the document tools relevant to their role. Document tools are not self-gated, so the safety
policy (allow/ask/deny) applies to each call. Other packages can add tools with
`tmi.orchestrator.tools.register_provider(fn)` (`fn(studio) -> list[AgentTool]`).

## Endpoints

### Agents

| Method | Path | Body / query | Result |
|---|---|---|---|
| GET | `/agents` | | `{"agents": [Agent]}` (built-in first, then custom) |
| GET | `/agents/{id}` | | `Agent` |
| POST | `/agents` | `{name, role?, instructions?, model?, tools?, permissions?, memory_scope?, budget_usd?, avatar?, color?, description?, max_steps?}` | `201 Agent` (`id` = `custom_<hex>`) |
| PATCH | `/agents/{id}` | any Agent field except `id`/`builtin` | `Agent` (403 for built-ins) |
| DELETE | `/agents/{id}` | | `{"deleted": true}` (403 for built-ins) |
| GET | `/tools` | | `{"tools": [{"name", "description"}]}` tools an agent may be granted |

Unknown tool names in `tools` are rejected with 400.

### Tasks

| Method | Path | Body / query | Result |
|---|---|---|---|
| POST | `/tasks` | `{request, mode?: "auto"\|"orchestrate"\|"single", agent_id?, limits?, require_plan_approval?: bool, conv_id?, parent_id?}` | `201 Task` (planning + execution run in the background) |
| GET | `/tasks` | `?status=&limit=50` | `{"tasks": [Task without plan.subtasks[].steps]}` newest first |
| GET | `/tasks/{id}` | | `Task` |
| POST | `/tasks/{id}/cancel` | | `Task` (`cancelled`; pending spend approvals are denied) |
| POST | `/tasks/{id}/pause` | | `Task` (`paused`; running subtasks finish their current model turn first) |
| POST | `/tasks/{id}/resume` | | `Task` (continues from the last checkpoint) |
| POST | `/tasks/{id}/retry` | | `Task` (failed/cancelled/blocked subtasks reset; completed ones kept) |
| POST | `/tasks/{id}/plan/approve` | `{"decision": "approve"\|"deny"}` | `Task` (deny -> `cancelled`) |
| GET | `/tasks/{id}/approvals` | | `{"approvals": [{"subtask_id", "agent_id", "kind", "title", "detail", "tool", "approval_id", "approval"?, "key_name"?}]}` |
| POST | `/tasks/{id}/approvals/{subtask_id}` | `{"decision": "approve"\|"deny", "value"?: "secret for a key card"}` | `Task` (execution continues) |
| GET | `/tasks/{id}/deliverables` | | `{"deliverables": [Deliverable]}` |
| GET | `/deliverables` | `?limit=50` | `{"deliverables": [Deliverable]}` across tasks |
| GET | `/tasks/{id}/events/log` | `?after=0` | `{"events": [Event]}` (polling alternative to SSE) |
| GET | `/tasks/{id}/events` | `?after=0&max_seconds=1800` | **SSE** stream, see below |

`mode`: `auto` (default) lets the Chief of Staff decide (simple request -> one agent, `mode:
"single"` in the task); `orchestrate` forces a multi-agent plan; `single` skips planning and
runs `agent_id` (or the best keyword match) once.

`limits` (all optional, server clamps): `max_steps` 1..30, `max_retries` 0..3,
`max_seconds` 10..7200 per subtask, `max_tokens` total, `max_spend_usd` total (0 = local/free
models only; >0 with cloud models requires a spend approval at plan time),
`parallel_workers` 1..6, `max_subtasks` 1..12.

### Chat escalation

| Method | Path | Body | Result |
|---|---|---|---|
| POST | `/route` | `{text, create?: bool, conv_id?}` | `{"mode": "orchestrator"\|"single", "score": 3, "reasons": [...], "task"?: Task}` |

The Auto chat UI may call `/route` first: `mode: "single"` -> post to the classic
`/api/conversations/{conv_id}/auto`; `mode: "orchestrator"` -> with `create: true` a task is
created and returned (show the task panel / subscribe to its events).

### Event stream (SSE)

`GET /tasks/{id}/events?after=<seq>` returns `text/event-stream`:

```
id: 12
event: subtask.status
data: {"seq": 12, "ts": 1730000000.0, "type": "subtask.status", "task_id": "ot_..", "subtask_id": "s1", "status": "running", "agent_id": "research", "provider": "ollama", "model": "qwen2.5:7b"}

```

A `: keep-alive` comment is sent every 15 s. The stream ends after `event: done`
(`{"status": "<terminal or paused/awaiting_approval/blocked status>"}`) when the task is
terminal, or when it is idle waiting for the owner (paused / awaiting_approval / blocked /
needs_user_input) - reconnect with `after=<last id>` after acting. Reconnecting with
`Last-Event-ID` works too.

Event types (`data.type`):

| type | data fields |
|---|---|
| `task.status` | `status`, `progress`, `notice?` |
| `task.plan` | `plan` (summary + subtasks without steps), `mode` |
| `subtask.status` | `subtask_id`, `status`, `agent_id`, `attempts`, `provider`, `model`, `error?` |
| `agent.activity` | `subtask_id`, `agent_id`, `text` (short human line, e.g. "Research is thinking") |
| `model.selected` | `subtask_id`, `provider`, `model` (each model turn) |
| `tool.call` | `subtask_id`, `tool`, `args` (redacted, short) |
| `tool.result` | `subtask_id`, `tool`, `status` (`done`/`error`/`blocked`/`denied`), `result` (short) |
| `approval.requested` | `subtask_id?`, `kind` (`plan`/`spend`/`confirm`/`edit`/`secret`), `title`, `detail?`, `approval_id?` |
| `approval.resolved` | `subtask_id?`, `kind`, `decision` |
| `tokens` | `subtask_id`, `input_tokens`, `output_tokens`, `cost_usd`, `task_usage` |
| `deliverable` | Deliverable |
| `qa.result` | `passed`, `checks` |
| `error` | `subtask_id?`, `error` |
| `done` | `status` |

All text is redacted (known secrets removed) before it is stored or streamed.

## Python entry points

* `tmi.orchestrator.get_orchestrator(studio)` -> `Orchestrator` (one per data dir).
* `Orchestrator.create_task(request, ...)`, `.run(task_id)` (blocking), `.start(task_id)`
  (background), `.cancel/.pause/.resume/.retry/.approve_plan/.resolve_approval`.
* `tmi.orchestrator.escalation.assess(text)` -> `{"mode", "score", "reasons"}`.
* Storage: `<data_dir>/orchestrator.db` (tasks, subtasks = checkpoints, events, custom agents).
