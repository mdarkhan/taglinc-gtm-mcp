"""Shared plumbing for tools: container/workspace resolution, threading and errors."""

from __future__ import annotations

import functools
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Final, TypeVar

import anyio.to_thread
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from taglinc_gtm_mcp.api import GtmApiError, GtmClient
from taglinc_gtm_mcp.auth import AuthManager
from taglinc_gtm_mcp.config import ConfigError, Settings, normalize_container
from taglinc_gtm_mcp.safety import Approver, AuditLog, ConfirmationManager, DialogApprover

T = TypeVar("T")

READ_ONLY: Final = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=True,  # talks to Google Tag Manager
)


@dataclass
class ToolContext:
    settings: Settings
    client: GtmClient
    auth: AuthManager | None = None
    confirm: ConfirmationManager = field(default_factory=ConfirmationManager)
    audit: AuditLog | None = None
    approver: Approver = field(default_factory=DialogApprover)

    def container_path(self, container: str | None) -> str:
        """Explicit container, else the configured default; public IDs are looked up.

        Blocking (may call the API): use inside a worker thread.
        """
        raw = container or self.settings.default_container
        if not raw:
            raise GtmApiError(
                "invalid_argument",
                "No container given and no default container configured.",
                hint="Pass container (accounts/<id>/containers/<id> or GTM-XXXXXX; find one "
                "with gtm_list_accounts and gtm_list_containers) or set "
                "TAGLINC_GTM_DEFAULT_CONTAINER in your MCP client config.",
            )
        try:
            value = normalize_container(str(raw))
        except ConfigError as exc:
            raise GtmApiError("invalid_argument", str(exc)) from None
        return self.client.resolve_container(value)

    def workspace_path(self, container: str, workspace_id: str | None) -> str:
        """The given workspace, or the container's only workspace. Blocking."""
        if workspace_id:
            return f"{container}/workspaces/{workspace_id}"
        spaces = self.client.list_workspaces(container).items
        if len(spaces) == 1:
            return str(spaces[0]["path"])
        listing = ", ".join(f"{w.get('workspaceId')} ({w.get('name')})" for w in spaces)
        raise GtmApiError(
            "invalid_argument",
            f"This container has {len(spaces)} workspaces; pass workspace_id. "
            f"Workspaces: {listing or 'none'}.",
        )


def tool_error(error: GtmApiError) -> ToolError:
    """A ToolError whose message is structured, secret-free JSON."""
    return ToolError(json.dumps({"error": error.to_info().model_dump()}))


def invalid(message: str) -> ToolError:
    return tool_error(GtmApiError("invalid_argument", message))


async def run_api(fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """Run a blocking API call in a worker thread; map failures to ToolError."""
    try:
        return await anyio.to_thread.run_sync(functools.partial(fn, *args, **kwargs))
    except GtmApiError as exc:
        raise tool_error(exc) from None
