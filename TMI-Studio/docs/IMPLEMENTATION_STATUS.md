# TMI Studio reconciliation status — 2026-11-22

## v0.5.0 web app pass — 2026-11-22

- Implemented: FastAPI web server (127.0.0.1) with static UI; pywebview desktop
  exe (`TMI Studio.spec`); Auto chat agent with streaming, cancel and approval
  resolve; image/video/research tools; code workspace with edit review, undo and
  approval-gated terminal; Playwright browser control and agent with user
  hand-off for secrets and CAPTCHAs; MCP connectors; Ollama fallback; jobs,
  approvals, settings and media endpoints.
- Tested with mocks/fakes only. Not verified: real paid provider calls, Kling
  auth, real MCP servers (need Node/Docker), Instagram automation (ToS risk).
## v0.4.12 implementation pass — 2026-11-22

- The existing Tkinter app now defaults to a dark Trend Mintt theme, with a
  saved light option, live dashboard, top project selector, Ctrl+K command
  palette, collapsible sidebar, and conversation search/rename/delete.
- The connections page shows a real provider catalog and persisted read-only
  health for OpenAI, Gemini and ElevenLabs. A changed key invalidates the old
  success; a disabled provider cannot be used by production. Unsupported
  adapters are marked unavailable, not presented as working connections.
- Chat can advance one safe documentary checkpoint at a time. It requests
  specific approvals, reports review/configuration blockers, and queues a
  reviewed local render only after approved inputs. It does not grant its own
  approvals or make a paid call as part of this planning step.
- Planned projects now enforce their own 0–12 Short count, including three;
  legacy plans retain the old five-or-six expectation. Rendered packages are
  staged and fully decoded before promotion, preserving the previous package
  on failure. Fact-check flags duplicate source publishers/URLs and missing
  passages but cannot establish historical truth by itself.
- Projects can be duplicated into review-required drafts, archived/restored
  without moving media, and exported as credential-filtered ZIPs with checksums.
  Chat attachment audio is validated with local FFprobe; the editor can also
  create a versioned 90-degree rotation.
- The detailed requirements and remaining acceptance work are recorded in
  `V1_RECONCILIATION.md`. This is still a test build, not an accepted autonomous
  production system. No paid owner-account generation or external upload was
  performed in this pass.

## Chat-first milestone — 2026-11-21

- A bounded OpenAI/Gemini function-calling runtime connects the live chat to
  validated local application tools. Tool arguments and agent permissions
  are checked before execution; each call is logged by conversation. The owner
  sees a capped cost confirmation before a live request. This has fake-provider
  test coverage but no paid-account acceptance run.
- Conversations now have separate histories and local attachment summaries.
  Existing agent messages migrate into a Previous chat. Image and text
  attachments have basic local inspection; PDFs and audio remain metadata-only.
- Chat editing can combine trimming, vertical crop, logo overlay, and a
  supplied SRT burn into one versioned render. It can also keep a selected
  range, split at an explicit time, and merge an attached second clip. Real
  FFmpeg tests passed.
- Chat can save and inspect an episode production plan with verified local
  checkpoints. Project context is bound to its conversation. The plan reports
  true blockers, including the current renderer's five-or-six-Short constraint.
- Chat can request cost approvals for live source search, a reviewed-source
  Telugu script draft, and a Bharadwaj narration draft. Approval buttons in
  the conversation queue only the matching paid job and return a review status
  to that conversation. Fake-provider tests confirm no paid request occurs
  before the user approves. Editorial source and script review remain required.
- Background jobs now persist progress, support cooperative cancellation,
  manual safe retries, and interruption marking on restart. An active provider
  or FFmpeg process is not forcibly stopped mid-call.
- The existing Desktop executable was rebuilt and smoke-tested with an
  isolated profile. Its saved API-key profile was left untouched.

This milestone does not meet the owner's complete autonomous documentary
acceptance criteria. The detailed remaining scope is in
`MASTER_PROMPT_GAP_AUDIT.md`.

## Addressed from the original six gaps

1. The owner spec, protocol, master system, Episode 001 outputs, scene data, QC report, and reference scripts are now stored under `reference/` for traceability.
2. The proven Episode 001 render sources are preserved under `reference/episode_001_pipeline/`; production defaults ported into the active code include H.264 High/CRF 18, vertical safe zones, exact short logo position, Noto Sans Telugu assets, and variable 51–59 second short plans.
3. Both supplied logos are installed in `brand/`; active renders use the supplied PNG when present.
4. ElevenLabs now defaults to Bharadwaj (`RoLT1qx7XJRXxWSIG5hS`) and `eleven_v4`. Paid voice calls remain gated.
5. Shorts no longer use one fixed 36-second duration. Each has a stored hook/context/evidence/payoff/CTA plan and matching cover.
6. Windows setup and tests were exercised on Windows 11 with Python 3.11.16 and FFmpeg 9.1. The merged v0.3 suite passes 40/40, including the full mock E2E and its 20 package checks. All nine GUI pages opened in a smoke test.

## Working now

