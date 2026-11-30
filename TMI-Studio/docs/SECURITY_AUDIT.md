# TMI Studio — Security Audit (Phase 0)

Date: 2026-11-29; remediation status updated 2026-11-30 (see §4). Static code review (read-only) plus existing reports
(`reference/TMI_SECURITY_AND_APPROVAL_REPORT.md`, `TREND_MINTT_SECURITY_AND_APPROVALS.md`,
`TMI_REAL_COMPUTER_VERIFICATION_2026-11-24.md`). No penetration testing was performed.

## 1. Controls in place

### Secrets
- `tmi/config.py` reads `KEY_NAMES` from the vault, then `.env`, then process env (`TMI_*`, `MCP_*`, key names).
- `tmi/vault/`: Windows Credential Manager (ctypes `CredWriteW/CredReadW`, service `TrendMinttStudio`), keyring elsewhere, `.env` fallback with a warning, in-memory under pytest.
- `.env` → vault auto-migration and stripping happen only when frozen or `TMI_DESKTOP=1` (`_auto_import_enabled`).
- Redaction: `tmi/redact.py`, `streaming.StreamRedactor` (token stream), `AgentRuntime.clean` (full replacement), terminal `_KEYLIKE`, memory stores refuse secret-shaped text.
- In-chat key entry (`request_api_key` → `secret` pause card) — value goes to `save_secret`, never onto the run, model, logs.
- `.env`, `data/`, `*.db`, logs gitignored; `assemble_windows_release.py` rejects secrets/DBs in the package; `.gitleaks.toml` exists at the parent level.

### Local API authentication (`tmi/web/server.py` `local_session_guard`)
- Binds `127.0.0.1` on a random free port (`webapp.free_port`).
- Host header must be `127.0.0.1|localhost|[::1]` **and** the exact launch port (DNS-rebinding guard).
- `Sec-Fetch-Site: cross-site` rejected; any `Origin` must equal `http://<host>`.
- Per-launch 32-byte token; delivered once via `?tmi_bootstrap=` → HttpOnly, SameSite=Strict cookie (`tmi_local_session`), `Cache-Control: no-store`, `Referrer-Policy: no-referrer`; bootstrap is single-use (lock + flag). `Authorization: Bearer` accepted for tools/tests. Constant-time compares.
- Public: `/`, `/app/*`, `/static/*`, `/api/health`, `/favicon.ico`, `/api/v1/hooks/{id}/{secret}` (path secret + optional HMAC, 64 KB cap, 30/min rate limit). `/ws` re-checks host/origin/token.
- `/media/*` only serves known media extensions under known roots (`_allowed_media`).
- OpenAPI docs disabled.

### Approvals, budgets, policy
- `Gate.run_free/run_metered/run_paid`: provider mode `live` + key + granted approval bound to provider/operation(/episode) + budget room, before any socket. Chat approvals are bound to an input hash tag.
- `budgets.py`: app/project/episode (₹5,000)/task/provider limits, anti-splitting.
- `tmi/safety/policy.py` (v2 engine only): hard rules (non-configurable; e.g. no typing into secret fields, no writes to `tmi/safety|vault|auth`) → allow rules → deterministic autoreview (blocked command patterns, spend > $1) → budget. `deny` is enforced even for self-gated tools.
- Per-tool pauses: terminal propose/approve/run (blocked list never runs; pre-restart approvals invalidated), code patch confirm of the exact diff, desktop confirm per action, MCP per-tool `ask|auto|off` (default ask), browser password/OTP/CAPTCHA handoff, voice approvals require the spoken amount and never accept secrets.
- `owner_gate.ApprovalQueue` for v1 packages (send/purchase/remote control/login are always cards; ownership from session, never headers).

### Prompt-injection handling
- v2: every tool result fenced in `<untrusted_tool_output>` with a system rule that fenced content never authorises actions; results clipped; secrets scrubbed.
- Browser agent prompt: page content is untrusted. `agent_runtime` prompt: attachments are untrusted.
- Structural defence: the model cannot approve anything; paid/irreversible actions pause for the owner regardless of model output.

### Path / command restrictions
- Code workspace: paths confined via `relative_to(root)` incl. symlink resolution; `.env*`/`.git` reads/writes refused; `.ssh/.aws/.gnupg/.azure` skipped.
- Terminal: regex classes blocked/high/medium/low; auto-run only for an exact allowlist and only with `TMI_TERMINAL_AUTO_LOW=1`; chaining characters disqualify "low".
- Browser: `check_url` blocks non-global IPs (private/loopback) incl. per-request routing; loopback only with `TMI_BROWSER_ALLOW_LOOPBACK=1`.
- Desktop: blocked window titles/processes (security windows), no elevation (`CreateProcess`, never `runas`), no typing into password controls.
- Web research fetch is SSRF-guarded.

## 2. Findings

