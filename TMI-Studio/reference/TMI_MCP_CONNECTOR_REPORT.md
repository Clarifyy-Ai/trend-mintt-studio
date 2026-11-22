# TMI Studio v0.6.0 — MCP connector verification

Date: 2026-11-22. This is a local inspection; no owner connector was started or authenticated.

## Current implementation

`tmi/mcp_client.py` stores connector metadata in `connectors.json`, keeps secrets in `MCP_*` configuration, supports stdio and Streamable HTTP JSON-RPC sessions, initializes and lists tools, and applies per-tool `ask` / `auto` / `off` policy. Stdio children receive a small runtime environment plus only explicitly mapped connector variables; unrelated provider keys are not inherited. Connector output is untrusted data, not an instruction or approval.

Runtime command detection on this PC found **Node.js and npm available; Docker unavailable**. This detects executables only. It does not prove any configured MCP server, OAuth account, or permission works. The suggested Gmail/Drive/community server names in code are suggestions and were not installed or verified.

## Acceptance still needed

For each owner-selected connector: inspect the server package and requested permissions, configure its command or HTTPS URL and secret mapping, start it, discover its actual tools, run a read-only test, verify denial and timeout behavior, then separately approve any external write. Gmail and Drive OAuth login, refresh and revocation are not established by the local client code. Docker-backed connector examples are currently blocked by the missing Docker runtime.

Current status: connector client **IMPLEMENTED_UNVERIFIED**; real third-party connections **BLOCKED_BY_CONNECTION** until configured and tested.
