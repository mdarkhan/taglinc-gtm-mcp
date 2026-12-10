"""A container's configuration at one point: a published version or a workspace.

Audits and diffs work on a snapshot, so a whole audit costs one API request for a
version (``versions:live`` / ``versions/{id}`` return every entity) or six list
requests for a workspace. That matters with a quota of 25 requests per 100 seconds.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from taglinc_gtm_mcp.api import GtmClient

SnapshotSource = Literal["live_version", "version", "workspace"]


@dataclass
class Snapshot:
    source: SnapshotSource
    container: str
    label: str
    version_id: str | None = None
    workspace_id: str | None = None
    tags: list[dict[str, Any]] = field(default_factory=list)
    triggers: list[dict[str, Any]] = field(default_factory=list)
    variables: list[dict[str, Any]] = field(default_factory=list)
    built_in_variables: list[dict[str, Any]] = field(default_factory=list)
    folders: list[dict[str, Any]] = field(default_factory=list)
    templates: list[dict[str, Any]] = field(default_factory=list)
    requests: int = 0

    def describe(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "label": self.label,
            "container": self.container,
            "version_id": self.version_id,
            "workspace_id": self.workspace_id,
            "counts": {
                "tags": len(self.tags),
                "triggers": len(self.triggers),
                "variables": len(self.variables),
                "built_in_variables": len(self.built_in_variables),
                "folders": len(self.folders),
                "templates": len(self.templates),
            },
            "api_requests": self.requests,
        }

    def by_kind(self) -> dict[str, list[dict[str, Any]]]:
        return {
            "tag": self.tags,
            "trigger": self.triggers,
            "variable": self.variables,
            "built_in_variable": self.built_in_variables,
            "folder": self.folders,
            "template": self.templates,
        }


def from_version(container: str, version: dict[str, Any], *, source: SnapshotSource) -> Snapshot:
    version_id = str(version.get("containerVersionId") or "") or None
    name = version.get("name")
    label = f"{'live ' if source == 'live_version' else ''}version {version_id or '?'}"
    if name:
        label += f" ({name})"
    return Snapshot(
        source=source,
        container=container,
        label=label,
        version_id=version_id,
        tags=list(version.get("tag") or []),
        triggers=list(version.get("trigger") or []),
        variables=list(version.get("variable") or []),
        built_in_variables=list(version.get("builtInVariable") or []),
        folders=list(version.get("folder") or []),
        templates=list(version.get("customTemplate") or []),
        requests=1,
    )


def live(client: GtmClient, container: str) -> Snapshot:
    return from_version(container, client.live_version(container), source="live_version")


def version(client: GtmClient, container: str, version_id: str) -> Snapshot:
    data = client.get_resource(f"{container}/versions/{version_id}")
    return from_version(container, data, source="version")


def workspace(client: GtmClient, container: str, workspace_id: str) -> Snapshot:
    path = f"{container}/workspaces/{workspace_id}"
    snap = Snapshot(
        source="workspace",
        container=container,
        label=f"workspace {workspace_id}",
        workspace_id=workspace_id,
    )
    for kind, attr in (
        ("tags", "tags"),
        ("triggers", "triggers"),
        ("variables", "variables"),
        ("built_in_variables", "built_in_variables"),
        ("folders", "folders"),
        ("templates", "templates"),
    ):
        page = client.list_entities(path, kind)  # type: ignore[arg-type]
        setattr(snap, attr, page.items)
        snap.requests += page.pages_fetched
    return snap