| # | Severity | Finding | Evidence | Recommendation |
|---|---|---|---|---|
| S1 | **High** | **v1 agent engine bypasses the safety policy and untrusted-output fencing.** If the engine is set to `v1` (`TMI_AGENT_RUNTIME=v1` or `agent_runtime.json`), tool results enter the transcript unfenced (`auto_agent._feed`) and `PolicyEngine` is never consulted. Per-tool pauses still apply. | `tmi/auto_agent.py` `_feed`, `_run_call`; `tmi/agent/studio.py` `engine()` | Remove the v1 path (or force v2) once parity tests pass; until then refuse `v1` outside tests. |
| S2 | **Medium** | **MCP connector secrets stay in plaintext `.env`.** `MCP_*` values are loaded into `connector_secrets` but never migrated to the vault; `KEY_NAMES` excludes them. | `tmi/config.py` lines ~139, 207, 268; `import_env_to_vault` iterates `KEY_NAMES` only | Store connector secrets in the vault by name; migrate existing `MCP_*`. |
| S3 | **Medium** | **Source (non-frozen) runs keep provider keys in plaintext `.env`.** Auto-import only for frozen/`TMI_DESKTOP=1`. `os.chmod(0o600)` is a no-op for ACLs on Windows; the repo lives under OneDrive (synced folder). | `config._auto_import_enabled`, `write_env_file` | Enable vault import for `run_tmi.bat web` too; warn when `.env` is in a cloud-synced folder; set a Windows ACL or rely on the vault only. |
| S4 | **Medium** | **MCP stdio connectors spawn arbitrary local commands**, and per-tool policy `auto` lets the model call that tool with no confirmation. Adding a connector is owner-only (session), but a prompt-injected page can still drive an `auto` tool. | `mcp_client.py` `Popen([exe,*args])`; `auto_agent._mcp_handler` | Treat `auto` as allow-rule subject to hard rules + autoreview (route MCP calls through `PolicyEngine` with risk classes); show the command line on connector creation; never allow `auto` for write-capable tools by default. |
| S5 | **Medium** | **Desktop tools are offered to every agent** whenever pywinauto is available, regardless of the agent's `enabled_tools` grants (unlike `terminal`, `browser`, `mcp`). Each action still needs confirm, unless "allow session" is on. | `auto_agent.tools_for`: `extra = EXTRA_TOOLS + (DESKTOP_TOOLS if desktop_available() else [])` | Gate DESKTOP_TOOLS behind a `desktop` grant; time-limit "allow session". |
| S6 | **Medium** | **`TMI_WEB_TOKEN` env var fixes the session token** (`app.state.local_session = os.environ.get("TMI_WEB_TOKEN") or …`). Any process that can read the environment, or a reused token across launches, can drive the API. | `server.create_app` | Accept it only with `--headless`, log a warning, and never in the packaged window launch. |
| S7 | **Medium** | **Three approval stores with different semantics** (`studio.db` spend approvals, `tmi.db` owner_gate cards, `routines/approvals.json`). Hard to audit "what did the owner approve" in one place; voice approvals (`static/voice_mode.js`) call `/api/approvals/*` and auto-run cards, never `/api/v1/approvals`. | `gate.py`, `owner_gate.py`, `routines/engine.py` | Single approval inbox (roadmap item). |
| S8 | Low | **Routine webhook secret in URL path.** Mitigated: loopback-only Host check, access log off, optional HMAC, rate limit. Exposure only if a reverse proxy/tunnel is added. | `routines/api.py`, `server` middleware public list | Require HMAC header when webhooks are enabled; document never to tunnel the port. |
| S9 | Low | **Policy hard rules are keyword heuristics** (tool name contains "type/fill/form…", field label regex). Novel tool names (MCP) can evade `_enters_secret`. | `safety/hard_rules.py` | Classify MCP tools by declared schema/annotations; default MCP write tools to `ask`. |
| S10 | Low | **Terminal classifier is regex-based**; "medium" covers anything not matched (e.g. PowerShell aliases, `Start-Process`, script files). Mitigated: every non-allowlisted command needs owner approval. | `tools/terminal.py` | Keep approval mandatory; add `start-process`, `invoke-command`, `new-service`, `schtasks` to `_HIGH`. |
| S11 | Low | **Duplicate `vault` field** in `Settings` dataclass (line 140–141). Harmless today; a sign of merge drift in a security-relevant class. | `tmi/config.py` | Remove the duplicate line. |
| S12 | Info | **Mock services under `/api/v1/*` look real in the UI** (comms send, commerce checkout, billing). They cannot cause external effects, but an owner may believe a message was sent. | package docstrings | Label mock backends clearly in API responses and UI. |
| S13 | Info | **No CSP header** on `/` and `/app/`. Low risk (no third-party origins, same-origin API) but react-markdown renders model output. | `server.py` | Add `Content-Security-Policy: default-src 'self'` (allow `blob:`/`data:` for media). |
| S14 | Info | **Updater executes a local `TMI-Studio-Setup-*.exe` from `TMI_UPDATE_DIR`** after user confirm; installer is unsigned, no hash check against a manifest. | `tmi/updater.py` | Verify a SHA-256 manifest and Authenticode signature once signing exists. |

