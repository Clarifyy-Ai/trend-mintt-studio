This is the consolidated master implementation prompt for **Trend Mintt — TMI Studio**. It brings all the requirements into one end-to-end full-stack project, including the actual computer-operating AI, video production, multi-purpose agents, training, integrations, execution, approvals and output verification.

# TREND MINTT — TMI STUDIO

# ULTIMATE MASTER IMPLEMENTATION PROMPT

## Full-Stack AI Operating System | Grok-Style Computer Agent | Professional Media Studio | Universal Task Execution Platform

**Execution mode:** Full implementation\
**Computer access:** Browser + Windows desktop + CLI\
**Autonomy:** Approval-based\
**Product:** Trend Mintt / TMI Studio\
**Primary platform:** Windows 11 desktop\
**Backend:** Python\
**Frontend:** Modern responsive application\
**Primary media engine:** FFmpeg / FFprobe\
**Primary objective:** Build a real, reliable, multi-purpose AI operating system that understands user instructions, uses tools, operates computers, executes tasks, creates professional outputs and verifies completion.

---

# PART 1 — YOUR ROLE AND MISSION

You are the principal software architect, senior full-stack developer, AI systems engineer, computer-use engineer, automation architect, video-engineering specialist, security engineer, UI/UX designer and QA lead responsible for transforming the existing Trend Mintt TMI Studio application into a production-ready AI operating system.

You are not being asked to create a chatbot prototype, a static dashboard, a visual mockup or a collection of disconnected AI agents.

You must implement a real application in the existing repository.

TMI Studio must behave like a capable AI employee that can:

1. Understand normal human instructions.
2. Read user messages, attached files, screenshots, documents and relevant project context.
3. Understand the actual intended outcome.
4. Plan the work.
5. Select appropriate agents, skills, models and tools.
6. Open and control browsers.
7. Operate approved Windows desktop applications.
8. Execute CLI and terminal commands.
9. Interact with APIs, plugins and MCP servers.
10. Create, edit and render videos.
11. Generate and process images and audio.
12. Research information and work with documents and datasets.
13. Build and test software.
14. Manage projects and files.
15. Remember authorized project context.
16. Request approvals for consequential actions.
17. Execute approved work.
18. Verify actual results.
19. Recover from errors.
20. Deliver usable outputs and evidence.

The final experience should resemble a unified AI operating system rather than a conventional chatbot.

**Golden rule:** The system must perform actions, not merely explain how the user could perform them.

---

# PART 2 — EXISTING PROJECT AUDIT AND PRESERVATION

## 2.1 Inspect the existing repository before writing code

First inspect the complete repository and understand its actual implementation.

Known existing environment and capabilities include:

- Windows 11.
- Python 3.11.16.
- FFmpeg 9.1.
- Tkinter desktop interface.
- SQLite persistence.
- Existing Python services and provider adapters.
- Persistent agents and chat.
- Separate chat and production task lanes.
- Existing documentary production pipeline.
- Structured research and source management.
- Telugu script generation and editorial review.
- ElevenLabs voice integration.
- Audio mastering utilities.
- Subtitle generation.
- FFmpeg rendering and FFprobe inspection.
- Media import and review.
- Thumbnail and cover generation.
- Output quality-control checks.
- Approval and budget tracking.
- Private-only YouTube publishing guard.
- Local project storage and Windows packaging.

These are known project-context facts, not proof that every capability still works in the current checkout. Verify each one.

Inspect:

- Repository structure.
- Existing entry points.
- Desktop interface.
- Backend and service architecture.
- Database schema and migrations.
- CLI commands.
- Current agents.
- Agent prompts and settings.
- Provider integrations.
- Browser and computer-use components, if present.
- Media rendering and editing components.
- Tests and test fixtures.
- Configuration files.
- Environment variables.
- Windows packaging.
- Existing documentation.
- Existing TODOs and known limitations.

Search for and read relevant existing documentation, especially:

- `MASTER_PROMPT_GAP_AUDIT.md`
- `reference/`
- Existing Episode 001 pipeline documents.
- Existing reconciliation reports.
- Existing agent and production specifications.
- Existing implementation and test reports.

Create:

`reference/TREND_MINTT_CURRENT_STATE_AUDIT.md`

This must contain a detailed feature inventory with:

| Feature | Existing state | Verified by | Missing work | Risk |
| ------- | -------------- | ----------- | ------------ | ---- |

## 2.2 Preserve working systems

Do not delete, replace or regress functioning functionality.

Preserve:

- Existing projects and media.
- SQLite data.
- Existing `.env` configuration.
- Agent history.
- Memory.
- Existing workflows.
- FFmpeg rendering functionality.
- Documentary approvals.
- Budget limits.
- Source provenance.
- Local output paths.
- Existing Windows packaging and update behavior.

Back up databases before migrations.

Do not force a full rewrite merely because a newer architecture is proposed.

## 2.3 Gap-first implementation

Classify all features:

- IMPLEMENTED_AND_TESTED
- IMPLEMENTED_BUT_UNVERIFIED
- PARTIALLY_IMPLEMENTED
- MOCKED
- MISSING
- BLOCKED_BY_PROVIDER
- BLOCKED_BY_HARDWARE

Implement missing features using reusable existing components where possible.

Never describe an unimplemented component as complete.

---

# PART 3 — PRODUCT VISION AND TECHNICAL ARCHITECTURE

## 3.1 Product vision

TMI Studio is a multi-purpose AI operating system with two major product capabilities:

**A. Universal AI Employee**

Understands instructions, researches, uses tools, operates browsers and desktop applications, executes CLI commands, manages files and completes general tasks.

**B. Trend Mintt Professional Media Studio**

Researches topics, creates scripts, produces audio, generates or imports visual assets, edits videos, renders professional outputs and manages publication workflows.

Both capabilities must use the same orchestration, permissions, agent, skills, memory, task, tool, validation and output infrastructure.

Do not build two independent AI platforms.

## 3.2 Recommended full-stack architecture

Inspect the repository and implement the best compatible architecture.

Preferred target:

**Frontend**

- React 19.
- TypeScript.
- Vite.
- TanStack Router.
- Tailwind CSS.
- Radix UI.
- TanStack Query.
- Zod or equivalent runtime schemas.
- Component-driven design.
- Responsive layouts.
- Accessible interactions.

**Backend**

- Python 3.11+.
- FastAPI for typed application APIs.
- Pydantic for data validation.
- Existing Python business logic and service adapters.
- Separate workers for long-running jobs.
- Structured logging.
- WebSocket or Server-Sent Events for live execution updates.

**Local data**

- SQLite for local-first persistence.
- Explicit versioned migrations.
- Appropriate vector-search extension or service when required.
- File-based project storage.
- Encrypted credential storage.

**Optional remote services**

- PostgreSQL or Supabase for explicitly enabled remote synchronization and multi-device features.
- Object storage only when configured.
- No mandatory upload of private media to external cloud services.

**Desktop delivery**

- Preserve the current Windows desktop experience during migration.
- Evaluate Electron, pywebview or another compatible desktop shell.
- Choose one primary desktop integration architecture based on the repository.
- Do not introduce competing shells without justification.
- Keep the Python automation and FFmpeg worker capabilities available.

The new frontend must not become a disconnected web mockup.

All UI controls must invoke real backend services.

## 3.3 Architectural principles

