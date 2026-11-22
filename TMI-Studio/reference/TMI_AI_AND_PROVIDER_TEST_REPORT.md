# TMI Studio v0.6.0 — AI and provider verification

Date: 2026-11-22. Scope: local code review and fake-transport tests. No paid call or owner-account request was made for this report.

## Implemented paths

- `tmi/provider_diagnostics.py` checks OpenAI and Gemini model lists and ElevenLabs models plus the selected voice using read-only GET requests. Missing keys and HTTP rejection produce public, redacted statuses. The ElevenLabs model parser now accepts both a top-level list and a wrapped list.
- `tmi/providers.py` has gated OpenAI/Gemini chat, streaming, an Ollama loopback fallback, and paid adapters for TTS, image, search, and video requests. `tmi/streaming.py` parses OpenAI/Gemini SSE and Ollama NDJSON; fallback is refused once cloud tokens have appeared.
- `tmi/tools/capabilities.py` checks keys, provider mode, browser dependencies, and selected connector availability before many routed tasks. This is a heuristic preflight, not a guarantee that the selected account or model supports an operation.
- Ollama availability is probed through `/api/tags`. The executable was detected on this PC. Its running server, installed models, and local resource headroom were not verified here.

## Verification performed

The combined focused image/video/voice/safety test selection passed **45 tests**, with 2 excluded (FFmpeg slideshow and YouTube). Provider diagnostics passed **2 tests**. These tests use fake transports or local fixtures. They verify request shapes, approval gating, error handling, and redaction; they do not prove an owner account can complete a live call.

## Remaining live acceptance

OpenAI, Gemini, ElevenLabs, Tavily, Serper, Runway and Kling need owner-account connection and smallest practical live-operation tests, each after a displayed cost and approval. Browser and MCP accounts also need separate controlled acceptance. Model IDs and account availability must be taken from current connection checks, not inferred from defaults. No real usage or invoice amount was recorded in this pass.

Ollama vision selection in `tmi/tools/vision.py` currently recognizes candidate model names from `/api/tags`. It does not yet inspect `/api/show` capability metadata, so a name match is not proof of vision support. Keep that path marked **IMPLEMENTED_UNVERIFIED** until capability inspection and a real local image test pass.
