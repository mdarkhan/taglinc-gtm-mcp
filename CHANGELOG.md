# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Documentation
- `AGENTS.md` with commands, layout, safety invariants and untrusted-content rules for AI
  coding agents, plus a `CLAUDE.md` that imports it.

### Added
- TagLinc icon in MCP `serverInfo.icons` (embedded data URI, no network request) and in the
  MCPB bundle; TagLinc logo in the README.
- First release candidate of TagLinc GTM MCP, an independent MCP server for Google Tag
  Manager (Tag Manager API v2 over REST, no Google client library).
- **Read tools:** accounts, containers (by path or `GTM-XXXXXX` public ID), workspaces,
  workspace changes and conflicts, tags, triggers, variables, built-in variables, folders,
  custom templates, versions and the live version. Lists can read the draft workspace or the
  live version (one API request).
- **Analyze tools:** GA4, Google Ads and Meta Pixel audits; duplicate tags/triggers/variables;
  missing, broken and unused items; consent settings; container validation (errors only);
  full health check; version comparison with changed fields. Every audit reads one snapshot
  and carries `evidence_type: "api_configuration"`: it inspects configuration, it doesn't load
  the website or fire tags.
- **Write tools (opt-in groups):** create a workspace; create, update and delete tags,
  triggers and variables in a workspace (`create`, `update`, `delete`); create a version and
  publish a version (`publish`).
- **Write safety:** preview, single-use HMAC token, a person's approval outside the chat
  (MCP elicitation or a native dialog), local audit log. Deletions, Custom HTML tags, Custom
  JavaScript variables, version creation (GTM deletes the workspace) and publishing also need
  `acknowledge_risk=true`. Tokens are bound to the item's fingerprint, the workspace's change
  list or the live version, and the state is re-read before applying, so a change made by
  someone else after the preview stops the write. Updates also send the fingerprint to GTM.
- Publishing preview: the difference from the live version, error-level problems found in the
  version, Custom HTML tags it contains, and the version to republish to roll back.
- **Quota handling:** a client-side sliding-window limiter (default 20 requests per 100
  seconds, `TAGLINC_GTM_REQUESTS_PER_100S`), one-minute read cache cleared by every write,
  retries for reads only, and quota errors explained.
- Least-privilege scopes per enabled group: `tagmanager.readonly`, `tagmanager.edit.containers`,
  `tagmanager.edit.containerversions` and `tagmanager.publish`. `tagmanager.delete.containers`
  is never requested, so deleting whole workspaces isn't offered.
- Strict tool inputs: unknown keys in tag, trigger, variable, parameter and condition
  definitions are rejected; numeric IDs may be sent as JSON numbers.
- Offline demo mode: an in-memory fake of the Tag Manager API with a container that has
  deliberate problems for every audit; writes and publishing change only demo state.
- Shared foundation carried over from TagLinc GA4 MCP (copied, not a dependency): OAuth
  loopback login, ADC and service accounts, OS keyring storage, `doctor`, `auth revoke`,
  `install-config` for 12 clients, optional Streamable HTTP with bearer token or OAuth 2.1
  resource-server mode, native approval dialogs, redacting stderr logging.

### Fixed
- In HTTP mode, uvicorn's access log went to stdout; all uvicorn logs now go to stderr.
- Meta Pixel audit: recognise tags made from Community Template Gallery templates
  (`cvt_<galleryTemplateId>`) and the gallery owner, and resolve pixel IDs held in Constant
  variables (found in the real API test).
- Template and built-in variable lists are summarized instead of returning the raw API
  shape with the full template code.

### Verified
- MCP Inspector CLI 2.18.0 (demo mode): 39 tools, strict schema check without warnings.
- Claude Desktop (demo mode): audit, create with dialog approval, version creation, and a
  publish declined in the dialog that left the live version unchanged. Audits of published
  versions now note that unpublished workspace changes aren't included (found in this test).
  Real Google login and the real Tag Manager API are not verified yet.
- Real Tag Manager API (partially verified): OAuth login with read and edit scopes only, all read
  and audit tools, and tag create/update/delete in a throwaway workspace. Version creation and
  publishing were not run against the real API.

[Unreleased]: https://github.com/mdarkhan/taglinc-gtm-mcp/commits/main
