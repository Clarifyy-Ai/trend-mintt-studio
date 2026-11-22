# TMI Studio v0.6.0 - implementation report

Date: 2026-11-23. Not committed.

## Connection Diagnostics
Shows runtimes, ports and per-provider/connector status. Each provider has a Test button that only uses free checks (no paid generation). Route: `/api/diagnostics`.

## Unified task records
`tmi/task_records.py`: one record per task with 17 states (RECEIVED, ANALYZING, PLANNING, VALIDATING, WAITING_FOR_APPROVAL, EXECUTING, VERIFYING, DELIVERING, plus terminal and blocked states). Transitions are checked. Final status comes from evidence checks (image/video files, research results, terminal results, test results), not from what the model claims. Secrets are redacted. Route: `/api/tasks`.

## Preflight
`tmi/preflight.py` runs before any model call. It blocks the task when a required key, capability or budget is missing, or when the result would come from a mock. A blocked task uses zero tokens.

## Budgets
`tmi/budgets.py`: limits at application, project, episode (default Rs 5,000), task and provider level. Anti-splitting: a large job cannot be cut into smaller tasks to get under a limit. Route: `/api/budgets`.

## Voice privacy
`tmi/tools/voice.py`: recordings are deleted after transcription by default; retention is a setting; local speech-to-text is preferred; cloud STT asks for consent first; transcripts are not saved into memory.

## Approval binding (earlier same day)
Two test failures after the Codex hardening were fixed by scoping test/acceptance approvals to their own episode. Committed as 8e7bea9.

## Packaging
PyInstaller build plus `tools/assemble_windows_release.py` produced `dist-web-complete\TMI Studio` (7 required files verified). The previous Codex folder was kept as `TMI Studio.prev-codex`.
