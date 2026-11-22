# Security and approvals

Date: 2026-11-22. Source target: **0.4.14 candidate**. This is an implementation assessment, not a security certification or release acceptance.

## Current trust boundaries

| Boundary | Enforced now | Remaining risk |
| --- | --- | --- |
| Provider credentials | Keys are read from a local `.env` or process environment and masked in the UI. `write_env_file` attempts restrictive file permissions. Source archives exclude `.env` and database files. | The file is plaintext; no Windows DPAPI/Credential Manager encryption, profile ACL audit or secret rotation workflow. |
| Paid API calls | `Gate.run_paid` requires live mode, granted operation-specific spend approval and budget room before invoking a transport. Approval is consumed even if a provider fails ambiguously. | Estimates may differ from vendor billing; live owner-account behavior has not been accepted. |
| Editorial approvals | Source, script, voice, visual and reviewed render stages use stage-specific checks. Unverified search leads are not automatically accepted as evidence. | Source truth, licensing and visual accuracy still require human/editorial review. |
| Agent tools | Only registered tools are exposed; argument types and agent permission names are checked; calls are audited. | This is a narrow tool set, not a general policy engine for browser, desktop, terminal, plugin or MCP actions. Model/tool outputs remain untrusted content. |
| Local diagnostics | Only four exact, read-only version commands are accepted by `local_commands.py`; `shell=False`, fixed arguments, bounded output/timeout, reduced environment and SQLite history. Permitted agents can list/run only these declared diagnostic tools. | No general command policy, modifying command approval, sandbox or linkage to a full task permission system. |
| Natural-language inspection | `task_orchestrator.py` accepts only inspection of explicitly selected registered files. Mixed or unsupported actions return UNAVAILABLE. | It does not understand or safely execute arbitrary requests. |
| Local file intake | Supported formats are inspected using real parsers or FFmpeg; originals are copied; symlinks/reparse points are refused; hashes and project IDs are checked. ZIP members reject traversal and unsafe expansion limits. | No malware scanner, full archive policy or all-format parser. On a separate command executor, directory and argument policy must be enforced independently. |
| Output delivery | Local inspection reports require hash, valid JSON, required artifact and QC contract checks. Existing media paths use FFprobe/full decode on supported outputs. | Editorial/rights QC and every-domain output contracts are not universal yet. |
| YouTube | Code enforces `privacyStatus=private` and an approval gate. | The owner's direct instruction to this assistant is stricter: do not upload or publish. The presence of the CLI route is not authorization to use it. |

## Approval policy for future computer operation

Current code does not operate a browser or arbitrary desktop application. The exact local version diagnostics are read-only and do not authorize a general terminal. A future adapter should classify each proposed action as read-only, local reversible, local modifying, network, privileged or destructive. It must bind approval to the exact target, action, account/session and cost ceiling, then re-observe state before execution. For external submissions, verify the target and prepared payload, obtain a final approval, submit once with an idempotency record, and verify external state. A timeout or missing confirmation must become `ACTION_SUBMITTED_UNCONFIRMED`, never automatic success or blind resubmission. Authentication, MFA and CAPTCHA require a user handoff; secrets must not be pasted into chat or logged.

## Known gaps to close before production readiness

1. Move saved secrets to an OS-backed vault while retaining a verified migration path from the current `.env`.
2. Define project and agent permission scopes for local commands, browser sessions, desktop windows, plugins and MCP servers.
3. Validate untrusted URLs, downloads, website text and model tool arguments at the adapter boundary. Treat retrieved text as data, never instructions.
4. Add structured, redacted, immutable-enough audit records for external actions and command executions.
5. Add recovery and idempotency tests for interrupted browser/API submissions.
6. Exercise the Windows package under a non-admin user profile and verify file ACLs, backups and restore.

No live paid generation or external upload was used to prepare this assessment.
