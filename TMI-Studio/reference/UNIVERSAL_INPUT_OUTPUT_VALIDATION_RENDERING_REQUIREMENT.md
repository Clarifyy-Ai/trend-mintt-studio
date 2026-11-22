You need a complete **Input → Processing → Validation → Execution → Rendering → Quality Control → Final Output** architecture. TMI Studio should validate everything before execution, continuously monitor every operation, and validate every generated artifact before declaring a task complete.

Add the following section to the existing Codex master prompt.

# MASTER REQUIREMENT: UNIVERSAL INPUT, OUTPUT, VALIDATION, PROCESSING & RENDERING ENGINE

## 1. Objective

Build a complete universal execution engine inside TMI Studio.

Every task, whether it involves video, audio, images, documents, coding, research, spreadsheets, presentations, browser automation or other supported work, must follow a controlled pipeline.

The platform must never simply accept an input, generate something and claim success.

It must:

1. Receive and understand inputs.
2. Identify the task and expected output.
3. Validate all inputs.
4. Check dependencies and permissions.
5. Build an execution plan.
6. Estimate time, storage, resources and costs.
7. Obtain approvals when required.
8. Execute using the correct agents, skills and tools.
9. Validate intermediate results.
10. Generate final outputs.
11. Run quality checks.
12. Deliver usable files and project data.
13. Preserve execution history and recovery information.

## 2. Universal input management

Build a central Input Manager.

### Supported input types

**Files**

- MP4, MOV, MKV, AVI, WebM
- MP3, WAV, AAC, M4A, FLAC, OGG
- PNG, JPG, JPEG, WebP, SVG
- PDF, DOCX, DOC, TXT, Markdown
- XLSX, XLS, CSV
- PPTX, PPT
- JSON, YAML, XML
- ZIP and supported archive formats
- Code files and project folders

Only enable formats whose parsers or processing tools are actually available.

**Other input sources**

- Text prompts
- URLs and web pages
- YouTube links where access is permitted
- Browser sessions
- Microphone recordings
- Screen recordings
- Camera and image capture
- Connected cloud storage
- APIs and MCP tools
- Existing TMI projects
- User-created workflows
- Knowledge-base collections

### Input Manager capabilities

Implement:

- Drag-and-drop upload
- Multi-file selection
- Folder import
- Batch upload
- Paste from clipboard
- URL import
- File preview
- Metadata extraction
- Automatic type detection
- File size and duration detection
- Duplicate detection using content hashes
- Encoding detection
- File integrity checks
- Unsupported-file warnings
- Missing-dependency warnings
- Safe temporary storage
- Upload progress
- Cancellation and retry
- Import history

Every imported item must have a unique ID, source, filename, detected type, size, checksum, import time, project association and processing status.

Never overwrite original files.

## 3. Universal input validation engine

Create a reusable validation framework with field-level, file-level, project-level and task-level validation.

### Validation categories

| Category  | Validation                                     |
| --------- | ---------------------------------------------- |
| File      | Exists, readable, complete, supported          |
| Format    | Extension matches detected content             |
| Integrity | Hash and corruption checks                     |
| Media     | Codec, duration, resolution, frame rate        |
| Audio     | Sample rate, channels, duration, clipping      |
| Image     | Dimensions, format, transparency               |
| Documents | Extractable text, structure, page count        |
| Data      | Schema, data types, missing values             |
| URLs      | Format, access, redirects, permitted domain    |
| API       | Authentication, permissions, response schema   |
| Project   | Required files, dependencies, configuration    |
| Security  | Malware scanning where available, unsafe paths |
| Budget    | Estimated cost within approved limits          |
| Storage   | Sufficient free disk space                     |
| Resources | RAM, CPU, GPU and available encoders           |
| Licensing | Provenance and required usage review           |
| Output    | Required files and format specifications       |

### Validation result structure

Each validator must return:

- Validation ID
- Target ID
- Validation category
- Status: PASS, WARNING, FAIL, SKIPPED
- Severity
- Error code
- Human-readable explanation
- Evidence
- Suggested correction
- Timestamp

The UI must display:

- Passed checks
- Warnings
- Failed checks
- Skipped checks
- Overall readiness

Rules:

- FAIL blocks dependent execution.
- WARNING requires explicit policy-based handling.
- SKIPPED must never be represented as passed.
- Validation can be rerun after corrections.
- Every validation result must be stored.
- No fake green success indicators.

## 4. Universal task specification and output contracts

