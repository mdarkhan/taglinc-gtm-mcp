# Architecture

TagLinc GTM MCP is a local process. An MCP client starts it (`taglinc-gtm-mcp`, usually via
`uvx`) and talks to it over STDIO. The optional Streamable HTTP transport is for self-hosted
remote use.

```
transport/   STDIO (default) · Streamable HTTP: bearer token / OAuth 2.1 resource server
tools/       read.py · analyze.py · write.py: validate → call services/API → structured output
safety/      preview/confirm tokens · human approval (elicitation or native dialog) · audit log
services/    snapshot.py (a version or workspace) · audits.py · diff.py · entities.py
api/         GtmClient: REST over httpx · rate limiter · read cache · retries · error mapping
auth/        OAuth loopback + PKCE · ADC · service accounts · OS keyring · scopes per group
demo/        in-memory fake of the Tag Manager API, served through httpx.MockTransport
server.py    builds the MCP server; registers only the enabled capability groups
config.py    non-secret settings from environment variables
```

## Design decisions

- **REST, not a Google client library.** The Tag Manager API v2 is a small JSON API. Calling it
  with `httpx` keeps dependencies pure-Python (good for `uvx` and MCPB bundles) and lets demo
  mode and tests run the real client against an in-memory fake.
- **Quota first.** Google allows about 25 requests per 100 seconds per Cloud project. The client
  paces requests with a sliding window (20 by default), caches reads for a minute, and audits
  work on a snapshot: one request for a published version, six for a workspace.
- **Audits are configuration checks.** They never load a website. Every audit result carries
  `evidence_type: "api_configuration"` so agents don't present them as live verification.
  Values from non-constant variables are reported as unresolved, never guessed.
- **Changes go through workspaces.** Write tools only touch a workspace. Reaching the website
  takes two more explicit steps (create a version, publish it), each with its own preview,
  acknowledgement and human approval.
- **Optimistic concurrency.** Confirmation tokens are bound to the item's fingerprint (or the
  workspace's change list, or the live version), the state is re-read before applying, and
  updates send the fingerprint to GTM, so concurrent edits are never overwritten.
- **Least privilege.** Tools from disabled groups aren't registered, and OAuth scopes follow the
  enabled groups. The scope that can delete containers is never requested.
- **Independent repository.** Shared code from TagLinc GA4 MCP (auth, safety, transport, install
  helpers) is copied, not imported, so each TagLinc server installs and releases on its own.
- **No secrets in config.** Credentials live in the OS keyring, never in environment variables,
  client config files, logs or tool output.
