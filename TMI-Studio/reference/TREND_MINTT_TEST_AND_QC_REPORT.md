# Test and quality-control evidence

Date: 2026-11-22. Source target: **0.4.14 candidate**. This report distinguishes the previous 0.4.13 release evidence from work added after it. Full 0.4.14 regression and package acceptance are pending; new code must not inherit the earlier release result.

## Recorded automated evidence

| Area | Evidence | Result and limit |
| --- | --- | --- |
| Regression suite | `docs/TEST_REPORT.md` | 135 tests passed in one Windows process. The separate connection-screen test passed in isolation. A single-process combined attempt crashed inside Tkinter at 91% with `0xc0000008`; this remains a test harness stability issue. |
| Local input/output task | `tests/test_input_manager.py`, `tests/test_output_manager.py`, `tests/test_universal_tasks.py` | Checks copied originals, hashes, actual-format validation, required QC output, state/dependency records and background inspection job. Only the local file-inspection adapter is covered. |
| Chat/tool orchestration | `tests/test_agent_runtime.py`, `tests/test_agent_chat_tools.py`, `tests/test_documentary_orchestration.py` | Fake-provider transports verify bounded tool calls, permissions and documentary checkpoints. They do not prove a paid live model account. |
| Video editing and rendering | `tests/test_chat_video_edit.py`, `tests/test_chat_composite_edit.py`, `tests/test_chat_split_merge.py`, `tests/test_media.py`, `tests/test_production_media.py`, `tests/test_render_short.py`, `tests/test_video_qc.py` | Real local FFmpeg/FFprobe operations and full-decode checks on test media. They do not establish a 10–12-minute owner-media production pass or subjective editorial quality. |
| Episode workflow | `tests/test_e2e_jagannath.py`, `tests/test_reviewed_workflow.py`, `tests/test_planning_pipeline.py` | Mock/local fixtures check package structure, stage gating and QC. Mock output is not publication evidence. |
| Approvals, jobs and connections | `tests/test_safety.py`, `tests/test_jobs.py`, `tests/test_job_recovery.py`, `tests/test_settings_connect_flow.py`, `tests/test_provider_diagnostics.py` | Tests use controlled/fake provider responses and check spend gates, interrupted work, connection state and key changes. They do not verify owner account health. |
| Windows onedir package | `docs/TEST_REPORT.md` | Built executable and installed Desktop copy launched against an isolated copy of the owner database; no startup error log. Executable hashes matched and the owner's `.env` hash was unchanged. Not an interactive visual or clean-install test. |
| New instruction/diagnostic slices | `tests/test_task_orchestrator.py`, `tests/test_local_commands.py` | Focused 7/7 tests passed after the 0.4.13 release. They cover conservative local inspection intent and exact read-only version command execution. These results do not mean the new code has passed a full regression or packaged Windows acceptance run. |
| Agent diagnostic tool exposure | `tmi/agent_runtime.py` declares `list_local_diagnostics` and `run_local_diagnostic` with permission checks | Source inspected. Final focused and full test results for this integration are pending. |

The 0.4.14 source includes `test_windows.bat`, which runs `tools/run_tests_windows.py`. That runner separates the core suite, the connection-screen Tk test and the Local tools Tk test into separate Python processes. It addresses the observed long-lived Tk interpreter crash by isolating interpreter lifetimes. Its presence is not a passing result; the final 0.4.14 run must still be recorded.

## Quality checks available now

- Input media: FFprobe format/stream metadata; optional full FFmpeg decode before a universal inspection task can pass.
- Output media on supported editing/rendering paths: stream/duration/dimension checks and full decode. Some workflows also check loudness and package manifests.
- Universal inspection report: mandatory report presence, hash, valid JSON, PASS checks and QC contract before COMPLETED.
- Documentary content: persisted source/evidence and editorial approval gates; those gates do not independently prove factual truth or licensing.

## Missing acceptance gates from the consolidated prompt

| Gate | Status |
| --- | --- |
| Controlled browser form submission with observed external result | **NOT_RUN**; no browser adapter. |
| Windows native application observe-act-verify test | **NOT_RUN**; no desktop controller. |
| General in-app command executor and build test | **NOT_RUN**. An exact read-only version-diagnostic slice has focused tests; arbitrary commands, scripts and builds are still unavailable. |
| PDF extraction/index/retrieval/deletion | **NOT_RUN**; no knowledge service. |
| Simulated external-action timeout and idempotent recovery | **NOT_RUN**; no external-action orchestrator. |
| Paid live OpenAI/Gemini/ElevenLabs or account integration | **NOT_RUN**; would require cost notice and approval. |
| Complete approved-media Episode 001 quality match/new episode | **NOT_RUN**; requires licensed assets, real provider output and owner editorial QC. |
| Interactive GUI usability and accessibility acceptance | **NOT_RUN**; launch smoke only. |

The release tests support a functional local test build. They do not support a production-ready claim for the full master prompt.