No Critical findings. The local API guard, spend gate and per-action confirmations are solid for a single-user desktop app.

## 3. Rules for concurrent work (orchestrator, documents, routines, skills)
- Build agents on `tmi.agent.runtime.AgentRuntime` (policy + fencing), never on `auto_agent._advance_v1`.
- Sub-agents never get approval power; approvals stay owner-only (as `tmi/orchestrator/agents.py` docstring states).
- New file writers (documents) must confine output to the data dir and never overwrite inputs.
- Routine runners must pass routine budget into `Gate` and queue any `ask` decision as an owner card.

## 4. Remediation status (2026-11-30, uncommitted on top of `42dee7a`)

Tests: `tests/test_consolidation.py` (new), plus adapted `test_agent_parity.py`, `test_mcp.py`,
`test_updater.py`, `test_integration_v06.py`, `test_agent_runtime.py`. Fake transports only; nothing paid.

| # | Status | What changed |
|---|---|---|
| S1 | **Fixed** | The v1 loop is deleted; every Auto run goes through `AgentRuntime` (PolicyEngine + `<untrusted_tool_output>` fencing). `set_engine("v1")` raises; a stale `TMI_AGENT_RUNTIME=v1` / `agent_runtime.json` is ignored with a warning. Classic chat tool calls now pass `PolicyEngine` (`agent_runtime.guarded_dispatch`; ask/deny are refused there) and results are fenced (`fenced_result`). |
| S2 | **Fixed** | `MCP_*` connector secrets are vault-only (`config.is_secret_name`): saved by `/api/connectors` via `save_settings_values` → Windows Credential Manager, read back via `vault.list_names()`, migrated out of `.env` by `import_env_to_vault`, shown only as set/missing. |
| S3 | **Fixed (vault import)** | `.env` → vault migration now runs on every non-test start (source runs too); opt-out `TMI_VAULT_IMPORT=0`. Not done: OneDrive-folder warning / Windows ACL on `.env` (after migration `.env` holds no secrets). |
| S4 | **Fixed** | A stdio connector never spawns until the owner approves its exact command line (`POST /api/connectors/{name}/approve-command` with the displayed `command_line`, or `approve_command` on add; fingerprint = SHA-256 of command+args, so any change needs re-approval). `auto` no longer bypasses the policy engine: the call is evaluated as `mcp.<connector>.<tool>`; deny → error, ask → confirm card; connector-default `auto` applies only to tools the server annotates `readOnlyHint` (per-tool explicit `auto` still requires policy "allow"). |
| S5 | **Fixed** | `DESKTOP_TOOLS` are offered only to agents with the `desktop` grant (new `TOOL_NAMES` entry). Orchestrator sub-agents already have explicit per-agent tool lists. Not done: time-limiting "allow session". |
| S6 | **Fixed** | `TMI_WEB_TOKEN` is honoured only with `TMI_DEV_PIN_TOKEN=1` in a non-frozen run and ≥32 chars; otherwise ignored with a warning. |
| S7 | **Fixed** | One approval inbox: `studio.db.approvals` (`/api/approvals`) is the source of truth; owner_gate, routines, desktop operator and Auto-run confirm/edit cards are mirrored with `source` and resolve through `tmi/approval_inbox.py`. Voice mode's `/api/approvals/{id}/approve` therefore covers all of them (paid cards still need the spoken amount). Mirrored rows can never be `kind=spend`. |
| S8 | Open (Low) | Webhook secret still in the URL path; mitigations unchanged. |
| S9 | **Partly fixed** | MCP tools record `readOnlyHint` annotations; default `auto` only for read-only tools; all MCP calls are policy-evaluated. Hard-rule keyword heuristics unchanged. |
| S10 | **Fixed** | `start-process`, `invoke-command`, `new-service`, `sc create/config/delete`, `schtasks`, `register-scheduledtask`, `new/enter-pssession` classify as high (approval still mandatory for anything not allowlisted). |
| S11 | **Fixed** | Duplicate `Settings.vault` field removed. |
| S12 | Open (Info) | Mock v1 services are not yet labelled in API/UI. |
| S13 | **Fixed** | `Content-Security-Policy` (`default-src 'self'`, `script-src 'self'`, `object-src 'none'`, `frame-ancestors 'none'`, `connect-src 'self' ws://<host>`, `blob:`/`data:` for media) and `X-Content-Type-Options: nosniff` on every response. Not verified visually in the packaged WebView2 window this round. |
| S14 | **Fixed (hash) / partial (signature)** | `updater.launch` refuses unless `<installer>.sha256` (written by `tools/build_installer.py`) matches; Authenticode status via `Get-AuthenticodeSignature`: any status other than Valid/NotSigned is refused; NotSigned is allowed unless `TMI_UPDATE_REQUIRE_SIGNATURE=1` (no signing certificate exists yet). |