- Local Tk desktop UI, persistent SQLite agents/chat, separate chat and production job lanes.
- Mock/offline episode package with real FFmpeg output, thumbnails, covers, metadata, approvals, budget ledger, QC, and private-only YouTube guard.
- OpenAI, Gemini, ElevenLabs, Tavily, Serper, Wikimedia, Kling, and Runway adapter shapes with mocked transport tests.
- Secrets in ignored `.env`, masked UI/log output, ₹5,000 default episode ceiling.
- Spec-shaped YAML configuration and prompt files, plus CLI planning/inspection/approval commands. Partial execution flags fail closed when not yet wired.
- Offline builders now produce validated research/source/evidence/timeline files, structured Telugu script timing, independent fact-check blocking, and an 18-field 120–150-shot plan without fabricating evidence.
- Media utilities implement 1.05× pitch-preserving narration, measured -14 LUFS/-1.5 dBTP validation, SRT/ASS generation, exact Shorts margins, and atomic temp/probe/promote rendering.
- Owner-supplied evidence and approved media can advance through a reviewed workflow. The renderer requires separate licensed shots, narration, and subtitles for each Short, and burns subtitles into long and Short videos.
- Agents have persistent memory, editable prompts/models/tool permissions, history-aware live chat, and commands for status, jobs, estimates, production, and gated approvals. The GUI shows a paid-chat estimate and approval request.
- Manage connections saves keys before a read-only OpenAI, Gemini, or ElevenLabs check, preserves check results while the window is open, and lets the user choose a returned model after a successful check. The chosen chat model is also applied to the matching active agent.
- Episode board and CLI can request approval for one Tavily or Serper search, run it in the production queue, and store URL-bearing results as unverified source candidates. Script and media generation stop pending source review.
- Source review can import those leads or start manually, edit source passages and evidence-labeled claims in the GUI, and bind an approval to the exact reviewed bundle. A capped OpenAI or Gemini call can draft a structured Telugu script from that bundle. It stays under `drafts/script/` pending editorial review; it never becomes the approved script automatically.
- A reviewed script draft can be explicitly promoted and approved for voice. One gated ElevenLabs Bharadwaj `eleven_v4` call can then make a narration draft. The audio is mastered at 1.05× to -14 LUFS/-1.5 dBTP, and subtitle cues come only from provider character alignment. Narration stays under `drafts/voice/` pending review; standalone Short narrations are still manual imports.
- Asset review now imports scene stills, narration, aligned subtitle cues, and standalone Short parts into a validated production manifest through the GUI. The source and licence decisions are recorded for each imported asset.
- Asset review can discover Wikimedia Commons still candidates, show file-page and machine-readable licence/artist metadata, and explicitly import a reviewed image with a source-list credit. The operator must confirm the file page and watermark review; the app does not independently certify rights or visual accuracy.
- The Scene editor has an explicit Apply action that validates a saved timeline, updates the reviewed render inputs, and invalidates approvals affected by the edit.
- The Windows package bundles FriBiDi with its licence so Pillow RAQM/HarfBuzz shaping is available for Telugu covers and production media. Local render readiness is visible in Manage connections and `doctor`.
- Packaged Windows builds from 0.4.7 keep projects and the local `.env` under `%LOCALAPPDATA%\TrendMinttStudio`, independent of the executable folder.
- Agent chat now imports a user-authorized video into a versioned local project and executes six families of plain-language FFmpeg edits in a production job. Edited exports are checked by FFprobe and full decode before a completion message with a clickable output path appears in chat. A supplied 1080p reference was shortened to five seconds and then trimmed again to four seconds in the same project; both outputs passed QC and the original was preserved.

## Still incomplete or untested

- This is not yet a complete autonomous live topic-to-publish-quality pipeline. Live search, source-bound script drafting, and one approved long narration are wired. Source verification, automated visual selection, independent licensing/watermark checks, standalone Short narration, and live metadata are not end-to-end automated. The reviewed path still requires owner-supplied evidence and media decisions.
- The Episode 001 scripts are preserved and selected settings are ported, but the active pipeline is not a full generalized rewrite of every reference script.
- Tkinter is functional, but it is not the React/FastAPI/pywebview polish proposed by the spec. The canvas supports scene order and duration edits; advanced overlays, crop, motion, and direct frame editing are not wired into final rendering.
- The newer universal chat-first master prompt is broader than the implemented app. Chat editing currently handles time cuts, target length, resize, speed, and audio extraction. Scene replacement, effects, music, subtitles, voice input, gaming highlights, and end-to-end multi-category generation remain unimplemented. See `MASTER_PROMPT_GAP_AUDIT.md`.
- No live provider request, paid voice preview, paid image/video generation, OAuth exchange, or YouTube upload was run. Model identifiers and pricing must be checked against vendor documentation immediately before a paid call.
- The new bundled FriBiDi dependency enables RAQM in the tested Windows environment. The full published-media workflow still requires owner QC on representative Telugu frames and audio.
- The approved-media renderer has passed focused validation, but a full 10–12 minute imported-media run has not been performed. Its output remains pending owner QC.
- The mock fixture is deliberately unverified and cannot be published. It uses tones and drawn cards, not real narration or licensed media.

## Cost boundary

The completed validation cost ₹0 in API credits. Live LLM/search/TTS/image/video/music/SFX operations may cost money and require an explicit stored approval plus budget room. YouTube upload remains a separate private-only command.
