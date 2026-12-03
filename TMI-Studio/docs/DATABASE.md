# TMI Studio database

## Engine choice: SQLite (PostgreSQL optional later)

TMI Studio is a single-user Windows desktop app. SQLite is the right engine for it:

- **Embedded.** No database server to install, start, patch, secure or give a password and a network port.
- **One file per database** under the user's data folder, so backup is a copy and the app is portable.
- **ACID transactions.** Every write is atomic and durable; a crash never leaves half a record.
- **WAL mode.** The UI reads while background jobs write; a writer waits (busy timeout) instead of failing.
- **Online backup API.** Consistent copies while the app is running.

PostgreSQL would add a service, credentials and an open port for no gain at one user. If a multi-user/server
edition is ever needed, every store talks SQL through a small class with a stable public API
(`Database`, `TaskStore`, `OrchestratorStore`, `DocStore`, ...), so a PostgreSQL adapter can be added behind
those APIs; the migration sets in `tmi/db_core/schemas.py` are the schema to port. Not planned now.

## Data folder

| Run mode | Data folder |
|---|---|
| Packaged app | `%LOCALAPPDATA%\TrendMinttStudio\data` |
| Source run | same OS folder (never inside the synced source checkout) |
| Override | `TMI_DATA_DIR` |

The database code never writes outside this folder.

## Every file

| File | Kind | Owner | Contents |
|---|---|---|---|
| `studio.db` | SQLite, **the application database** | `tmi/db.py`, `tmi/task_records.py`, `tmi/orchestrator/store.py`, `tmi/db_core/docstore.py` | agents, conversations, messages, jobs, **approvals (the one inbox)**, ledger, tool_executions, audit_events, model_usage, universal tasks, command executions, integration health, **task_records** (was `tasks.db`), **orch_*** (was `orchestrator.db`), **json_documents** (schedules, budgets, routines), legacy_imports, schema_version |
| `tmi.db` | SQLite (SQLAlchemy + Alembic) | `tmi/store` | queue_jobs views, records, owner_gate approval cards (mirrored into `studio.db`) |
| `memory/memory_v2.db` | SQLite | `tmi/memory/store.py` | the one memory store: facts (+FTS), profile, journal, workstreams, transcripts (+FTS) |
| `library/library.db` | SQLite | `tmi/library/store.py` | library index (+FTS); file contents in `library/blobs/` |
| `notifications/notifications.db` | SQLite | `tmi/notifications/store.py` | notifications, deliveries, prefs, push devices |
| `memory.db` | SQLite, legacy | `tmi/memory_store.py` | read once into `memory_v2.db`, never written |
| `tasks.db.migrated.bak`, `orchestrator.db.migrated.bak` | SQLite, read-only | — | the old files after their one-time copy into `studio.db`; kept for rollback |
| `schedules.json`, `budgets.json`, `routines/{routines,approvals,idempotency,filewatch}.json` | JSON mirror | `tmi/scheduler.py`, `tmi/budgets.py`, `tmi/routines/engine.py` | **source of truth is now `studio.db` `json_documents`**; the file is imported once and then rewritten after every commit so it stays readable for rollback. Hand edits are not read back. |
| `connectors.json` | JSON | `tmi/mcp_client.py` | MCP connector registry (secrets live in the vault, never here) |
| `diagnostics_status.json`, `encoders.json`, `memory_settings.json`, `code_recent.json`, `code_workspace/state.json`, `auto_runs/*.json`, `desktop_operator/*.json`, `chat_context/*.json` | JSON | various | small settings/state files (included in backups) |
| `backups/tmi-backup-*.zip` | zip | `tmi/db_core/backup.py` | backups (below) |
| `audit/audit.jsonl`, `logs/` | JSONL | `tmi/observability` | structured logs / legacy audit log |