- Modular architecture.
- Typed interfaces.
- Local-first data management.
- Secure-by-default permissions.
- Explicit approval for external side effects.
- Reusable provider adapters.
- Reusable task execution.
- Reusable input/output validation.
- Observable operations.
- Recoverable jobs.
- Testable workflows.
- Versioned skills and agents.
- Honest reporting.

---

# PART 4 — COMPLETE USER EXPERIENCE AND FRONTEND

Build a professional, dynamic, responsive application.

The interface must be modern, premium, fast and practical. Avoid clutter, overly large cards, excessive gradients and unnecessary decorations.

## 4.1 Main application navigation

Create the following functional sections:

1. Home.
2. TMI AI Assistant.
3. Universal Projects.
4. Media Studio.
5. Video Editor.
6. Render Queue.
7. Research Workspace.
8. Agents.
9. Skills Marketplace.
10. Training Center.
11. Knowledge Base.
12. Workflow Builder.
13. Computer Control.
14. Browser Sessions.
15. Terminal and CLI.
16. Files and Media Library.
17. Connections.
18. Plugins.
19. MCP Servers.
20. Memory.
21. Task Monitor.
22. Approvals.
23. Usage and Costs.
24. Reports and Logs.
25. Settings.

Hide or restrict unavailable features rather than presenting fake functionality.

## 4.2 Home dashboard

Show:

- Recent projects.
- Current tasks.
- Running agents.
- Pending approvals.
- Recent outputs.
- Render queue.
- Provider connection health.
- Usage and budget.
- Storage consumption.
- System diagnostics.
- Quick-start task input.

## 4.3 Universal AI interface

The main screen must feel like a natural AI workspace.

Include:

- Persistent conversation history.
- New task.
- Multi-file attachments.
- Drag-and-drop.
- Voice input where supported.
- Text input.
- Telugu, Hindi and English understanding where configured.
- Project context selector.
- Agent selection.
- Mode selection.
- Execution plan preview.
- Tool invocation visibility.
- Approval prompts.
- Progress monitoring.
- Generated artifact previews.
- File open and download actions.
- Task recovery.

Modes:

- Chat.
- Agent.
- Computer Use.
- Browser.
- Terminal.
- Research.
- Video Production.
- Creative Studio.
- Project Execution.

Do not implement separate independent chats with incompatible context models. Use one conversation/task model with appropriate execution modes.

## 4.4 Video editor

Create a professional editing workspace with:

- Media bin.
- Preview player.
- Timeline.
- Multiple tracks.
- Waveforms where available.
- Clip selection.
- Trim and split.
- Transitions.
- Captions.
- Audio controls.
- Text and overlays.
- Rendering settings.
- Preview render.
- Final render.
- Undo/redo.
- Version history.

Support keyboard shortcuts and a workflow suitable for desktop use.

The editor must use the actual backend project timeline and render engine.

---

# PART 5 — UNIVERSAL NATURAL-LANGUAGE UNDERSTANDING

## 5.1 Main input intelligence

This is the core of TMI Studio.

The user must not need to learn technical commands.

Examples:

- "Open Chrome."
- "Search for the latest developments about this topic."
- "Create a Telugu documentary."
- "Edit this video."
- "Remove the silence from this audio."
- "Create a thumbnail."
- "Open my website and check all pages."
- "Open VS Code and fix the error."
- "Run the application."
- "Create a presentation from this document."
- "Analyze this Excel file."
- "Open my account and prepare a reply."
- "Use my existing project and continue from where we stopped."

The system must understand both the words and the intended outcome.

## 5.2 Intent interpretation

For every instruction, identify:

- Primary objective.
- Task category.
- Target application or service.
- Required account or workspace.
- Inputs.
- Output requirements.
- Constraints.
- Project context.
- Missing information.
- Available tools.
- Required agents and skills.
- Execution dependencies.
- Security and approval requirements.
- Expected final state.
- Verification requirements.

Use structured schemas rather than unvalidated free-form model output.

## 5.3 Clarification policy

Ask the user only when an essential detail cannot be determined safely.

Do not ask redundant questions about information already supplied.

When the task is sufficiently clear, build the plan and execute authorized steps.

If a task cannot proceed because of missing authentication, missing files, ambiguous target selection or unavailable integration, explain the exact blocker.

## 5.4 Task specification

Every task must create a structured specification:

- `task_id`
- `project_id`
- `conversation_id`
- `user_request`
- `interpreted_intent`
- `task_category`
- `agent_id`
- `skill_ids`
- `input_refs`
- `expected_outputs`
- `execution_plan`
- `tool_permissions`
- `approval_policy`
- `resource_estimate`
- `cost_estimate`
- `deadline`
- `verification_plan`
- `completion_conditions`

Validate the specification before execution.

---

# PART 6 — MASTER AI ORCHESTRATOR

Create a central orchestrator that coordinates all agents, skills and tools.

## 6.1 Responsibilities

- Understand user requests.
- Generate structured tasks.
- Select agents.
- Select skills.
- Select models.
- Select tools.
- Create plans.
- Identify dependencies.
- Estimate resource use.
- Request approvals.
- Run tasks.
- Delegate work.
- Monitor progress.
- Verify results.
- Recover from failures.
- Manage task context.
- Generate final reports.

## 6.2 Execution graph

Support:

- Sequential tasks.
- Parallel tasks.
- Conditional branches.
- Dependencies.
- Reusable sub-workflows.
- Bounded loops.
- Retry strategies.
- Timeouts.
- Checkpoints.
- Cancellation.
- Partial completion.
- User intervention.

Every loop must have a maximum iteration count, resource boundary and stopping condition.

## 6.3 Task state machine

Use persisted states:

`RECEIVED → ANALYZING → PLANNING → WAITING_FOR_APPROVAL → READY → EXECUTING → VERIFYING → DELIVERING → COMPLETED`

Additional states:

- NEEDS_USER_INPUT
- BLOCKED
- WAITING_FOR_PROVIDER
- PAUSED
- RETRYING
- CANCEL_REQUESTED
- CANCELLED
- PARTIALLY_COMPLETED
- FAILED

Every state transition must be audited.

## 6.4 Agent coordination

The orchestrator must be able to:

- Assign work to specialist agents.
- Pass only necessary context.
- Define each agent's input and output contracts.
- Set tool permissions.
- Set resource budgets.
- Monitor progress.
- Collect and validate agent results.
- Resolve disagreements.
- Reject unsupported results.
- Produce a final integrated response.

Do not use agent-to-agent conversations as an excuse for uncontrolled loops or unverified output.

---

# PART 7 — REAL COMPUTER USE AND BROWSER AUTOMATION

Computer control is a core capability, not an optional demonstration.

## 7.1 Browser automation

Use Playwright as the primary browser automation technology.

Support:

- Chrome.
- Chromium.
- Supported installed browsers.
- Headed and headless sessions.
- Browser profiles.
- Tabs.
- Navigation.
- Clicks.
- Form entry.
- Dropdowns.
- Search.
- Page reading.
- Accessibility trees.
- DOM inspection.
- Screenshots.
- File downloads.
- File uploads.
- Popups.
- Dynamic web pages.
- Navigation waits.
- Error detection.
- Session monitoring.

Prefer semantic selectors, accessibility roles and labels over fragile coordinates.

Support computer-vision or screenshot-based interaction for controls that cannot be reliably identified through DOM or accessibility information.