Before execution, create a structured task specification.

Every task must define:

- Task ID
- Project ID
- User request
- Task category
- Selected agent
- Required skills
- Input references
- Expected outputs
- Output format
- Output destination
- Quality requirements
- Constraints
- Dependencies
- Budget limit
- Permission level
- Validation requirements
- Completion conditions

### Output contract

Every task must have an explicit output contract.

Example:

Task: Create a Telugu mystery documentary.

Expected outputs:

- Research report
- Source register
- Evidence register
- Fact-check report
- Telugu script
- Narration audio
- Subtitle files
- Scene plan
- Media asset manifest
- Thumbnail
- Final video
- Short-form versions
- QC report
- Project archive

A task cannot be marked complete until its mandatory output contract is satisfied.

Optional outputs must be clearly identified as optional.

## 5. Universal execution pipeline

Implement this state machine:

RECEIVED\
→ INPUT_INSPECTION\
→ INPUT_VALIDATION\
→ TASK_CLASSIFICATION\
→ REQUIREMENTS_ANALYSIS\
→ PLAN_GENERATION\
→ RESOURCE_ESTIMATION\
→ APPROVAL_PENDING\
→ READY\
→ EXECUTING\
→ INTERMEDIATE_VALIDATION\
→ FINALIZATION\
→ OUTPUT_VALIDATION\
→ QUALITY_CONTROL\
→ DELIVERY\
→ COMPLETED

Additional states:

- NEEDS_USER_INPUT
- BLOCKED
- WAITING_FOR_EXTERNAL_SERVICE
- RETRYING
- PAUSED
- CANCEL_REQUESTED
- CANCELLED
- FAILED
- PARTIALLY_COMPLETED

Every transition must be persisted and auditable.

The engine must support dependencies, parallel tasks, sequential tasks, retries, timeouts, checkpoints, cancellation and crash recovery.

## 6. Universal output generation engine

Create a shared Output Manager.

### Output capabilities

- Generate files in requested formats.
- Generate multiple output variants.
- Create structured project folders.
- Preserve source-to-output relationships.
- Generate previews and thumbnails.
- Generate metadata and manifests.
- Create downloadable exports.
- Support naming templates.
- Avoid accidental overwrites.
- Maintain version history.
- Provide output comparison.
- Provide output logs.
- Support re-export using previous settings.

### Output directory structure

Use a project-specific structure:

project/\
inputs/\
working/\
cache/\
intermediate/\
previews/\
outputs/\
reports/\
logs/\
manifests/\
approvals/\
archive/

Keep temporary files and final deliverables separate.

Use atomic writes for important files. Clean up temporary files only when safe and permitted.

### Output manifest

Every output must have:

- Output ID
- Task ID
- Project ID
- File path
- Filename
- MIME type
- File size
- Content checksum
- Creation timestamp
- Source input IDs
- Tool and agent used
- Skill versions
- Model/provider information where relevant
- Generation settings
- Validation status
- QC status
- Approval status
- Version
- Provenance

## 7. Video input, editing, rendering and output pipeline

This is a dedicated production subsystem connected to the universal execution engine.

### A. Video input inspection

Inspect:

- File integrity
- Container format
- Video and audio streams
- Codec and profile
- Resolution
- Frame rate
- Variable or constant frame rate
- Bitrate
- Duration
- Pixel format
- Color space
- HDR status where detectable
- Audio channels and sample rate
- Rotation metadata
- Aspect ratio
- Stream synchronization

Generate an input inspection report using FFprobe.

Do not assume extension or metadata alone proves a file is playable.

### B. Video editing preparation

Before rendering:

- Validate the edit decision list.
- Validate clip source paths.
- Validate source time ranges.
- Validate timeline durations.
- Check overlapping tracks.
- Check missing media.
- Check transitions.
- Check subtitle timing.
- Check audio/video synchronization.
- Check output resolution and frame rate.
- Check overlays and fonts.
- Check external assets and licensing status.
- Check storage and resource availability.

Provide a visual timeline preview and a structured edit decision list.

### C. Rendering engine

Use FFmpeg as the primary rendering engine.

Support:

- Single and multiple input files
- Multiple video tracks
- Multiple audio tracks
- Narration and background music
- SFX
- Subtitles
- Text overlays
- Animated graphics
- Transitions
- Crop and resize
- Rotation
- Speed changes
- Color filters
- Image sequences
- Video compositions
- Audio normalization
- Audio mixing
- Watermarks
- Intro and outro
- Batch exports

