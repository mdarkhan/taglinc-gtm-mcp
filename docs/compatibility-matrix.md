# Compatibility matrix

A status is changed only after a recorded test: client name and version, OS, transport,
protocol version, date, and the steps run. Results for TagLinc GA4 MCP don't count here; this
server is tested on its own.

| Status | Meaning |
|---|---|
| VERIFIED | Installed, connected, tools listed and called successfully; evidence recorded below |
| PARTIALLY VERIFIED | Connected, but some flow untested or failing; details in notes |
| NOT VERIFIED | Not tested yet |
| NOT SUPPORTED | The client can't run this server in this mode (e.g. no STDIO support) |

| Client | Transport | Status | Evidence |
|---|---|---|---|
| MCP Python SDK client (automated tests) | STDIO | Automated protocol tests pass (2026-07-28 and legacy handshake); not a user-facing client | `tests/protocol/` |
| MCP Inspector (CLI mode) | STDIO | VERIFIED (demo mode): all 39 tools listed with the strict schema check and no warnings; audit, write preview and error calls | [Test 1](#test-1--mcp-inspector-cli-2026-12-10) |
| Claude Desktop (Chat) | STDIO | VERIFIED (demo mode): audit, create with dialog Approve, create version with dialog Approve, publish declined with dialog Cancel. Real Google login not yet tried | [Test 2](#test-2--claude-desktop-chat-demo-mode-2026-12-10) |
| Claude Code | STDIO | NOT VERIFIED | — |
| OpenAI Codex CLI | STDIO | NOT VERIFIED | — |
| ChatGPT (developer mode) | Remote HTTPS (self-hosted) | NOT VERIFIED (HTTP + OAuth mode is implemented and tested automatically; needs the user's own IdP and HTTPS host) | — |
| Gemini CLI | STDIO | NOT VERIFIED | — |
| Antigravity (desktop app) | STDIO | NOT VERIFIED | — |
| Cursor | STDIO | NOT VERIFIED | — |
| VS Code | STDIO | NOT VERIFIED | — |
| Windsurf | STDIO | NOT VERIFIED | — |
| Cline | STDIO | NOT VERIFIED | — |
| Roo Code | STDIO | NOT VERIFIED | — |
| Continue | STDIO | NOT VERIFIED | — |
| Real Tag Manager API | — | PARTIALLY VERIFIED: OAuth login, read, all audits, version compare, and tag create/update/delete in a throwaway workspace. Version creation and publishing not run against the real API | [Test 3](#test-3--real-tag-manager-api-in-process-client-2026-12-10) |

## Test records

### Test 1 — MCP Inspector CLI, 2026-12-10

| Field | Value |
|---|---|
| Client | `@modelcontextprotocol/inspector` 2.18.0, `--cli` |
| OS | macOS (arm64), Python 3.12, `mcp` 2.3.0 |
| Server | local virtual environment, `TAGLINC_GTM_DEMO=1`, all six capability groups |
| Steps | `tools/list --strict`; `tools/call gtm_container_health`; `tools/call gtm_create_tag` (preview only); `tools/call gtm_get_tag item_id=999` |
| Result | 39 tools listed, no strict-schema warnings. Health check returned 2 errors, 10 warnings and 4 info findings on the demo container. The create call returned `status: preview` and changed nothing. The unknown tag returned `isError: true` |
| Not covered | Real Google login and the real Tag Manager API |

### Test 2 — Claude Desktop (Chat), demo mode, 2026-12-10

| Field | Value |
|---|---|
| Client | Claude Desktop (macOS), Chat |
| Server | local virtual environment via `claude_desktop_config.json`, `TAGLINC_GTM_DEMO=1`, all six capability groups |
| Audit | `gtm_container_health` on the live version: 2 errors and 10 warnings, matching the demo container's planted problems. Claude labelled the results as demo data and said they weren't verified in a browser |
| Create | `gtm_create_tag` (Conversion Linker): Claude showed the preview and stopped; after the user's "yes", TagLinc's native dialog appeared; Approve → tag 100 created in the workspace, nothing published |
| Create version | Claude showed the preview, pointed out that the workspace would be deleted and that an incomplete draft tag would be included, and asked the user to choose. After the user's choice and dialog Approve, version 13 was created and the workspace replaced |
| Publish | Preview showed version 13 replacing 12, the added tags, existing problems and the rollback version. The user asked to publish; in the dialog the user pressed Cancel → `declined`, nothing published. `gtm_get_live_version` confirmed version 12 is still live |
| Found | The live-version audit reported a trigger as unused although an unpublished workspace tag uses it (Claude noticed this itself). Audit outputs for published versions now say unpublished workspace changes aren't included |
| Not covered | Real Google login and the real Tag Manager API; MCP elicitation (Claude Desktop doesn't offer it) |

### Test 3 — Real Tag Manager API, in-process client, 2026-12-10

| Field | Value |
|---|---|
| Client | The SDK's in-process `Client`, driving the real (non-demo) server |
| Account | The maintainer's own Google account, OAuth client of type Desktop app, token in the macOS keyring. Scopes granted: `tagmanager.readonly` and `tagmanager.edit.containers` only, no publish scope |
| Container | A test web container in a separate test account (not a client site). IDs are not recorded here |
| Read | `gtm_list_accounts` (15), `gtm_list_containers` (34, web and server, across all accounts), container, workspaces, live version, versions, tags, triggers, variables, built-in variables, folders, templates, workspace status: all returned data. `gtm_get_tag` with an unknown ID → `not_found` (HTTP 404) |
| Audit | All six audits, `gtm_container_health`, `gtm_validate_container` (workspace) and `gtm_compare_versions` (version vs live, live vs workspace) ran. The live-version audit used a single API request |
| Write | In a new workspace created by `gtm_create_workspace`: created a paused Custom Image tag, renamed it, read it back, deleted it (`acknowledge_risk=true`), then `gtm_get_tag` → `not_found`. Every step was preview → token → apply, with `TAGLINC_GTM_WRITE_APPROVAL=agent` because the maintainer approved the test in chat |
| Safety | The default workspace's changes were unchanged afterwards, and the live version stayed the same. With no publish group enabled, `gtm_publish_version` is not registered ("Unknown tool") |
| Found | (1) Tags made from Community Template Gallery templates use the type `cvt_<galleryTemplateId>`, not `cvt_<containerId>_<templateId>`, so the Meta Pixel audit missed 8 Meta template tags. Fixed: templates are matched by both forms and by the gallery owner, and Constant variable pixel IDs are resolved. (2) Template and built-in variable lists returned the raw API shape, including about 100 KB of template code. They are now summarized |
| Not covered | `gtm_create_version` and `gtm_publish_version` against the real API; trigger and variable writes (same code path as tags); the native approval dialog with real data; quota (403) responses |
