# TMI Studio production readiness

Date: 2026-11-23, matrix updated 2026-11-30 (Phase-1 consolidation, uncommitted on top of `42dee7a`). Replaces `TREND_MINTT_PRODUCTION_READINESS.md` (0.4.14 candidate, 2026-11-22), which is out of date.

**Decision: not production ready.** The local app builds, starts and passes its tests, but almost no paid provider or real account has been used (one tiny OpenAI call ever), Anthropic/xAI/OpenRouter were never called live, and the installer is unsigned.

## Feature matrix

| Feature | Frontend | Backend | Real integration | Validation | Tests | Status |
| --- | --- | --- | --- | --- | --- | --- |
| Chat (Auto, OpenAI/Gemini/Ollama) | Yes | Yes — single engine `AgentRuntime` (policy + fencing) since 2026-11-30 | One tiny OpenAI call ever; Ollama local | Preflight + task records + PolicyEngine | Yes (fakes; v1-golden parity) | BLOCKED_BY_CONNECTION |
| Chat (Anthropic / xAI / OpenRouter) | Settings keys only (agent provider set via API/Tk) | Yes — `tmi/llm/gateway.py` behind `Gate.run_metered` | **Never called live** | Same gate/approval/budget as OpenAI | Yes (fake transport) | IMPLEMENTED_UNVERIFIED |
| Classic chat (slash commands, mock, Tk) | Yes | Yes — tools pass PolicyEngine, results fenced | As above | Same | Yes | IMPLEMENTED_UNVERIFIED |
| Streaming | Yes | Yes | No real provider call made | Task records | Yes (fakes) | BLOCKED_BY_CONNECTION |
| Image | Yes | Yes | No real provider call made | File evidence checks | Yes (fakes) | BLOCKED_BY_CONNECTION |
| Video | Yes | Yes (Runway, Kling JWT) | No real provider call made | File evidence checks | Yes (fakes) | BLOCKED_BY_CONNECTION |
| Research | Yes | Yes (Tavily, Serper) | No real provider call made | Result checks | Yes (fakes) | BLOCKED_BY_CONNECTION |
| Browser | Yes | Yes | Verified earlier on real pages (see TMI_BROWSER_AND_COMPUTER_VERIFICATION.md); not re-run this round | Task records | Yes | IMPLEMENTED_UNVERIFIED |
| Desktop (tools + operator) | Yes | Yes — now needs a per-agent `desktop` grant; operator cards in the one inbox | Not re-verified this round | Approval gate | Yes | IMPLEMENTED_UNVERIFIED |
| Terminal | Yes | Yes | Local only | Result checks; S10 patterns added | Yes | IMPLEMENTED_UNVERIFIED |
| Voice | Yes | Yes + privacy controls | Local STT verified 2026-11-29 without a live speaker; no paid STT/TTS call | Consent + retention; voice approvals use the one inbox | Yes | IMPLEMENTED_UNVERIFIED |
| Memory | Yes | Yes — one store (`memory_v2.db`), one-time `memory.db` migration, secrets refused | Local | API tests | Yes | IMPLEMENTED_UNVERIFIED |
| Approvals | Yes (React bar, vanilla, voice) | Yes — one inbox in `studio.db` (spend, owner_gate, routines, operator, Auto-run cards) | Local | Gate + policy | Yes | IMPLEMENTED_UNVERIFIED |
| Schedules / routines | Yes | Yes (two engines still: `scheduler.py` + routines) | Local | Task records | Yes | IMPLEMENTED_UNVERIFIED |
| Jobs | Yes | `JobRunner` only (idle `tmi.queue` worker no longer started) | Local | Health probe | Yes | IMPLEMENTED_UNVERIFIED |
| MCP | Yes (vanilla UI approves the exact command line; React lists only) | Yes — stdio needs command approval; `auto` passes PolicyEngine; secrets in vault | No real connector account tested | Diagnostics status | Yes | BLOCKED_BY_CONNECTION |
| Secrets | Masked in UI | Provider keys + `MCP_*` in Windows Credential Manager; `.env` auto-migrated on start | Windows vault used in packaged runs; source-run migration not exercised on this PC this round | Redaction everywhere | Yes (memory vault) | IMPLEMENTED_UNVERIFIED |
| Local API hardening | n/a | Session token per launch (pin only with dev flag), CSP + nosniff | Local | — | Yes | IMPLEMENTED_UNVERIFIED (CSP not visually checked in WebView2) |
| Documentary | Yes | Yes | Depends on paid providers | QC + budgets | Yes (fakes) | BLOCKED_BY_CONNECTION |
| Installer | n/a | Inno Setup script + `.sha256` sidecar | Installer built and installed earlier (TMI_INSTALLER_VERIFICATION_2026-11-24.md); unsigned | None | Packaging tests | PARTIAL |
| Updater | Yes | Local-folder updater; verifies SHA-256 sidecar + Authenticode status before launch | Not exercised with a real installer this round | Hash + signature status | Yes | PARTIAL |

Notes:
- "Yes (fakes)" means automated tests use fake transports; they prove the code path, not the provider.
- Voice is BLOCKED_BY_HARDWARE because the microphone path was never exercised; cloud STT/TTS is also unconnected.
- Packaged exe: HTTP checks only (health, diagnostics, settings, tasks, budgets, memory, static files all 200). Window not visually inspected.

## Safety controls in place
- Preflight blocks before any model call (zero tokens) on missing key, capability, budget, or mock use.
- Budgets at app, project, episode (Rs 5,000), task and provider level, with anti-splitting.
- Approvals bound strictly to their episode.
- Voice: delete-after-transcription default, consent for cloud STT, transcripts not stored in memory.

## To reach production
1. Run one small real call per provider through Diagnostics Test and a real task, and record the evidence.
2. Test the microphone in the app.
3. Install Inno Setup, build the installer, do a clean install and uninstall.
4. Pull an Ollama model and test local chat.
5. Visually check the packaged window.
6. Commit this round; delete old folders per CLEANUP_MANIFEST.md after review.
