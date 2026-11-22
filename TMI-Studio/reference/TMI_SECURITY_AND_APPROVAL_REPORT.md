# TMI Studio v0.6.0 — security and approval verification

Date: 2026-11-22. Scope: code review and local fake-transport tests; no external action was executed.

## Changes verified

- `Gate.run_paid` now requires a granted spend approval matching the exact provider, operation, and episode. A mismatched approval is refused before its call function runs. A new regression test covers operation and episode substitution.
- Existing gate logic checks live mode, estimate against approval cap, and total USD budget; it consumes approvals after a call, including uncertain provider failures. `run_metered` reserves ledger capacity before a multistep model call and binds the reservation to its run ID.
- Paid image/video reference inputs and speech transcription paths now reject unregistered local files before transport. This closes a path by which a model tool call could choose an unrelated local file for upload.
- The focused voice/safety test selection passed **20 tests**; the focused image/video/voice/safety selection passed **45 tests**. These are offline tests.

## Boundaries and remaining checks

- The loopback web API uses a local session cookie and Origin/Host checks; owner routes and browser handoff still need packaged end-to-end testing. Route-level approval fingerprints for voice, vision and generated media are part of the broader API regression, not proven by the gate unit test alone.
- The app must keep passwords, OTPs, card details, provider keys, and `.env` contents out of model context and logs. The browser handoff and MCP sandboxing require a real controlled session before being called verified.
- External messages, posts, uploads and payments must remain approval-gated. No publish operation was run here.
- This review does not establish clean-machine security, complete secret scanning, or live-account correctness.

Current status: approval core **COMPLETE_AND_TESTED** in focused offline tests; full application security **IMPLEMENTED_UNVERIFIED** pending end-to-end and release checks.