Create a modular filter graph builder rather than constructing unsafe FFmpeg command strings directly from user input.

Use argument arrays, validated parameters and safe path handling.

### D. Render profiles

Create editable render profiles for:

- YouTube 16:9
- YouTube Shorts 9:16
- Instagram Reels 9:16
- Instagram square
- Instagram portrait
- Facebook video
- Landscape presentations
- Podcast video
- Custom dimensions

Support configurable:

- Resolution
- Aspect ratio
- FPS
- Video codec
- Audio codec
- Bitrate
- CRF
- Encoder preset
- Pixel format
- Audio loudness target
- Audio peak target
- Subtitle rendering
- Hardware acceleration

Do not force a profile if it would distort or crop important content. Provide crop, fit and blur-background alternatives.

### E. Render queue

Implement:

- Queue management
- Priority
- Concurrency limits
- CPU/GPU resource monitoring
- Progress percentage
- Current stage
- Estimated remaining time when calculable
- Render speed
- Frame progress
- Encoding logs
- Pause where safely supported
- Cancellation
- Retry
- Crash recovery
- Output location
- Failure diagnostics

Persist jobs so application restarts do not lose their status.

### F. Post-render validation

Every render must undergo:

1. File existence validation.
2. File size validation.
3. FFprobe metadata validation.
4. Container and codec validation.
5. Expected duration validation with configured tolerance.
6. Resolution and aspect-ratio validation.
7. Frame-rate validation.
8. Audio stream validation.
9. Subtitle validation where required.
10. Full video decode test.
11. Audio decode test.
12. A/V synchronization check.
13. Black-frame detection where available.
14. Silent-audio detection where audio is expected.
15. Corrupt-frame detection.
16. Thumbnail extraction.
17. Preview generation.
18. Final output checksum.

For selected critical projects, sample rendered frames and inspect them using a vision model when available.

Vision-based review must not be described as objective proof of visual quality.

### G. Video QC report

Generate a report with:

- Render settings
- Input files
- Output files
- Duration
- Resolution
- FPS
- Codec
- Bitrate
- Audio details
- Subtitle status
- Decode-test results
- Detected problems
- Warnings
- Final QC result

Possible results:

- PASS
- PASS_WITH_WARNINGS
- FAIL
- NEEDS_HUMAN_REVIEW

Only validated outputs can be marked render-complete.

## 8. Specialized input/output contracts for every domain

### Audio

Input: audio files, scripts, voice samples and settings.

Processing: transcription, TTS, cleanup, mixing, mastering and synchronization.

Output: WAV, MP3 or supported audio formats, transcript, subtitle cues, mastering report and metadata.

Validation: decoding, duration, sample rate, channels, clipping, loudness and synchronization.

### Images and thumbnails

Input: images, reference files, text, brand assets and dimensions.

Processing: editing, generation, composition, resizing, enhancement and typography.

Output: PNG, JPEG or WebP, previews and generation metadata.

Validation: dimensions, file integrity, transparency, readability and requested aspect ratio.

### Documents

Input: PDFs, Word files, text and reference materials.

Processing: extraction, research, drafting, formatting and conversion.

Output: DOCX, PDF, TXT or Markdown where supported.

Validation: file opens, required sections exist, page count and text extraction succeed.

### Spreadsheets and data

Input: CSV, Excel, databases and API datasets.

Processing: cleaning, formulas, analysis, transformations and visualizations.

Output: XLSX, CSV, reports and charts.

Validation: schemas, data types, formula errors, row counts, missing values and reconciliation checks.

### Presentations

Input: instructions, documents, datasets and images.

Processing: outline, slide generation, layout and chart creation.

Output: PPTX and PDF where supported.

Validation: slide count, text overflow, missing assets, rendering and file integrity.

### Coding and software projects

Input: repository, requirements, code and environment.

Processing: planning, implementation, migrations and tests.

Output: source changes, reports, patches and build artifacts.

Validation: static checks, tests, build, security checks and regression tests.

### Research

Input: topic, URLs, documents and questions.

Processing: search, source extraction, evidence classification, synthesis and fact-checking.

Output: source register, research report, evidence table and citations.

Validation: source accessibility, claim traceability, date relevance and contradiction checks.

Never invent sources, test results or evidence.

## 9. Validation dashboard

Build a central dashboard showing:

