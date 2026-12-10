"""ANALYZE tools: audits, validation and version comparison.

Every audit reads one snapshot of the container's configuration (one API request for a
version, six for a workspace) and says so in its output. Nothing here loads the website
or fires tags.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Annotated, Final, Literal

from mcp.server.mcpserver import MCPServer
from pydantic import Field

from taglinc_gtm_mcp.api import GtmApiError
from taglinc_gtm_mcp.models import AuditOutput, AuditSection, CompareOutput, FindingOut
from taglinc_gtm_mcp.services import audits as A
from taglinc_gtm_mcp.services import diff as D
from taglinc_gtm_mcp.services import snapshot as S
from taglinc_gtm_mcp.tools._common import READ_ONLY, ToolContext, run_api
from taglinc_gtm_mcp.tools.read import Container, WorkspaceId

AuditSource = Annotated[
    Literal["live", "workspace", "version"],
    Field(
        default="live",
        description="live: the published version (default, one API request). workspace: "
        "the draft, including unpublished changes. version: a specific version_id.",
    ),
]
VersionId = Annotated[
    str | None,
    Field(default=None, pattern=r"^[0-9]{1,20}$", description="Needed when source=version."),
]
SnapshotRef = Annotated[
    str,
    Field(
        pattern=r"^(live|workspace|[0-9]{1,20})$",
        description="'live', 'workspace' or a version ID.",
    ),
]
SEVERITIES: Final = ("error", "warning", "info")


def section(result: A.AuditResult) -> AuditSection:
    summary = {s: sum(1 for f in result.findings if f.severity == s) for s in SEVERITIES}
    return AuditSection(
        audit=result.audit,
        summary=summary,
        findings=[FindingOut.model_validate(f.to_dict()) for f in result.findings],
        observed=result.observed,
        notes=result.notes,
    )


def register_analyze_tools(server: MCPServer, ctx: ToolContext) -> None:
    client = ctx.client

    def take(
        container: str | None, source: str, workspace_id: str | None, version_id: str | None
    ) -> S.Snapshot:
        path = ctx.container_path(container)
        if source == "workspace":
            ws = ctx.workspace_path(path, workspace_id)
            return S.workspace(client, path, ws.rsplit("/", 1)[-1])
        if source == "version":
            if not version_id:
                raise GtmApiError("invalid_argument", "source=version needs version_id.")
            return S.version(client, path, version_id)
        return S.live(client, path)

    def audit_output(snap: S.Snapshot, results: Sequence[A.AuditResult]) -> AuditOutput:
        sections = [section(r) for r in results]
        totals = {s: sum(sec.summary[s] for sec in sections) for s in SEVERITIES}
        return AuditOutput(
            container=snap.container,
            snapshot=snap.describe(),
            summary=totals,
            audits=sections,
            notes=[A.DISCLAIMER] + ([A.UNPUBLISHED_NOTE] if snap.source != "workspace" else []),
        )

    def make_audit_tool(
        name: str, title: str, description: str, run: Callable[[S.Snapshot], A.AuditResult]
    ) -> None:
        async def tool(
            container: Container = None,
            source: AuditSource = "live",
            workspace_id: WorkspaceId = None,
            version_id: VersionId = None,
        ) -> AuditOutput:
            def work() -> AuditOutput:
                snap = take(container, source, workspace_id, version_id)
                return audit_output(snap, [run(snap)])

            return await run_api(work)

        server.tool(name=name, title=title, description=description, annotations=READ_ONLY)(tool)

    make_audit_tool(
        "gtm_audit_ga4",
        "Audit GA4 setup in GTM",
        "Check GA4 tracking in the container's configuration: Google tag IDs, duplicate "
        "Google tags, event tags without a name or ID, IDs no Google tag loads, legacy and "
        "Universal Analytics tags.",
        A.audit_ga4,
    )
    make_audit_tool(
        "gtm_audit_google_ads",
        "Audit Google Ads tracking in GTM",
        "Check Google Ads conversion tags (ID and label present, duplicates), the Conversion "
        "Linker, remarketing tags and enhanced-conversion settings visible in tag parameters.",
        A.audit_google_ads,
    )
    make_audit_tool(
        "gtm_audit_meta_pixel",
        "Audit Meta Pixel in GTM",
        "Find Meta (Facebook) Pixel code in Custom HTML and Meta template tags: pixel IDs, "
        "duplicate base code and duplicate PageView tracking.",
        A.audit_meta_pixel,
    )
    make_audit_tool(
        "gtm_detect_duplicates",
        "Find duplicate GTM tags, triggers and variables",
        "Find tags that send the same thing on the same triggers, and identical triggers "
        "or variables.",
        A.detect_duplicates,
    )
    make_audit_tool(
        "gtm_detect_missing",
        "Find missing and unused GTM items",
        "Find tags without triggers, references to triggers or variables that don't exist, "
        "unused triggers and variables, and paused tags.",
        A.detect_missing,
    )
    make_audit_tool(
        "gtm_consent_audit",
        "Audit GTM consent settings",
        "Summarize each tag's consent settings and point out tags that can send data "
        "without additional consent checks.",
        A.consent_audit,
    )
    make_audit_tool(
        "gtm_validate_container",
        "Validate a GTM container",
        "Only the problems that break tracking (error-level findings from every audit). "
        "Use before creating or publishing a version.",
        A.validate,
    )

    @server.tool(
        name="gtm_container_health",
        title="Full GTM container health check",
        description="Run every audit (GA4, Google Ads, Meta Pixel, duplicates, missing, "
        "consent) on one snapshot. One API request for the live version.",
        annotations=READ_ONLY,
    )
    async def gtm_container_health(
        container: Container = None,
        source: AuditSource = "live",
        workspace_id: WorkspaceId = None,
        version_id: VersionId = None,
    ) -> AuditOutput:
        def work() -> AuditOutput:
            snap = take(container, source, workspace_id, version_id)
            return audit_output(snap, A.run(snap, A.AUDITS))

        return await run_api(work)

    @server.tool(
        name="gtm_compare_versions",
        title="Compare GTM versions",
        description="Show what differs between two snapshots: added, removed and changed "
        "tags, triggers, variables, folders and templates, with the changed fields. By "
        "default compares the live version with the workspace (what publishing would change).",
        annotations=READ_ONLY,
    )
    async def gtm_compare_versions(
        container: Container = None,
        base: SnapshotRef = "live",
        target: SnapshotRef = "workspace",
        workspace_id: WorkspaceId = None,
    ) -> CompareOutput:
        def snap_of(path: str, ref: str) -> S.Snapshot:
            if ref == "live":
                return S.live(client, path)
            if ref == "workspace":
                ws = ctx.workspace_path(path, workspace_id)
                return S.workspace(client, path, ws.rsplit("/", 1)[-1])
            return S.version(client, path, ref)

        def work() -> CompareOutput:
            path = ctx.container_path(container)
            before, after = snap_of(path, base), snap_of(path, target)
            result = D.compare(before, after)
            return CompareOutput(
                container=path,
                before=before.describe(),
                after=after.describe(),
                identical=result["identical"],
                totals=result["totals"],
                by_kind=result["by_kind"],
            )

        return await run_api(work)