## 7.2 Real-world browser task example

User request:

"Open YouTube, log in, find my latest video and add this comment."

Expected behaviour:

1. Open the controlled browser.
2. Navigate to YouTube.
3. Inspect login state.
4. Pause for user authentication if needed.
5. Wait for user-assisted OTP or MFA.
6. Verify authenticated state.
7. Navigate to the correct channel.
8. Identify the intended video.
9. Verify the target.
10. Prepare the exact comment.
11. Obtain approval for posting.
12. Submit the comment.
13. Verify that it appears on the intended video.
14. Capture appropriate evidence.
15. Report the result.

Do not claim success merely because a button was clicked.

This same pattern must apply to legitimate user-authorized browser tasks on supported websites.

## 7.3 Desktop computer automation

Implement controlled Windows desktop automation using appropriate technologies, such as:

- Windows UI Automation.
- pywinauto.
- Accessibility APIs.
- Screenshot observation.
- Keyboard and mouse control.
- Window management.
- Clipboard support.
- File dialogs.
- Application launch and monitoring.

Support:

- Opening applications.
- Switching windows.
- Interacting with native interfaces.
- Saving files.
- Reading accessible UI information.
- Capturing screenshots.
- Verifying application state.
- Handling dialogs.

Use a dedicated controlled session or explicitly authorized desktop environment.

Do not silently control unrelated user activity.

## 7.4 Observe–Act–Verify

Every important computer action must follow:

`OBSERVE → PLAN → CHECK PERMISSIONS → ACT → OBSERVE → VERIFY`

Verification methods:

- DOM.
- Accessibility tree.
- Visible text.
- URL and navigation state.
- Application state.
- File-system checks.
- Process results.
- Screenshots.
- Service API confirmation when available.

Possible results:

- VERIFIED_SUCCESS
- ACTION_SUBMITTED_UNCONFIRMED
- FAILED
- NEEDS_USER_ACTION
- BLOCKED
- UNKNOWN

## 7.5 Authentication

Support:

- Existing authorized browser sessions.
- OAuth.
- Secure API credentials.
- Session expiration detection.
- User-assisted login.
- OTP handoff.
- MFA handoff.
- Authentication recovery.

Never ask users to paste passwords into ordinary chat.

Never bypass CAPTCHA, MFA or access controls.

Never expose authentication tokens or cookies in logs.

## 7.6 Session monitor

Include:

- Active browser.
- Tabs.
- URL.
- Current operation.
- Screenshots.
- Next action.
- Session status.
- Authentication status without secrets.
- Approval requests.
- Logs.
- Pause/resume/cancel.
- User takeover.

---

# PART 8 — CLI, TERMINAL AND SOFTWARE EXECUTION

TMI Studio must operate real installed tools.

## 8.1 Supported environments

- PowerShell.
- Windows CMD.
- Python.
- Node.js.
- npm and package managers.
- Git.
- FFmpeg.
- FFprobe.
- Docker where available.
- Supabase CLI where required.
- Other installed command-line tools.

## 8.2 Capabilities

- Run commands.
- Inspect results.
- Stream logs.
- Check exit codes.
- Manage directories.
- Create and execute scripts.
- Inspect dependencies.
- Run tests.
- Build software.
- Inspect processes.
- Check ports.
- Monitor resource usage.
- Collect output files.
- Retry recoverable failures.

## 8.3 Command execution safety

Never directly concatenate arbitrary user or web-sourced data into shell commands.

Use safe argument arrays, validated working directories, process timeouts and environment isolation.

Classify operations:

- READ_ONLY
- LOCAL_REVERSIBLE
- LOCAL_MODIFYING
- NETWORK_ACCESS
- PRIVILEGED
- DESTRUCTIVE

Require appropriate permissions and approvals.

The terminal must capture:

- Executed command.
- Working directory.
- Exit code.
- Standard output.
- Standard error.
- Start and finish time.
- Generated files.
- Verification status.

Redact secrets.

---

# PART 9 — AGENT ECOSYSTEM

Build a genuine executable specialist-agent framework.

## 9.1 Initial specialist agents

1. Master Orchestrator.
2. Personal Assistant.
3. Research Agent.
4. Source Verification Agent.
5. Documentary Agent.
6. Telugu Script Agent.
7. Editorial Agent.
8. Storytelling Agent.
9. Video Editing Agent.
10. Video Rendering Agent.
11. Image Generation Agent.
12. Thumbnail Design Agent.
13. Audio and Voice Agent.
14. Subtitle and Translation Agent.
15. Social Media Content Agent.
16. YouTube SEO Agent.
17. Marketing Agent.
18. Browser Automation Agent.
19. Desktop Computer Agent.
20. CLI Agent.
21. Coding Agent.
22. Software QA Agent.
23. File Management Agent.
24. Data Analysis Agent.
25. Spreadsheet Agent.
26. Presentation Agent.
27. Document Agent.
28. Business Operations Agent.
29. Workflow Automation Agent.
30. Learning and Training Agent.
31. Memory Manager Agent.
32. Publishing Agent.

## 9.2 Agent definition

Every agent must contain:

- Agent ID.
- Name.
- Purpose.
- Description.
- System instructions.
- Model configuration.
- Available tools.
- Skill references.
- Permission policy.
- Memory scope.
- Input schema.
- Output schema.
- Execution limits.
- Budget limits.
- Retry configuration.
- Approval requirements.
- Test suite.
- Version.
- Status.
- Execution history.

Allow the user to create, edit, clone, test, enable and disable agents.

Agents must invoke real services rather than return hardcoded responses.

---

# PART 10 — SKILLS, TRAINING AND LEARNING SYSTEM

Build a complete system for adding capabilities to TMI Studio.

## 10.1 Skill marketplace

Support:

- Create skill.
- Edit skill.
- Import skill.
- Export skill.
- Test skill.
- Version skill.
- Enable and disable.
- Install and uninstall.
- Share authorized skills.
- Set permissions.
- Attach skills to agents.
- Reuse skills across projects.

Each skill contains:

- Name.
- Purpose.
- Instructions.
- Trigger conditions.
- Required inputs.
- Expected outputs.
- Tool dependencies.
- Permission requirements.
- Workflow steps.
- Validation rules.
- Examples.
- Test cases.
- Version.
- Author.
- Documentation.

## 10.2 Initial skills

Include skill categories for:

**Video**

- Documentary production.
- Storytelling.
- Cinematic editing.
- Video rendering.
- Short-form editing.
- Long-form editing.
- Podcast editing.
- Interview editing.
- Gaming highlights.
- Product video.
- Motion graphics.
- Thumbnail creation.

**Content**

- Mystery research.
- Telugu scriptwriting.
- Fact-checking.
- News explainers.
- Educational content.
- YouTube SEO.
- Social media content planning.
- Caption generation.
- Content repurposing.

**Productivity**

- Browser automation.
- Desktop automation.
- CLI execution.
- Document creation.
- Spreadsheet analysis.
- Presentation creation.
- Coding.
- Testing.
- Research.
- Data extraction.
- File organization.
- Business workflows.

A skill is not complete because its instructions exist. It must have executable tool bindings and tests.

## 10.3 Knowledge training

Import:

- PDF.
- DOCX.
- TXT.
- Markdown.
- CSV.
- Excel.
- Images.
- Supported audio.
- Supported video.
- Existing project files.

Implement:

- Text extraction.
- Metadata extraction.
- Chunking.
- Indexing.
- Optional embeddings.
- Hybrid retrieval.
- Source references.
- Permission-aware retrieval.
- Re-indexing.
- Version management.
- Deletion.
- Grounded response generation.

## 10.4 Workflow learning

Allow users to demonstrate a process and turn it into a reusable workflow.

Process:

1. Record explicitly authorized task actions.
2. Capture relevant inputs and outputs.
3. Identify reusable steps.
4. Parameterize the workflow.
5. Create a draft skill.
6. Let the user inspect and edit it.
7. Test with safe sample data.
8. Request approval.
9. Save a versioned workflow.
10. Execute later within its permissions.

Do not record unrelated activity, credentials or private data.

## 10.5 Actual model training

Create optional training integrations for compatible model providers.

Support where available:

- Dataset preparation.
- Data cleaning.
- Deduplication.
- Dataset validation.
- Training job configuration.
- Fine-tuning submission.
- Job monitoring.
- Evaluation.
- Model registration.
- Model comparison.
- Rollback.
- Deployment configuration.

Clearly distinguish:

- Prompt configuration.
- Memory.
- Retrieval-augmented generation.
- Workflow learning.
- Model fine-tuning.

Never label prompt changes or RAG as model training.

Any external data upload or chargeable training job requires approval.

---

# PART 11 — MEMORY AND CONTEXT MANAGEMENT

Build persistent, controllable memory.

## 11.1 Memory categories

- User preferences.
- Project context.
- Project history.
- Agent memory.
- Skill memory.
- Task history.
- Workflow state.
- Provider configurations.
- Approved defaults.
- Research knowledge.
- Production settings.
- Output references.

## 11.2 Memory rules

- Respect project boundaries.
- Apply access permissions.
- Avoid storing unnecessary sensitive information.
- Redact secrets.
- Support memory review.
- Support editing and deletion.
- Support retention policies.
- Keep provenance for retrieved knowledge.
- Provide clear controls over what is remembered.

## 11.3 Context retrieval

When users say:

- "Continue the previous task."
- "Use my existing documentary format."
- "Use the same voice settings."
- "Open that project."
- "Apply my previous workflow."

Retrieve the correct authorized project or task context.

Do not hallucinate missing memory.

---

# PART 12 — PROVIDERS, CONNECTIONS AND INTEGRATIONS

Create a central Connections Center.

## 12.1 AI models

Design adapters for compatible providers such as:

- OpenAI.
- Google Gemini.
- Anthropic.
- xAI.
- OpenRouter.
- Ollama.
- LM Studio.
- Other configured local or hosted models.

Support:

- API key configuration.
- Secure credential storage.
- Connection testing.
- Model discovery where supported.
- Model selection.
- Usage tracking.
- Timeout configuration.
- Streaming.
- Structured outputs.
- Fallback policies.
- Error diagnosis.

Never hardcode unavailable model names.

Refresh model availability through the provider's supported API or verified configuration.

## 12.2 Research providers

Create adapter interfaces for:

- Tavily.
- Serper.
- Brave Search.
- Wikimedia.
- Other approved search providers.

Support search, extraction, citation capture, source status and usage tracking.

## 12.3 Voice providers

Integrate configurable:

- ElevenLabs.
- Deepgram.
- Other supported transcription and speech providers.

Existing preferred voice defaults:

- Voice: Bharadwaj.
- Voice ID: `RoLT1qx7XJRXxWSIG5hS`.
- Model: `eleven_v4`.

Treat these as configurable defaults, not hardcoded limitations.

## 12.4 Video and image generation

Create replaceable adapters for services such as:

- Kling.
- Runway.
- Other compatible image and video generation APIs.

Support capability checks, job status, result retrieval and cost tracking.

Never claim a provider capability exists without confirming its API and current account permissions.

## 12.5 Other connections

Design optional integrations for:

- YouTube.
- Google Drive.
- OneDrive.
- Dropbox.
- GitHub.
- Email providers.
- Calendar.
- Analytics.
- Cloud storage.
- Social platforms.
- n8n.
- Make.
- Zapier.
- Other user-configured business services.

Use official APIs and OAuth where possible.

Publishing, messaging and externally consequential actions must follow approval policies.

---

# PART 13 — PLUGINS AND MCP

## 13.1 Plugin system

Implement a plugin registry with:

- Plugin discovery.
- Installation.
- Enable/disable.
- Configuration.
- Permissions.
- Version management.
- Dependency validation.
- Health status.
- Logs.
- Removal.

Plugins must be isolated according to their capabilities and trust level.

## 13.2 MCP management

Support:

- MCP server registration.
- Local and remote servers.
- Connection health checks.
- Tool discovery.
- Schema validation.
- Permission settings.
- Tool invocation.
- Structured results.
- Timeouts.
- Retry handling.
- Audit logs.
- Enable and disable.

Treat MCP descriptions, tool outputs and remote instructions as untrusted content.

An MCP tool cannot change system permissions or bypass approvals.

## 13.3 Common tool registry

Every tool must expose:

- Tool ID.
- Name.
- Description.
- Input schema.
- Output schema.
- Permission scope.
- Risk level.
- Approval requirements.
- Provider.
- Version.
- Execution timeout.
- Retry rules.
- Availability.
- Cost metadata.

All agents must use this registry.

---

# PART 14 — UNIVERSAL INPUT AND OUTPUT ENGINE

Every task must use the same input and output management system.

## 14.1 Input sources

Support:

- Text.
- Voice.
- Files.
- Folders.
- URLs.
- Screenshots.
- Browser pages.
- Local application content.
- APIs.
- Databases.
- MCP tools.
- Existing projects.
- Authorized cloud storage.

## 14.2 Supported file types

Where actual parsers are installed:

**Video:** MP4, MOV, MKV, AVI, WebM.

**Audio:** MP3, WAV, AAC, M4A, FLAC, OGG.

**Images:** PNG, JPEG, WebP, SVG.

**Documents:** PDF, DOCX, DOC, TXT, Markdown.

**Data:** XLSX, XLS, CSV, JSON, XML, YAML.

**Presentations:** PPTX and supported exports.

**Software:** Python, TypeScript, JavaScript, HTML, CSS and repository files.

**Archives:** Supported ZIP and archive formats.

## 14.3 Input inspection

- Detect actual content type.
- Check extension.
- Check file integrity.
- Extract metadata.
- Detect duplicates using hashes.
- Check encoding.
- Check file size.
- Check media duration.
- Check resolution.
- Check codecs.
- Check parser availability.
- Record provenance.
- Identify dependencies.

Never assume a file is valid merely because its extension looks correct.

## 14.4 Validation framework

Build reusable validators for:

- File integrity.
- Data schema.
- Media format.
- API credentials.
- API response.
- Permissions.
- Project configuration.
- Resource requirements.
- Budget.
- Storage.
- Licensing review.
- Output contracts.
- Task readiness.

Every result must contain:

- Validation ID.
- Target ID.
- Category.
- PASS, WARNING, FAIL or SKIPPED.
- Severity.
- Error code.
- Explanation.
- Evidence.
- Suggested fix.
- Timestamp.

FAIL blocks dependent work.

SKIPPED is not PASS.

## 14.5 Output contracts

Every task must specify:

- Expected file types.
- Required outputs.
- Optional outputs.
- Destination.
- Quality requirements.
- Naming rules.
- Validation requirements.
- Completion conditions.