**Decision on consolidation.** `studio.db` already held the approval inbox and the gate ledger, so the newer
stores (`tasks.db`, `orchestrator.db`) and the JSON stores that need transactional integrity were moved
*into* it rather than inventing a new file: approvals, spend, tasks and orchestrator checkpoints now commit
in one file. The name `studio.db` was kept because the UI, the legacy importer and the dashboard read it.
`tmi.db` stays separate (it has its own SQLAlchemy/Alembic toolchain); memory, library and notifications
stay separate (large FTS indexes, independent lifecycles) but use the same connection factory and runner.

## Connection factory (`tmi/db_core/connection.py`)

Every store opens SQLite through `connect()`: `journal_mode=WAL`, `foreign_keys=ON`, `busy_timeout=15000`,
`synchronous=NORMAL`. `tmi.db` (SQLAlchemy) applies the same pragmas via `apply_pragmas`.
Threading: stores with their own lock use one shared connection (`shared=True`); `TaskStore`,
`OrchestratorStore` and `DocStore` use `ThreadLocalConnections` (one connection per thread, closed when the
thread ends or on `close()`).

## Schema overview (application database)

```mermaid
erDiagram
    agents ||--o{ conversations : has
    agents ||--o{ messages : wrote
    conversations ||--o{ messages : contains
    agents ||--o{ tool_executions : ran
    conversations ||--o{ tool_executions : in
    approvals ||--o{ ledger : "authorises spend"
    ledger ||--o| model_usage : "one usage row per call"
    approvals ||--o{ audit_events : "approval.*"
    jobs }o--|| agents : "chat jobs (payload)"
    universal_tasks ||--o{ universal_task_dependencies : depends
    universal_tasks ||--o{ universal_task_events : transitions
    universal_tasks ||--o{ universal_validation_runs : validated
    universal_validation_runs ||--o{ universal_validation_results : results
    orch_tasks ||--o{ orch_subtasks : checkpoints
    orch_tasks ||--o{ orch_events : "event log"
    orch_agents ||--o{ orch_subtasks : "runs (by id in data)"
    task_records }o--o| approvals : "approval ids in data"
    json_documents ||--o{ legacy_imports : "json:<key> import record"
    schema_version }o--|| json_documents : "versions every component"
```

Key tables added by this work:

| Table | Columns (main) | Written by |
|---|---|---|
| `schema_version` | component, version, name, applied_at | migration runner (every managed file) |
| `audit_events` | ts, kind, action, actor, subject_type, subject_id, detail (JSON, no secrets) | approvals (requested/granted/denied/consumed), backup/restore/maintenance |
| `model_usage` | ts, ledger_id → ledger, provider, model, operation, run_id, episode_id, approval_id, input/output tokens, estimated/actual USD, mock, status (reserved/charged/unknown/mock) | every gate ledger write (`Database.add_ledger` / `update_ledger_entry`); backfilled from the existing ledger |
| `tool_executions` | agent_id, conversation_id, tool_name, arguments, result, status | every agent tool call (existing; now indexed) |
| `json_documents` | key, value (JSON), revision, updated_at | `DocStore` (schedules, budgets, routines) |
| `legacy_imports` | key, source, rows, sha256, imported_at | one-time imports (`db:tasks.db`, `db:orchestrator.db`, `json:<key>`) |
| `task_records` | id, created, updated, status, data | `tmi.task_records.TaskStore` |
| `orch_tasks`, `orch_subtasks`, `orch_events`, `orch_agents` | as before, prefixed | `tmi.orchestrator.store.OrchestratorStore` |

Public read APIs: `Database.audit_events(kind=, limit=)`, `Database.model_usage(provider=, limit=)`,
`Database.record_audit(...)`.

## Migrations (`tmi/db_core/migrations.py`, `tmi/db_core/schemas.py`)

- Each file holds one or more **components**; each component has numbered migrations `1..N` and its version
  in `schema_version`. `studio.db` holds `studio`, `app`, `task_records`, `orchestrator`; the other managed
  files hold `memory`, `library`, `notifications`.
- **Version 1 = the schema each store created before** (`IF NOT EXISTS` + the old column checks), so every
  existing file upgrades in place with no data loss (tested with fixtures of the old layouts).