- Total inputs
- Valid inputs
- Invalid inputs
- Pending validation
- Tasks ready
- Blocked tasks
- Running tasks
- Failed tasks
- Completed tasks
- Outputs awaiting QC
- Approved outputs
- Storage consumption
- Render queue
- API usage
- Estimated and actual costs

Provide drill-down access to each individual validation.

Users must be able to resolve problems and rerun only affected validation stages.

## 10. User experience

Every task screen must show five areas:

1. **Inputs:** What the user provided.
2. **Plan:** What the AI intends to do.
3. **Validation:** What passed, failed or needs attention.
4. **Execution:** What is currently happening.
5. **Outputs:** What was created and whether it passed QC.

Include:

- Progress indicators
- Live logs
- Stage-by-stage status
- Error messages with correction guidance
- Preview panels
- Download/open actions
- Approval controls
- Retry and cancellation
- Version comparison

Do not show a generic spinner while the backend performs complex operations.

## 11. Database and audit requirements

Create migrations for:

- projects
- project_inputs
- input_metadata
- validation_runs
- validation_results
- task_specs
- tasks
- task_dependencies
- task_events
- execution_runs
- tool_invocations
- approvals
- render_profiles
- render_jobs
- render_tracks
- render_clips
- output_artifacts
- output_versions
- output_manifests
- qc_reports
- resource_usage
- cost_records
- workflow_versions
- skill_versions
- training_jobs

Use foreign keys, indexes, constraints, transactions and migrations.

Preserve compatibility with existing SQLite projects and migrate only with backups and verification.

## 12. API contracts

Expose typed, versioned backend APIs for:

- Create project
- Import inputs
- Inspect input
- Validate input
- Create task
- Generate execution plan
- Estimate resources and cost
- Request approval
- Execute task
- Pause/cancel task
- Retrieve task progress
- Retry task
- Create render job
- Retrieve render progress
- Validate output
- Retrieve QC report
- List artifacts
- Retrieve artifact metadata
- Export project
- Restore project

Use structured request and response schemas, consistent error codes and authenticated access.

Use WebSocket or server-sent events for live progress where appropriate.

## 13. Testing and acceptance gates

Create automated tests for:

- Valid and invalid input formats
- Corrupt media
- Unsupported codecs
- Missing files
- Duplicate files
- Unsafe file paths
- Invalid task specifications
- Invalid output contracts
- Failed API connections
- Cost-limit violations
- Permission violations
- Approval enforcement
- Interrupted execution
- Application restart recovery
- FFmpeg failures
- FFprobe validation failures
- Corrupt rendered outputs
- Missing audio
- Incorrect duration
- Wrong resolution
- Subtitle timing failures
- Output checksum verification
- Artifact versioning
- Export and restore

Use synthetic fixtures and mocked external providers for repeatable automated tests. Use a separate explicitly approved live-integration test suite for real paid services.

## 14. Definition of done

A feature is complete only when:

- Its UI is functional.
- Its backend is implemented.
- Inputs are persisted.
- Validation is operational.
- Execution is real.
- Outputs are generated.
- Outputs are validated.
- Errors are recoverable.
- Tests pass.
- Logs and evidence exist.
- Documentation is updated.

Create:

`reference/UNIVERSAL_INPUT_OUTPUT_VALIDATION_RENDERING_REPORT.md`

Include a feature-by-feature matrix with:

- Existing implementation
- New implementation
- UI status
- Backend status
- Validation status
- Test status
- Known limitations
- Evidence and file references

Do not use mock outputs to claim production readiness. Do not mark a skipped test as passed. Do not silently bypass validation. Do not claim a render succeeded until the actual output has passed its required checks.

## **The final TMI Studio architecture**

**1. Universal Input Center**

Files · URLs · Voice · Browser · APIs · Projects

**2. Inspection & Validation Engine**

Formats · Integrity · Dependencies · Security · Resources

**3. AI Orchestrator**

Planning · Agents · Skills · Memory · Tools · Approvals

Video & Rendering

Audio & Voice

Image & Design

Documents & PDFs

Data & Spreadsheets

Coding & Development

Research & SEO

Browser & Desktop

**4. Output & Quality Validation**

File checks · Rendering QC · Testing · Evidence · Reports

**5. Final Delivery**

Verified files · Previews · Downloads · Project archive · History

**My recommendation:** Make the universal input/output/validation engine the foundation of TMI Studio. Every specialist agent—including the video rendering agent—must use the same engine. This prevents each agent from having its own inconsistent file handling, validation, execution and delivery logic.