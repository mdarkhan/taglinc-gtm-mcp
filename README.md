<p align="center">
  <a href="https://taglinc.com"><img src="https://raw.githubusercontent.com/mdarkhan/taglinc-gtm-mcp/main/assets/taglinc-logo.png" alt="TagLinc" width="360"></a>
</p>

# TagLinc GTM MCP

<!-- mcp-name: io.github.mdarkhan/taglinc-gtm-mcp -->

Open-source [Model Context Protocol](https://modelcontextprotocol.io) server for
**Google Tag Manager**, by [TagLinc](https://taglinc.com).

With it, any MCP-compatible AI assistant can inspect and audit your GTM containers, compare
versions, edit tags, triggers and variables in a workspace, and publish a version (always with
your explicit approval). You use your own Google login, and everything runs on your machine.

> **Independent project.** Not affiliated with or endorsed by Google, Meta, Anthropic, OpenAI or
> any other vendor. "Google Tag Manager" is a trademark of Google LLC.

> **Status: pre-release (0.1.0.dev).** Not yet published on PyPI. Install commands with a
> version number below work once 0.1.0 is released. Until then, see
> [Installing a development build](docs/installation.md#development-build).

## What it does

| Group | Default | Tools |
|---|---|---|
| **read** | on | Accounts, containers (also by `GTM-XXXXXX`), workspaces and their pending changes, tags, triggers, variables, built-in variables, folders, templates, versions, the live version |
| **analyze** | on | GA4, Google Ads and Meta Pixel audits; duplicate and missing/unused items; consent settings; container validation; full health check; version comparison |
| create / update / delete | **off** | Create a workspace; create, update or delete tags, triggers and variables (in a workspace only) |
| publish | **off** | Create a version from a workspace; publish a version to your website |

Things you can ask:

- *"Audit my GTM container. Is anything counted twice?"*
- *"Is my GA4 and Google Ads conversion tracking set up correctly?"*
- *"What will change on the website if I publish the current workspace?"*
- *"Add a Conversion Linker tag on all pages."* (preview, then your approval)
- *"Which tags don't have consent settings?"*

**Audits read the container's configuration through the API.** They don't load your website or
fire tags, so they can't confirm what happens in a browser; every audit result says so
(`evidence_type: "api_configuration"`). Use GTM Preview / Tag Assistant for live checks.

See the [tools reference](docs/tools.md).

## Safety

- Read-only by default. Writes and publishing are separate opt-in groups.
- Every change shows a preview first. **You approve it yourself**, outside the chat: in your
  client's own form, or a native Approve/Cancel dialog on your computer. The agent alone can't
  confirm a change.
- Custom HTML tags and Custom JavaScript variables are marked **high risk**: their code runs on
  your website, and the preview shows the full code.
- Edits go into a workspace. Nothing reaches your website until a version is published, and
  publishing needs its own preview, `acknowledge_risk=true` and your approval. The preview shows
  what changes compared with the live version, any blocking problems, and how to roll back.
- Every applied change is recorded in a local audit log.

## Quick start

1. **Install [uv](https://docs.astral.sh/uv/getting-started/installation/)**. It installs a
   suitable Python for you.
2. **Try it without a Google account** (a synthetic container with deliberate problems):

   ```bash
   uvx taglinc-gtm-mcp==0.1.0 --demo doctor
   ```

3. **Add it to your AI client.** Pick yours:

   | Client | Setup |
   |---|---|
   | Claude Desktop | [guide](docs/installation.md#claude-desktop) · `taglinc-gtm-mcp install-config --client claude-desktop` |
   | Claude Code | [guide](docs/installation.md#claude-code) · `claude mcp add …` |
   | OpenAI Codex CLI | [guide](docs/installation.md#openai-codex-cli) · `codex mcp add …` |
   | Gemini CLI | [guide](docs/installation.md#gemini-cli) · `gemini mcp add …` |
   | Antigravity | [guide](docs/installation.md#antigravity) · `taglinc-gtm-mcp install-config --client antigravity` |
   | Cursor | [guide](docs/installation.md#cursor) |
   | VS Code | [guide](docs/installation.md#vs-code) |
   | Windsurf | [guide](docs/installation.md#windsurf) |
   | Cline | [guide](docs/installation.md#cline) |
   | Roo Code | [guide](docs/installation.md#roo-code) |
   | Continue | [guide](docs/installation.md#continue) |
   | ChatGPT (remote only) | [self-hosted HTTP + OAuth](docs/http-self-hosting.md) |
   | Any other MCP client | [generic](docs/installation.md#generic-mcp-client) |

   `taglinc-gtm-mcp install-config --client <name>` edits a client's config for you. It backs
   up the file, shows the change and asks before replacing anything. Add `--dry-run` to only
   see the change.

4. **Connect Google Tag Manager.** Uses your own free Google Cloud OAuth client with the Tag
   Manager API enabled; the [step-by-step guide](docs/oauth-setup.md) takes about 10 minutes.

   ```bash
   taglinc-gtm-mcp auth login --client-secrets ~/Downloads/client_secret_XXXX.json
   taglinc-gtm-mcp doctor --online
   ```

5. Restart your client and ask a question.

## Compatibility

Built on the official MCP specification (2026-07-28, with older clients supported) and the
official MCP Python SDK. No client-specific behaviour.

**Client status is tracked honestly in the [compatibility matrix](docs/compatibility-matrix.md).**
A client is marked VERIFIED only after a recorded test.

## Requirements and costs

- Python 3.11+ (installed automatically by `uv`), macOS, Windows or Linux.
- A Google account with access to a GTM container (Read for reads; Edit, Approve and Publish
  permissions for the matching write groups).
- **No paid hosting or TagLinc account.** Everything runs locally.
- The Tag Manager API is free, but Google limits it to about **25 requests per 100 seconds and
  10,000 per day per Google Cloud project**. The server paces requests to stay inside that, and
  audits read a whole published version in one request.
- Your AI client may require its own subscription.

## Credentials and scopes

- Credentials stay in your OS keyring. They never go to TagLinc, into client config files,
  logs or tool output.
- Scopes follow the enabled groups: `tagmanager.readonly`; `tagmanager.edit.containers` for
  create/update/delete; `tagmanager.edit.containerversions` and `tagmanager.publish` for
  publish. `tagmanager.delete.containers` is never requested.
- `taglinc-gtm-mcp auth revoke` revokes access at Google.

Details: [security model](docs/security.md) · [reporting vulnerabilities](SECURITY.md).

## Documentation

- [Installation (all clients)](docs/installation.md)
- [Connecting Google (OAuth, ADC, service accounts)](docs/oauth-setup.md)
- [Tools reference](docs/tools.md)
- [Demo mode](docs/demo.md)
- [Security model](docs/security.md)
- [Optional HTTP / remote hosting](docs/http-self-hosting.md)
- [Troubleshooting](docs/troubleshooting.md)
- [Architecture](docs/architecture.md) · [Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md)

## Limitations

- Configuration audits only: no browser, no live firing checks.
- Values that come from non-constant variables (lookup tables, data layer) can't be checked from
  the configuration; audits report them as unresolved instead of guessing.
- Meta's Conversions API and server-side tagging aren't visible in a web container's
  configuration.
- Deleting whole workspaces or containers, user permissions, environments and server-side
  container features (clients, transformations) aren't covered.

## License

[MIT](LICENSE) © TagLinc · [taglinc.com](https://taglinc.com) ·
[github.com/mdarkhan](https://github.com/mdarkhan)
