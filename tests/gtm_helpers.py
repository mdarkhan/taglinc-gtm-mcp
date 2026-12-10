"""Shared helpers: a server wired to the in-memory fake Tag Manager API."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from mcp import Client

from taglinc_gtm_mcp.api import GtmClient, RateLimiter, RetryPolicy
from taglinc_gtm_mcp.auth import AuthManager
from taglinc_gtm_mcp.config import load_settings
from taglinc_gtm_mcp.demo import DEMO_CONTAINER, FakeGtmServer, demo_transport
from taglinc_gtm_mcp.safety import AuditLog
from taglinc_gtm_mcp.server import build_server

ALL = "read,analyze,create,update,delete,publish"


def fake_client(fake: FakeGtmServer | None = None) -> GtmClient:
    return GtmClient(
        None,
        transport=demo_transport(fake or FakeGtmServer()),
        limiter=RateLimiter(limit=100_000),
        retry=RetryPolicy(max_attempts=1),
    )


def make_server(
    config_dir: Path,
    fake: FakeGtmServer | None = None,
    *,
    caps: str = ALL,
    env: dict[str, str] | None = None,
    auth: AuthManager | None = None,
    default_container: bool = True,
) -> Any:
    values = {"TAGLINC_GTM_CAPABILITIES": caps, "TAGLINC_GTM_CONFIG_DIR": str(config_dir)}
    if default_container:
        values["TAGLINC_GTM_DEFAULT_CONTAINER"] = DEMO_CONTAINER
    values.update(env or {})
    return build_server(load_settings(values), auth=auth, client=fake_client(fake))


async def call(server: Any, tool: str, args: dict[str, Any] | None = None, **kw: Any) -> Any:
    async with Client(server, **kw) as client:
        return await client.call_tool(tool, args or {})


async def preview_then_apply(
    server: Any, tool: str, args: dict[str, Any], *, client_kw: Any = None, **extra: Any
) -> tuple[Any, Any]:
    async with Client(server, **(client_kw or {})) as client:
        preview = await client.call_tool(tool, args)
        assert preview.is_error is False, preview.content
        token = preview.structured_content["confirmation_token"]
        applied = await client.call_tool(tool, {**args, "confirmation_token": token, **extra})
    return preview.structured_content, applied


def error_of(result: Any) -> dict[str, Any]:
    assert result.is_error is True, result.structured_content
    text = result.content[0].text
    payload = json.loads(text[text.index("{") :])
    error: dict[str, Any] = payload["error"]
    return error


def audit_outcomes(config_dir: Path) -> list[str]:
    return [e["outcome"] for e in AuditLog(config_dir).read()]


def codes(output: dict[str, Any]) -> set[str]:
    return {f["code"] for a in output["audits"] for f in a["findings"]}
