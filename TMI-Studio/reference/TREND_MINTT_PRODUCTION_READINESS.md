# Production readiness review

Date: 2026-11-22. Source target: **0.4.14 candidate**. Decision: **not ready for the consolidated master prompt's production acceptance**. The last accepted installed launch evidence is for 0.4.13; the 0.4.14 full regression and package checks are pending. Preserve the existing documentary/editor paths while the missing systems are added.

## Operational status

| Capability | Decision | Evidence / acceptance blocker |
| --- | --- | --- |
| Start packaged Windows app with copied owner profile | **PASS, narrow smoke** | The installed executable remained running and produced no startup error log. No interactive owner acceptance, clean install or rollback test. |
| Local project/chat/job persistence | **PASS for tested paths** | SQLite and filesystem tests, prior migration smoke. Full recovery from interrupted render or external action is incomplete. |
| Approved paid provider access | **PARTIAL** | Spend gate and fake-transport tests exist; no owner-account paid run or current vendor billing verification. |
| Local media edit and technical QC | **PARTIAL** | Supported FFmpeg edits render and validate. Full documentary quality, semantic QC and advanced editor functions remain unaccepted. |
| Universal local file inspection | **PASS for supported formats and local report contract** | 0.4.13 tests verify input checks, state records, background job and output QC. It is not a universal multi-domain executor. |
| Natural-language autonomous employee | **BLOCKED** | Bounded documentary tool calls and a conservative file-inspection instruction slice exist, but general task interpretation and verified computer/browser/CLI actions do not. |
| Exact read-only local diagnostics | **PARTIAL** | Python/FFmpeg/FFprobe/Git version checks have fixed arguments, output verification and focused tests. Permitted agents can invoke only the declared checks. No modifying command, arbitrary terminal, build or test automation is enabled. |
| React/FastAPI application | **NOT_IMPLEMENTED** | Current app is Tkinter and internal Python services. UI/API migration must preserve parity. |
| Browser, desktop, authentication handoff | **NOT_IMPLEMENTED** | No controlled session adapter or observe-act-verify E2E proof. |
| Skills, knowledge, training, workflows, MCP/plugins | **NOT_IMPLEMENTED** as first-class systems | Catalog entries and prompts do not substitute for real registries/executors. |
| External publishing | **OUT OF SCOPE for this assistant** | Owner's direct instruction forbids uploading or publishing; private-only CLI code is present but unused. |

## Required evidence before a full production claim

1. One ordinary-language request must create a structured plan, select a permitted real executor, perform the action and verify an actual output. It must reject unsupported work clearly.
2. Browser, desktop and command adapters need bounded permissions, explicit session ownership and controlled local E2E tests, including failure and authentication handoff cases.
3. Existing documentary jobs must share task/output contracts without weakening source, rights, cost or editorial gates.
4. A complete new documentary and Shorts must be produced from reviewed sources and licensed assets, with actual provider expenses approved in advance, full media decode, loudness/frame checks and owner editorial QC.
5. All new adapters and UI controls need code, persistence, validation and tests. A modern frontend requires a live typed back-end API and one documented desktop startup path.
6. The Windows installer/updater needs clean install, existing-data migration, rollback, non-admin profile and crash recovery acceptance.
7. The combined Tkinter suite crash needs diagnosis or a stable split test protocol. `test_windows.bat` now runs Tk test files in separate Python processes; its final result and repeatability must be recorded before this is an accepted workaround. A single passing split run should not be described as full GUI stability.

No paid generation or external upload is part of this review. Costs for any future live provider test must be shown to the owner before execution.