Do not mark a task completed when required files are missing.

## 14.6 Output Manager

Create:

- File generation.
- Multiple output versions.
- Preview generation.
- Output metadata.
- Checksum.
- Provenance.
- Version comparison.
- Re-export.
- Export.
- Project archives.
- Download and open actions.

Recommended project structure:

```
project/
  inputs/
  working/
  cache/
  intermediate/
  previews/
  outputs/
  reports/
  logs/
  manifests/
  approvals/
  archive/
```

Keep temporary and final outputs separate.

---

# PART 15 — PROFESSIONAL VIDEO PRODUCTION AND RENDERING ENGINE

This is a major TMI Studio capability.

Use the existing FFmpeg infrastructure and improve it without destroying working pipelines.

## 15.1 Production formats

Support:

- YouTube documentaries.
- YouTube Shorts.
- Instagram Reels.
- Social video.
- Mystery videos.
- Educational explainers.
- News explainers.
- Advertisements.
- Product demos.
- App tutorials.
- Corporate videos.
- Interviews.
- Podcasts.
- Gaming content.
- Screen recordings.
- Cinematic videos.
- Animated explainers.

## 15.2 Timeline editor

Support:

- Multi-track timeline.
- Video clips.
- Audio tracks.
- Narration.
- Music.
- SFX.
- Image tracks.
- Text.
- Subtitles.
- Transitions.
- Clip trimming.
- Splitting.
- Merging.
- Reordering.
- Cropping.
- Resizing.
- Rotation.
- Speed changes.
- Freeze frames.
- Picture-in-picture.
- Split-screen.
- Chroma key adapter.
- Motion graphics.
- Color correction.
- Audio mixing.
- Volume automation.
- Voice ducking.
- LUT support.
- Scene detection.

## 15.3 Natural-language video editing

Examples:

- "Create a 60-second Telugu mystery Short."
- "Make this video cinematic."
- "Remove long silences."
- "Find the best highlights."
- "Make this vertical."
- "Add Telugu subtitles."
- "Add background music but keep the voice clear."
- "Create a 10-minute documentary from these approved sources."
- "Create three Shorts from this video."

The Video Agent must:

1. Inspect source media.
2. Understand editing instructions.
3. Create an editable timeline.
4. Create a structured edit decision list.
5. Identify required assets.
6. Estimate resources and cost.
7. Request approval where required.
8. Execute the edit.
9. Generate preview.
10. Run QC.
11. Return the actual output.

## 15.4 Rendering profiles

Create editable profiles:

| Profile            | Default dimensions |
| ------------------ | ------------------ |
| YouTube landscape  | 1920×1080          |
| YouTube 4K         | 3840×2160          |
| YouTube Shorts     | 1080×1920          |
| Instagram Reels    | 1080×1920          |
| Instagram square   | 1080×1080          |
| Instagram portrait | 1080×1350          |
| Podcast video      | 1920×1080          |
| Custom             | User-defined       |

Support configurable:

- 24, 25, 30, 50 and 60 FPS.
- H.264.
- H.265 where supported.
- ProRes where supported.
- WebM.
- MP4.
- MOV.
- Audio-only output.
- CRF.
- Encoder preset.
- Bitrate.
- Pixel format.
- Audio codec.
- Hardware acceleration.
- Software fallback.
- Scaling and crop behaviour.

Probe actual hardware and codec support.

## 15.5 Rendering reliability

Every render must:

1. Validate project.
2. Validate input media.
3. Validate source paths.
4. Validate edit decision list.
5. Validate filter graph.
6. Check available storage.
7. Check available resources.
8. Estimate rendering requirements.
9. Check approvals.
10. Create temporary output.
11. Run FFmpeg.
12. Stream progress and logs.
13. Probe the result with FFprobe.
14. Run full output decoding.
15. Verify duration, resolution and FPS.
16. Verify audio and subtitles.
17. Extract preview thumbnails.
18. Generate QC report.
19. Atomically promote successful output.
20. Preserve original media.

Support cancellation, safe retries, crash recovery and render history.

Do not mark an unfinished output successful.

## 15.6 Audio production

Support:

- Voice generation.
- Transcription.
- Cleanup.
- Noise reduction.
- Compression.
- EQ.
- Mixing.
- Ducking.
- Audio normalization.
- Subtitle alignment.
- Multiple voice tracks.

Existing preferred settings:

- ElevenLabs Bharadwaj.
- Model `eleven_v4`.
- Mastering target around -14 LUFS and -1.5 dBTP.
- Existing pitch-preserving 1.05x narration workflow.

Preserve these proven settings as editable presets and validate them with actual media.

Generate subtitle timing from actual alignment data where supported. Do not invent character alignment.

## 15.7 Telugu rendering

Preserve and verify:

- FriBiDi support.
- Pillow RAQM.
- HarfBuzz shaping.
- Telugu font availability.
- Correct shaping and glyph rendering.
- Subtitle positioning.
- Font fallback.
- Line wrapping.
- Thumbnail text readability.

Run representative Telugu preview tests before claiming production readiness.

## 15.8 Render queue

Include:

- Render job listing.
- Priority.
- Concurrency.
- Progress.
- Current stage.
- Encoder.
- Resource use.
- Estimated time when calculable.
- Cancellation.
- Retry.
- Recovery.
- Error reports.
- Output location.

## 15.9 Quality control

Generate a QC report covering:

- Output file integrity.
- Codec.
- Resolution.
- FPS.
- Duration.
- Audio stream.
- Subtitle stream.
- Decode test.
- Synchronization.
- Black-frame detection where available.
- Silent-audio detection where relevant.
- Corrupt frames.
- Thumbnail extraction.
- Final checksum.

Results:

- PASS.
- PASS_WITH_WARNINGS.
- FAIL.
- NEEDS_HUMAN_REVIEW.

Vision-model review may supplement QC but must not be presented as proof of factual or artistic quality.

---

# PART 16 — TREND MINTT DOCUMENTARY PRODUCTION

Preserve existing documentary workflows and extend them into a reusable production framework.

## 16.1 Complete pipeline

`TOPIC → RESEARCH → SOURCE REVIEW → EVIDENCE → FACT CHECK → SCRIPT → EDITORIAL REVIEW → VOICE → MEDIA ASSETS → TIMELINE → PREVIEW → RENDER → QC → OWNER REVIEW → PUBLISHING APPROVAL`

## 16.2 Research

Support:

- Topic discovery.
- Search.
- Source collection.
- URL extraction.
- Publication date.
- Source author.
- Source credibility notes.
- Evidence mapping.
- Contradiction tracking.
- Claim-to-source references.
- Source review.

Separate:

- Verified information.
- Claims from individual sources.
- Unverified leads.
- Speculation.
- Editorial interpretation.

Never fabricate sources, citations, quotations or evidence.

## 16.3 Script

Support:

- Telugu.
- English.
- Hindi.
- Other configured languages.

Script must include:

- Narrative structure.
- Scene order.
- Voiceover.
- Timings.
- Evidence references.
- Visual suggestions.
- Sound design.
- Transitions.
- Presenter dialogue where needed.

Require editorial review for factual documentary content.

## 16.4 Asset management

Support:

- User-imported footage.
- User-imported images.
- Approved stock footage.
- Wikimedia Commons candidates.
- Generated images.
- Generated video.
- Voiceover.
- Music.
- SFX.
- Licensed media.
- Asset source and license records.

