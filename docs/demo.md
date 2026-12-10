# Demo mode

Demo mode serves a synthetic GTM container from an in-memory fake of the Tag Manager API. No
Google account, network or credentials are needed, and nothing you do in demo mode reaches
Google.

```bash
taglinc-gtm-mcp --demo doctor          # check it starts
taglinc-gtm-mcp --demo                 # serve over STDIO
```

Or set `TAGLINC_GTM_DEMO=1` in your MCP client's `env` block. The server's instructions tell
the agent the data is synthetic, and write previews start with `DEMO MODE`.

## What's in the demo container

- Account **Demo Account** (`accounts/6000000001`) with one web container, **Demo Store (web)**
  (`accounts/6000000001/containers/7000000001`, public ID `GTM-DEMO123`). It's the default
  container in demo mode.
- Versions **11** and **12** (live), and workspace **3** with one unpublished tag
  (`GA4 - add_to_cart`).
- Deliberate problems so every audit has something to find:
  - two active Google tags for the same GA4 ID
  - a GA4 event tag without a trigger, sending to an ID no Google tag loads
  - a Google Ads conversion tag without a Conversion Linker
  - the Meta Pixel base code (with PageView) in two Custom HTML tags
  - a paused Universal Analytics tag
  - a Custom HTML tag using `{{Heatmap Site ID}}`, a variable that doesn't exist
  - an unused trigger, a duplicate trigger and an unused variable
  - tags without consent settings

## Writes in demo mode

Enable writes the usual way (`TAGLINC_GTM_CAPABILITIES=read,analyze,create,update,delete,publish`).
The full flow works: preview, token, your approval, then the change is applied to the in-memory
container. You can create a version and publish it, and the live version changes. The demo
writes nothing to the real audit log, and the state resets when the server restarts.