- All pending migrations of a component run in **one `BEGIN IMMEDIATE` transaction**: on any error the file
  stays at its old version. Re-running applies nothing. `dry_run=True` runs them and rolls back.
- **Downgrades are refused**: a file written by a newer build (version above this build's head) raises
  `DowngradeRefused` instead of being opened, and so does an explicit lower target.
- Stores migrate on open; nothing to run by hand.

### Adding a migration

1. In `tmi/db_core/schemas.py` append `Migration(N+1, "short_name", "<SQL>")` (or a function taking the
   connection) to the right `MigrationSet`. Never edit a released migration.
2. Use plain statements (no `BEGIN`/`COMMIT`; the runner owns the transaction). `ALTER TABLE ADD COLUMN`,
   new tables and indexes, data backfills are fine.
3. Add a test that opens a file at the previous version and checks the data after upgrade.
4. `python -m tmi.db_core migrate --dry-run` to try it on a copy of real data, then `migrate`.

CLI (`TMI_DATA_DIR` or `--data-dir` selects the folder):

```
python -m tmi.db_core status [--integrity none|quick|full]
python -m tmi.db_core migrate [--dry-run]
python -m tmi.db_core backup [--note TEXT]
python -m tmi.db_core list
python -m tmi.db_core verify <backup.zip name>
python -m tmi.db_core restore <backup.zip name> --yes
python -m tmi.db_core maintenance [--vacuum]
```

## Backup and restore (`tmi/db_core/backup.py`)

**Backup** → `<data>/backups/tmi-backup-<UTC yyyymmdd-hhmmss>-<manual|scheduled|pre-restore>.zip`:
`manifest.json` (format, app version, every entry with size + SHA-256, integrity result and schema versions
of each database copy), `databases/<path>` (online copy via the SQLite backup API, consistent while the app
writes), `files/<path>` (the JSON files), `vault_references.json` (secret **names** and which provider keys are
set — **never values**; known secret values are also redacted from JSON copies). Library blobs and media are
not included (back up the data folder for those).

**Schedule and retention.** A daily backup thread starts with the app (first check ~10 minutes after start,
then hourly; a backup is made when the newest scheduled one is older than 23 h). Retention for scheduled
backups: newest per day for **7 days** + newest per ISO week for **4 weeks**. Manual backups are never deleted
automatically; the 5 newest pre-restore backups are kept. `TMI_AUTO_BACKUP=0` turns the thread off.

**Restore**: the backup is verified first (zip, manifest, every checksum, `PRAGMA integrity_check` of every
database copy) — a corrupt or tampered backup is refused and nothing changes. Then a **pre-restore safety
backup** is made, each database is copied back with the backup API (works while the app has the files open),
JSON files are written atomically and schemas are brought to head. Restart the app afterwards. To undo,
restore the safety backup.

**Maintenance**: `PRAGMA optimize`, WAL checkpoint (TRUNCATE), optional `VACUUM`, then `quick_check` /
`integrity_check` and `foreign_key_check`.

## HTTP API (owner session required)

| Method | Path | Notes |
|---|---|---|
| GET | `/api/v1/database/status?integrity=none\|quick\|full` | files, sizes, WAL size, journal mode, component versions vs head, Alembic revision, integrity, legacy files, backups, scheduler |
| POST | `/api/v1/database/backup` | `{"note": "..."}` → manual backup |
| GET | `/api/v1/database/backups` | list |
| GET | `/api/v1/database/backups/{name}/verify` | checksums + integrity |
| POST | `/api/v1/database/restore` | `{"backup": name}` → returns `confirm_token` (5 min, single use); repeat with `confirm_token` to restore |
| POST | `/api/v1/database/maintenance` | `{"vacuum": bool, "integrity": "quick"\|"full"}` |

Health: `/api/v1/health` has a `database` component (schema versions newer than the build, integrity, backup
age > 72 h → degraded).
