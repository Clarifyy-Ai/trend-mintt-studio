# Trend Mintt Studio application API reference

Date: 2026-11-22. Source target: **0.4.14 candidate**. **No HTTP API is shipped.** The `/api/v1/*` paths in the consolidated prompt are future contracts, not live endpoints. This document lists the callable Python interfaces currently used by the desktop and CLI. Full release acceptance is pending. All paths below are inside the local application unless explicitly configured otherwise.

## Application lifecycle

| Interface | Inputs | Real result | Constraints |
| --- | --- | --- | --- |
| `Studio.open(project=None, data_path=None, env_file=None, ..., start_workers=False, transport=None)` | Paths and optional injected transport | `Studio` with settings, database, gate and jobs | The packaged launcher selects `%LOCALAPPDATA%/TrendMinttStudio`; tests inject a fake transport. |
| `Studio.close()` | None | Stops workers when possible, closes database | Active provider/FFmpeg calls cannot be forcibly interrupted safely. |
| `Studio.active_agent()` / `select_agent(agent_id)` | Existing agent ID | Agent record | Agent selection is persisted. |
| `Studio.enqueue_chat(agent_id, text, live_approval='')` | Agent, instruction, optional granted spend ID | Job ID in interactive lane | Live provider requests still pass the spend gate. |
| `Studio.enqueue_reviewed_episode(episode_id, agent_id)` | Reviewed project and agent | Production job ID | Editorial stage checks apply. |
| `Studio.enqueue_universal_inspection(task_id)` | Existing local inspection task | Production job ID | The current universal executor supports file inspection only. |

## File and task contracts

| Interface | Inputs | Output or error |
| --- | --- | --- |
| `import_input(ctx, source_path, project_id=None)` | Existing regular local file and optional existing episode ID | Copied file record with SHA-256, detected type, metadata, validation status; rejects links, folders, unsupported formats and changed source. |
| `inspect_input(ctx, input_id, project_id=None, full_decode=False)` | Registered input | Updated integrity/format record; media remains WARNING without full decode. |
| `list_inputs(ctx, project_id=None)` | Optional episode ID | Imported records. |
| `create_task(ctx, project_id, request, input_ids, agent_id=None, expected_outputs=None, dependencies=None)` | Existing episode, one to fifty registered inputs, mandatory QC report contract | Persisted `file_inspection` task in RECEIVED; unsupported task kinds cannot be requested here. |
| `validate_task(ctx, task_id, full_decode_media=True)` | Task awaiting input validation | Persisted validation run and PASS, WARNING or FAIL; task advances or blocks. |
| `prepare_task(ctx, task_id)` | Task in TASK_CLASSIFICATION | Plan, free-storage estimate and READY or BLOCKED status. Duration remains unknown. |
| `run_file_inspection(ctx, task_id)` | Task in READY with PASS validation | JSON report, registered versioned artifact, QC/output contract result; only passes to COMPLETED if mandatory checks pass. |
| `task_snapshot(ctx, project_id=None)` | Optional project ID | Persisted task records. |
| `register_output(...)` / `validate_output_contract(...)` | Local artifact and explicit contract | Versioned artifact manifest; checksum, technical validation, QC and approval status. |
| `plan_instruction(ctx, request, project_id=None, input_ids=None, agent_id=None)` | Natural-language request and explicit selected files | `READY_TO_QUEUE` only for supported file inspection; otherwise an exact `NEEDS_USER_INPUT`, `BLOCKED` or `UNAVAILABLE` reason. |
| `submit_instruction(...)` | Same as plan | Persists/queues only supported inspection and returns task/job IDs. |

## Exact local diagnostics

`tmi/local_commands.py` exposes `available_diagnostics(ctx, project_id=None)`, `run_diagnostic(ctx, command_id, project_id=None, timeout_s=15)` and `list_command_executions(ctx, project_id=None, limit=50)`. Supported IDs are `python_version`, `ffmpeg_version`, `ffprobe_version` and `git_version`. Each runs a fixed executable with fixed version arguments, no shell, a reduced child environment, timeout and bounded output. The observed exit code/output/status is persisted in `command_executions`. This is not an API to execute user-supplied commands, scripts, tests or builds.

`tmi/agent_runtime.py` exposes these through the declared `list_local_diagnostics` and `run_local_diagnostic` tools for agents with matching permissions (including the legacy `status` grant). Tool arguments are validated before dispatch. The agent cannot provide arbitrary argv or executable names.

The task state transitions and validation results are persisted by `tmi/db.py`. The current task pipeline has more detailed stages than the prompt's proposed nine-state outline; it records receive, input inspection/validation, classification, requirements, plan, estimate, approval check, execution, intermediate/output validation, QC, delivery and completion. Invalid jumps raise `ValueError`.

## Agents and providers

- `tmi/agents.py`: create/update/delete agent, local slash commands and chat handler. Agent providers are currently OpenAI or Gemini; a mock reply is labeled as mock.
- `tmi/agent_runtime.py`: `available_tools(agent)` and `dispatch(ctx, agent, name, arguments)` enforce declared argument types and agent tool permissions. Only declared application tools can execute. The live provider loop is bounded and tested with fake transport.
- `tmi/integrations.py`: `list_integrations`, `test_integration`, `set_integration_enabled`, `disconnect_integration`. Saved key means configured, not connected; only a successful account check records connected. Unsupported catalog entries remain unavailable.
- `tmi/gate.py`: `request_spend`, `grant`, `deny`, `require_content`, `run_paid`. The transport cannot run before mode, approval and budget checks. After an uncertain provider exception, the approval is consumed and the possible charge is recorded as unknown.

## Existing operator CLI

Run `python -m tmi --help` for the installed commands. It includes `doctor`, `providers`, `list`, `project`, `estimate`, `status`, `report`, `agents`, `chat`, `episode`, approval/rejection and controlled YouTube private-upload commands. The CLI is an operator interface; it is **not** a general command runner available to the chat agent. The separate diagnostic service is read-only and exact-argv.

## Future HTTP API boundary

There is no server, authentication layer, OpenAPI schema, SSE/WebSocket stream or `/api/v1/*` route yet. Any later HTTP layer should wrap these services rather than duplicating the business logic. Required acceptance: typed request/response schemas; local authentication and authorization; project-scoped file IDs instead of arbitrary paths; consistent error codes; no credentials in responses; event streaming backed by persisted job/task events; tests for cross-project access and approval bypass. Until these exist, the prompt's HTTP endpoint matrix is **NOT_IMPLEMENTED**.
