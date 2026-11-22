# Agent and skill catalog

Date: 2026-11-22. Source target: **0.4.14 candidate**. This is the catalog of executable definitions in the current app, pending full release acceptance. The larger specialist/skills list in the owner prompt is a requirement, not an installed marketplace.

## Seeded agents

`tmi/agents.py` seeds the following only when the agent table is empty. Owners can create, edit, delete and select agents through the GUI/CLI. Each agent has a provider (`openai` or `gemini`), model ID, context label, system prompt, memory text and enabled tool names. These records are editable, not versioned.

| Agent | Provider default | Current purpose | Constraint |
| --- | --- | --- | --- |
| Producer | OpenAI | Documentary planning and pipeline coordination | Must not invent sources, measurements, quotes or licenses; paid calls require spend approval. |
| Research | Gemini | Return retrieved leads and identify unverified material | Search leads are not independent fact verification. |
| Telugu script | OpenAI | Draft narration from reviewed source IDs | Unsupported facts must remain unverified. |
| Picture | Gemini | Shot planning and Commons candidate consideration | Illustration and licensing still require review. |
| QC | Gemini | Check technical/editorial readiness and mock status | Cannot declare a mock package publish-ready. |

The model IDs are configurable and should be selected after an account connection check; a configured key alone does not prove model availability. Live account acceptance has not been run by this audit.

## Callable tool set

The bounded runtime in `tmi/agent_runtime.py` exposes declared tools to list/create/open/inspect episode projects, inspect or advance a documentary plan/checkpoint, request approved research/script/voice work, inspect one job or attached media, list registered inputs, queue one supported local inspection, estimate local production cost and queue supported video edits. It also exposes `list_local_diagnostics` and `run_local_diagnostic` to permitted agents. Those tools accept only the four fixed read-only version checks in `local_commands.py`. `Tool.validate` checks declared argument shapes; `available_tools` filters by enabled names, and `dispatch` records success/failure. The runtime does not expose arbitrary Python, PowerShell, browser, desktop, file deletion or network operations. A paid live provider call still passes `Gate`.

Some local slash commands in `tmi/agents.py` handle status/jobs/estimates and related documentary actions without an LLM call. Mock replies are explicitly labeled. One chat conversation does not yet function as a universal multi-domain worker.

## Skills and training status

| Capability | State | Evidence / blocker |
| --- | --- | --- |
| Versioned skill registry with manifests, schemas, permissions and rollback | **NOT_IMPLEMENTED** | No registry service, database table or runtime skill invocation. |
| Skills marketplace and sandbox | **NOT_IMPLEMENTED** | No install/update/disable lifecycle or permission isolation. |
| Knowledge collections and retrieval | **NOT_IMPLEMENTED** | Freeform agent memory is not source-linked retrieval or document indexing. |
| Workflow learning from successful tasks | **NOT_IMPLEMENTED** | No candidate generation, review, versioning or evaluation loop. |
| Model fine-tuning/training integrations | **NOT_IMPLEMENTED** | No provider training jobs, datasets, cost estimates or evaluation. |
| Agent prompt and memory editing | **PARTIAL** | Persisted text fields and GUI controls exist; version history, privacy scope and evaluation do not. |

Do not treat Codex host skills, prompts in `config/`, or the five seeded agents as an in-app TMI skills marketplace. A future skill must have a validated input contract, declared allowed tools, bounded execution and output checks before it is selectable by an autonomous task.