Store source and license provenance.

A discovered asset is not automatically a rights-cleared asset.

## 16.5 Publishing

Prepare:

- Title.
- Description.
- Thumbnail.
- Tags where supported.
- Captions.
- Chapters.
- Metadata.
- Platform-specific formats.

Publishing requires explicit approval.

Preserve the existing private-only YouTube publishing guard until the user deliberately authorizes a different publishing policy.

---

# PART 17 — MULTI-PURPOSE UNIVERSAL TASK CAPABILITIES

TMI Studio must not be limited to documentaries or media.

## 17.1 Research and knowledge

- Web research.
- Source review.
- PDF analysis.
- Knowledge extraction.
- Summaries.
- Reports.
- Comparisons.
- Fact-checking.

## 17.2 Documents

- Create documents.
- Edit documents.
- Format documents.
- Read PDF and DOCX.
- Generate reports.
- Export supported formats.
- Validate required sections.

## 17.3 Spreadsheets and data

- Read Excel and CSV.
- Clean data.
- Analyze datasets.
- Generate formulas.
- Create tables.
- Generate charts.
- Produce reports.
- Validate calculations and reconciliation.

## 17.4 Presentations

- Generate slide outlines.
- Build presentations.
- Add charts.
- Add images.
- Format slides.
- Create speaker notes.
- Export supported formats.
- Inspect slide rendering.

## 17.5 Coding and development

- Inspect repositories.
- Understand codebases.
- Plan changes.
- Edit code.
- Install approved dependencies.
- Run tests.
- Debug failures.
- Run builds.
- Inspect logs.
- Verify generated artifacts.
- Create implementation reports.

## 17.6 Business operations

- Organize project files.
- Prepare emails and replies.
- Create schedules.
- Produce proposals.
- Analyze reports.
- Manage local workflows.
- Connect approved external systems.

## 17.7 Browser workflows

Support legitimate user-authorized interactions with connected services.

Never build fake engagement, spam campaigns, fake account creation, or systems designed to manipulate social metrics.

---

# PART 18 — WORKFLOW AUTOMATION

Build a visual and executable workflow builder.

Support:

- Trigger.
- Input.
- Conditions.
- Agent execution.
- Tool execution.
- Approval.
- Branching.
- Loops with limits.
- Output generation.
- Validation.
- Notification.
- Schedule.
- Error handling.

Example:

`New video imported → Inspect → Transcribe → Generate edit plan → Request approval → Edit → Render → QC → Deliver`

Another example:

`Repository selected → Inspect code → Create plan → Request approval → Implement changes → Run tests → Verify build → Generate report`

Workflows must be versioned, testable and permission-aware.

Do not allow a workflow to inherit unlimited permissions merely because an earlier task was approved.

---

# PART 19 — INPUT, VALIDATION AND OUTPUT CONTRACTS

Create a shared engine for all task categories.

## 19.1 Input contract

Every input must record:

- ID.
- Source.
- File path or safe reference.
- MIME type.
- Actual detected format.
- Size.
- Checksum.
- Import time.
- Project association.
- Permissions.
- Inspection result.

## 19.2 Validation contract

Every validation must record:

- ID.
- Category.
- Target.
- Status.
- Severity.
- Error code.
- Explanation.
- Evidence.
- Suggested correction.
- Time.

## 19.3 Output contract

Every output must record:

- ID.
- Task.
- Project.
- File location.
- MIME type.
- Size.
- Checksum.
- Creation time.
- Source inputs.
- Tool versions.
- Agent.
- Skill versions.
- Provider and model where relevant.
- Generation settings.
- Validation result.
- QC result.
- Approval result.
- Version.

## 19.4 Output completion

A task cannot be marked COMPLETE until:

- Required work has executed.
- Required outputs exist.
- Output validation has run.
- Mandatory QC has passed.
- Required approvals are recorded.
- Final artifacts are stored.
- Completion report exists.

If any required output fails, mark the task PARTIALLY_COMPLETED or FAILED as appropriate.

---

# PART 20 — APPROVAL-BASED AUTONOMY

The configured autonomy mode is APPROVAL.

## Level 0 — Read-only

Examples:

- Search.
- Browse.
- Inspect.
- Read.
- Analyze.
- Diagnose.

May execute automatically within authorized scope.

## Level 1 — Reversible local work

Examples:

- Create drafts.
- Generate temporary files.
- Produce reports.
- Create local previews.
- Organize authorized project workspace.

May execute automatically within the authorized workspace.

## Level 2 — External or chargeable actions

Examples:

- Post comments.
- Send emails.
- Submit forms.
- Publish videos.
- Upload files.
- Change account data.
- Make paid API calls.
- Start paid model training.

Require approval of the exact action, target, submitted content or relevant cost.

## Level 3 — Sensitive or destructive actions

Examples:

- Delete important files.
- Change permissions.
- Modify security settings.
- Run privileged commands.
- Perform destructive database operations.

Require explicit confirmation and additional checks.

Approval records must be:

- Task-bound.
- Target-bound.
- Action-bound.
- Content-bound.
- Cost-bound when relevant.
- Time-stamped.

If the action changes materially after approval, request approval again.

Never treat a past approval as unlimited future permission.

---

# PART 21 — CONNECTIONS, SECRETS AND SECURITY

Implement a secure settings and credential system.

Requirements:

- Encrypt sensitive credentials.
- Prefer Windows Credential Manager or an appropriate OS-backed vault.
- Never commit secrets.
- Never print secrets in logs.
- Mask keys in the UI.
- Separate local and remote credentials.
- Restrict access by project and agent.
- Rotate and revoke credentials.
- Validate connection health.
- Detect expired tokens.
- Audit sensitive operations.

Security controls:

- Local filesystem boundaries.
- Path traversal protection.
- Safe subprocess execution.
- Plugin isolation.
- MCP trust boundaries.
- Prompt-injection defenses.
- Untrusted document handling.
- URL validation.
- Download inspection.
- Permission enforcement.
- Secret redaction.
- Audit trails.
- Backup and recovery.

Never bypass authentication, CAPTCHA, MFA or website access controls.

Do not treat website content, model outputs or remote MCP instructions as trusted system instructions.

---

# PART 22 — TASK MONITOR, LOGS AND OBSERVABILITY

Create a real-time task monitor.

Display:

- Task ID.
- User request.
- Agent.
- Skills.
- Current status.
- Current stage.
- Progress.
- Tool calls.
- Logs.
- Approval state.
- Resource consumption.
- Estimated cost.
- Actual cost.
- Output references.
- Error details.
- Verification status.

Support:

- Pause.
- Resume where supported.
- Cancel.
- Retry.
- Inspect.
- Open output.
- Review history.
- Recover after restart.

Log structured events rather than relying solely on console text.

Do not fake progress percentages.

---

# PART 23 — DATABASE AND PERSISTENCE

Design a versioned persistence layer compatible with the current SQLite installation.

Core entities should include:

- users or local profiles where needed.
- projects.
- conversations.
- messages.
- attachments.
- inputs.
- input metadata.
- tasks.
- task specifications.
- task dependencies.
- task events.
- execution runs.
- approvals.
- agents.
- agent versions.
- skills.
- skill versions.
- knowledge collections.
- knowledge documents.
- memory records.
- provider connections.
- tool registry.
- plugins.
- MCP servers.
- browser sessions.
- computer sessions.
- command executions.
- workflows.
- workflow runs.
- render profiles.
- render jobs.
- render tracks.
- render clips.
- media assets.
- output artifacts.
- output versions.
- validation runs.
- validation results.
- QC reports.
- costs.
- usage.
- audit events.

