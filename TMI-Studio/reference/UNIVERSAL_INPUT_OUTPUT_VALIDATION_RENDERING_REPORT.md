# Universal input, output, validation and rendering status

Date: 2026-11-22. This report tracks the owner's universal-engine requirement in
`UNIVERSAL_INPUT_OUTPUT_VALIDATION_RENDERING_REQUIREMENT.md`. It is an implementation
record, not a claim that every requested domain is complete.

## Implemented in this release

| Capability | Working path and evidence |
| --- | --- |
| Central local input register | `tmi/input_manager.py` copies source files into the profile, records SHA-256, rejects duplicate content, associates an existing episode project, and preserves the original. `tests/test_input_manager.py`. |
| Actual format inspection | Local PNG/JPEG/WebP, MP4/MOV/MKV/AVI/WebM, MP3/WAV/AAC/M4A/FLAC/OGG, TXT/MD/CSV/JSON/XML and ZIP have available inspectors. FFmpeg probe/decode is used for media. Unsupported formats are reported as unsupported. |
| Validation status | Input checks distinguish PASS, WARNING and FAIL. Media without full decode remains WARNING. The task runner requires a fresh full decode before execution. |
| Persistent task contract | `tmi/universal_tasks.py` and `tmi/db.py` store task specification, dependencies, plan, estimate, state transitions, validation runs/results and event history. Illegal state jumps are rejected. |
| Local execution path | File inspection runs in the production job lane and generates a structured JSON report. It uses no network, paid API, or upload. `tests/test_universal_tasks.py`. |
| Artifact registry | `tmi/output_manager.py` registers versioned local outputs, SHA-256, provenance, validation, QC state and manifest. Contract validation checks required outputs and their current hashes. `tests/test_output_manager.py`. |
| Desktop page | **Inputs & outputs** supports multi-file import, cancellation between files, full media validation, project selection, background inspection tasks, task audit details and registered artifact review. |
| Existing documentary pipeline | Episode, script, voice, scene editing, rendering, subtitles, Shorts, metadata and QC remain in their existing modules. Their existing gates are not yet unified under the new universal task contract. |

## Capability limits

| Requirement | Current status |
| --- | --- |
| Universal task execution across video, audio, images, documents, code, browser, research and spreadsheets | **Unavailable.** The universal task executor currently accepts local file inspection only. Existing documentary workflows use their own orchestration. |
| PDF, Office, SVG, YAML and code-project parsing | **Unavailable** in the central input manager. Files are rejected rather than marked valid without a parser. |
| Drag and drop, folders, clipboard, URL, browser, microphone, camera, cloud, API and MCP input | **Unavailable** in this release. Local multi-file picker is available. |
| Universal render queue, render profiles, hardware acceleration and automatic recovery | **Unavailable** in the universal engine. Existing FFmpeg rendering and background jobs have separate paths and checks. |
| Every-domain output validators and automated editorial QC | **Unavailable.** Local JSON inspection report has a strict machine-checkable contract. Images, audio and video can be registered but require human review for editorial approval. |
| Universal API endpoints for tasks and validation | **Unavailable.** This is a local desktop Python app with internal APIs. |
| Accurate task duration and paid cost prediction | **Unavailable.** The local inspection estimates storage, sets paid cost to zero and explicitly leaves duration unknown. |
| Live provider or end-to-end documentary acceptance | **Untested** in this work. No paid API call or external upload was made. |

## Completion rule

The local inspection task reaches COMPLETED only after input validation, execution,
report registration, artifact hash check and mandatory output QC pass. A blocked,
failed, skipped or warning result is preserved in the audit trail and cannot be
shown as a completed task. This completion rule currently applies only to the
local inspection adapter; the broader requirement remains open.

## Tests and packaging

Focused input/output/task tests passed locally. The split Windows suite passed:
135 tests in the main run plus the connection screen test in isolation. The
single-process combined suite reached 91% before a Windows Tkinter invalid-handle
crash; the screen test passed on its own. See `docs/TEST_REPORT.md`. The 0.4.13
Windows desktop package and the installed Desktop copy both launched with an
isolated copy of the owner database and no startup error log. Neither launch was
an interactive visual acceptance test.