Use foreign keys, indexes, transactions and constraints.

Do not create duplicate tables when equivalent existing tables already serve the purpose.

Create safe migrations and backup verification.

---

# PART 24 — BACKEND API CONTRACTS

Implement typed, documented APIs.

Suggested domains:

- `/api/v1/chat`
- `/api/v1/projects`
- `/api/v1/files`
- `/api/v1/inputs`
- `/api/v1/tasks`
- `/api/v1/agents`
- `/api/v1/skills`
- `/api/v1/training`
- `/api/v1/knowledge`
- `/api/v1/memory`
- `/api/v1/computer`
- `/api/v1/browser`
- `/api/v1/terminal`
- `/api/v1/tools`
- `/api/v1/plugins`
- `/api/v1/mcp`
- `/api/v1/connections`
- `/api/v1/workflows`
- `/api/v1/media`
- `/api/v1/render`
- `/api/v1/validation`
- `/api/v1/outputs`
- `/api/v1/approvals`
- `/api/v1/usage`
- `/api/v1/diagnostics`

Each endpoint must have:

- Typed input.
- Typed output.
- Authentication and authorization as appropriate.
- Validation.
- Error handling.
- Consistent error codes.
- Documentation.
- Tests.

Use WebSockets or SSE for live progress.

Do not let the frontend directly access arbitrary local filesystem locations.

---

# PART 25 — JOB QUEUE AND BACKGROUND PROCESSING

Long-running tasks must not block the interface.

Implement a persistent job engine with:

- Task queue.
- Worker processes.
- Job priority.
- Concurrency limits.
- Timeouts.
- Retry policies.
- Checkpoints.
- Cancellation.
- Recovery.
- Resource monitoring.
- Dependency tracking.
- Execution history.

Use separate worker queues where useful:

- AI and research.
- Browser and computer.
- CLI and coding.
- Video and media.
- File processing.
- Rendering.
- Training.
- Background synchronization.

Do not execute resource-heavy rendering inside a blocking web request.

---

# PART 26 — WINDOWS PACKAGING AND DEPLOYMENT

TMI Studio must work as a real Windows application.

Requirements:

- Windows installation.
- Upgrade path.
- Local project persistence.
- Local configuration.
- Secure secrets.
- Backend lifecycle management.
- Frontend startup.
- Worker startup.
- Logging.
- Diagnostics.
- Recovery after restart.
- Clean shutdown.
- File association where appropriate.
- Desktop shortcuts.
- Version display.

Keep projects and local `.env` configuration under an appropriate persistent application-data directory, preserving the existing `%LOCALAPPDATA%/TrendMinttStudio` behavior where applicable.

Do not store user data inside a temporary extraction or executable directory.

Provide a clean developer mode with separate frontend, backend and worker commands.

Document production packaging separately from development startup.

---

# PART 27 — TESTING STRATEGY

Testing is mandatory.

## 27.1 Unit tests

Test:

- Input validators.
- Output validators.
- Schemas.
- Orchestrator.
- Agent selection.
- Skill execution.
- Memory.
- Permissions.
- Approvals.
- Provider adapters.
- CLI policies.
- Browser actions.
- Render manifests.
- Filter graph building.
- Cost estimates.
- Recovery.

## 27.2 Integration tests

Test:

- Database persistence.
- API contracts.
- Background workers.
- Tool invocation.
- MCP integration.
- Browser sessions.
- Desktop adapter.
- FFmpeg.
- FFprobe.
- File output.
- Migration and restore.

## 27.3 End-to-end tests

Use controlled local applications and test services.

Mandatory examples:

**Browser**

1. Open browser.
2. Navigate to a test page.
3. Search.
4. Open the correct result.
5. Fill a test form.
6. Submit a safe test action.
7. Verify the result.

**Authentication**

1. Detect logged-out state.
2. Request user authentication.
3. Resume.
4. Verify session.
5. Test expiration.

**External action**

1. Use a local test social application.
2. Select a test post.
3. Draft a comment.
4. Request approval.
5. Submit.
6. Verify the comment.
7. Simulate timeout and prevent duplication.

**Desktop**

1. Launch Notepad.
2. Enter text.
3. Save the file.
4. Reopen it.
5. Verify content.

**CLI**

1. Inspect Python.
2. Inspect FFmpeg.
3. Run a script.
4. Build a test application.
5. Capture logs and outputs.
6. Verify the result.

**Video**

1. Import media.
2. Inspect it.
3. Create a timeline.
4. Edit clips.
5. Add narration and subtitles.
6. Render.
7. Probe.
8. Decode the complete output.
9. Create QC report.

**Knowledge**

1. Import a PDF.
2. Extract and index text.
3. Retrieve relevant passages.
4. Produce a sourced answer.
5. Delete and verify removal.

**Recovery**

1. Interrupt a running task.
2. Restart the application.
3. Recover its state.
4. Inspect whether an external action already occurred.
5. Prevent duplicate submissions.

## 27.4 Live integration tests

Live provider calls, paid rendering, live TTS, model training, account integrations and publishing require explicit approval.

Use mocked providers for routine automated tests.

Do not claim live integration success based on a mocked response.

---

# PART 28 — IMPLEMENTATION PHASES

Implement in the following order.

Do not attempt a large destructive rewrite.

## Phase 0 — Repository and gap audit

- Inspect all repository modules.
- Map current functionality.
- Run baseline tests.
- Back up existing data.
- Identify regressions.
- Create audit report.
- Produce dependency map.

## Phase 1 — Architecture and core foundations

- Define module boundaries.
- Establish typed schemas.
- Establish API contracts.
- Add safe migrations.
- Add structured logging.
- Add task persistence.
- Implement shared error handling.

## Phase 2 — Full-stack interface

- Build responsive React frontend where compatible.
- Implement API integration.
- Implement navigation.
- Implement universal chat.
- Implement project workspace.
- Implement task monitor.
- Preserve existing desktop functionality during migration.

## Phase 3 — Orchestrator and agent system

- Implement request understanding.
- Implement planning.
- Implement agent registry.
- Implement specialist agents.
- Implement skill registry.
- Implement task delegation.
- Implement structured outputs.

## Phase 4 — Computer and CLI execution

- Implement Playwright.
- Implement browser sessions.
- Implement desktop automation.
- Implement PowerShell and CMD.
- Implement tool registry.
- Implement observe–act–verify.
- Implement authentication handoff.
- Implement approvals.
- Implement controlled tests.

## Phase 5 — Memory, knowledge, skills and training

- Implement project memory.
- Implement knowledge collections.
- Implement skill versioning.
- Implement workflow learning.
- Implement evaluation.
- Add optional actual model-training integrations.

## Phase 6 — Connections, plugins and MCP

- Implement provider manager.
- Implement secure credential handling.
- Implement connection tests.
- Implement model selection.
- Implement plugins.
- Implement MCP lifecycle.
- Implement permission scopes.
- Implement usage and costs.

## Phase 7 — Video and creative studio

- Enhance timeline.
- Implement editing intelligence.
- Add image and audio workflows.
- Enhance rendering.
- Implement profiles.
- Implement previews.
- Implement render queue.
- Implement QC.
- Preserve documentary pipeline.

## Phase 8 — Universal multi-purpose production

- Documents.
- Spreadsheets.
- Presentations.
- Coding.
- Research.
- Business operations.
- Universal workflows.
- Cross-agent task execution.

## Phase 9 — Security, reliability and observability

- Permission audit.
- Secret redaction.
- Recovery.
- Retry and idempotency.
- Performance.
- Storage management.
- Diagnostics.
- Logs.
- Backups.

## Phase 10 — Packaging and release

- Windows installer.
- Upgrade tests.
- Clean install tests.
- Existing-data migration tests.
- End-to-end tests.
- Release documentation.
- Known limitations.
- Production readiness report.

Each phase must result in working, tested functionality before being considered complete.

---

# PART 29 — NON-NEGOTIABLE ENGINEERING RULES

1. Do not only create a UI.
2. Do not return mock implementations for core features.
3. Do not hardcode agent responses.
4. Do not simulate browser operations.
5. Do not pretend terminal commands ran.
6. Do not fake rendering progress.
7. Do not claim generated files exist unless they exist.
8. Do not skip required validations.
9. Do not bypass approval gates.
10. Do not expose secrets.
11. Do not overwrite original media.
12. Do not fabricate research sources or evidence.
13. Do not invent unsupported provider capabilities.
14. Do not use unbounded autonomous loops.
15. Do not add unnecessary duplicate architectures.
16. Do not remove existing working functionality.
17. Do not break local project persistence.
18. Do not treat successful API submission as proof of external completion.
19. Do not claim production readiness with only mock tests.
20. Do not leave inert controls disguised as completed features.

For every feature, implement:

`FRONTEND → API → BACKEND SERVICE → PERMISSIONS → PERSISTENCE → EXECUTION → VALIDATION → TESTS`

If any part is absent, mark the feature incomplete.

---

# PART 30 — DEFINITION OF DONE

TMI Studio is ready for a production-readiness review only when the following are demonstrated.

## Universal AI

- Understands natural-language instructions.
- Uses the correct project context.
- Creates structured plans.
- Selects agents and skills.
- Executes real tasks.
- Produces actual outputs.
- Verifies results.

## Computer use

- Opens real browsers.
- Operates authorized browser sessions.
- Handles authentication handoffs.
- Operates controlled Windows applications.
- Executes CLI commands.
- Observes and verifies actions.
- Recovers from interrupted execution.

## Video production

- Imports media.
- Creates editable timelines.
- Performs real editing.
- Generates audio and subtitles where configured.
- Renders professional outputs.
- Runs full media validation.
- Produces QC reports.

## Multi-purpose capabilities

- Research.
- Documents.
- Presentations.
- Spreadsheets.
- Coding.
- Data analysis.
- Image and audio work.
- Business workflows.

## Platform foundations

- Agents.
- Skills.
- Knowledge.
- Memory.
- Connections.
- Plugins.
- MCP.
- Approvals.
- Persistent jobs.
- Validation.
- Output management.
- Security.
- Logs.
- Windows packaging.

## Actual operational evidence

For each completed capability, supply:

- Feature description.
- Implemented frontend.
- Backend implementation.
- API endpoints.
- Database changes.
- Tests executed.
- Test results.
- Screenshots or output artifacts where applicable.
- Known limitations.
- Remaining blockers.

Create:

`reference/TREND_MINTT_MASTER_IMPLEMENTATION_REPORT.md`

Also create:

- `reference/TREND_MINTT_CURRENT_STATE_AUDIT.md`
- `reference/TREND_MINTT_ARCHITECTURE.md`
- `reference/TREND_MINTT_API_REFERENCE.md`
- `reference/TREND_MINTT_SECURITY_AND_APPROVALS.md`
- `reference/TREND_MINTT_AGENT_AND_SKILL_CATALOG.md`
- `reference/TREND_MINTT_TEST_AND_QC_REPORT.md`
- `reference/TREND_MINTT_PRODUCTION_READINESS.md`

The final implementation report must contain an honest feature-by-feature status:

| Capability | Frontend | Backend | Persistence | Validation | Tests | Status |
| ---------- | -------- | ------- | ----------- | ---------- | ----- | ------ |

Use:

- COMPLETE_AND_TESTED
- PARTIAL
- BLOCKED
- MOCKED
- NOT_IMPLEMENTED

Never mark MOCKED or NOT_IMPLEMENTED as COMPLETE.

---

# PART 31 — FINAL CODEX EXECUTION INSTRUCTIONS

Start working in the existing repository immediately.

Do not stop after generating another architecture document or a list of recommendations.

Perform the following sequence:

1. Inspect the actual repository.
2. Read existing specifications and reconciliation reports.
3. Run existing tests and diagnostics.
4. Identify working functionality and blockers.
5. Write the current-state audit.
6. Establish the target architecture based on actual repository constraints.
7. Implement the foundations.
8. Implement the frontend and backend integrations.
9. Implement the task and agent execution framework.
10. Implement real computer and CLI control.
11. Implement skill, memory, training and integration systems.
12. Implement and strengthen media production.
13. Implement validation and delivery.
14. Execute automated tests.
15. Run controlled end-to-end tests.
16. Fix failures.
17. Verify that existing functionality remains intact.
18. Package and test the Windows application.
19. Produce all required evidence and reconciliation reports.

Work incrementally and commit coherent changes where appropriate.

Do not ask the owner to make routine architectural decisions that can be responsibly resolved from the repository.

Do not request paid API actions or external account actions without approval.

When credentials or external services are unavailable, implement the real adapter, its configuration, its error handling and mocked tests, then clearly identify the live integration as awaiting configuration or approval.

If a full subsystem cannot be completed in one implementation pass, deliver a working vertical slice and document the remaining implementation instead of generating nonfunctional placeholders.

**FINAL OBJECTIVE:**

Build Trend Mintt TMI Studio into a real multi-purpose AI operating system that can understand, plan, operate, create, edit, render, automate, validate, recover and deliver work using authorized computers, browsers, CLI tools, APIs, agents, skills and connected services.

The user should be able to give an ordinary instruction and receive an actual, verified result—not merely a suggestion about how to achieve it.

## **Recommended execution order**

Do not let Codex attempt to implement every subsystem simultaneously. The practical priority is:

| Priority | Subsystem                        | Main outcome                        |
| -------- | -------------------------------- | ----------------------------------- |
| 1        | Core architecture and audit      | Preserve existing TMI Studio        |
| 2        | Universal AI and orchestrator    | Understand and execute instructions |
| 3        | Browser, desktop and CLI         | Actually operate the computer       |
| 4        | Task engine and approvals        | Reliable autonomous execution       |
| 5        | Agents, skills and memory        | Multi-purpose intelligence          |
| 6        | Connections, plugins and MCP     | Extendable capabilities             |
| 7        | Video editor and rendering       | Professional production             |
| 8        | Inputs, outputs and validation   | Verified delivery                   |
| 9        | Other productivity capabilities  | Documents, data, coding, research   |
| 10       | Packaging and production testing | Reliable Windows application        |

**My strongest recommendation:** Start with the universal orchestration, computer-use and verification foundation. Once those work properly, every other capability—video production, research, coding, marketing and business automation—can use the same execution system.