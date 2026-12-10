"""CREATE / UPDATE / DELETE / PUBLISH tools for GTM, behind preview + confirmation.

Every change follows the same flow:

1. Call without ``confirmation_token`` → a preview (what will change, warnings) and a
   single-use token valid for 10 minutes. Nothing changes.
2. Call again with the same parameters and the token → a *person* approves, then the
   change is applied.
   - Deletions, Custom HTML / Custom JavaScript, creating a version (which deletes the
     workspace) and publishing also need ``acknowledge_risk=true``.
   - The token alone isn't enough: the agent receives it, and live testing showed an
     agent confirming its own preview without asking. A person approves through the
     client's own form (MCP elicitation) or a native dialog on their computer
     (``safety/approval.py``). If neither is possible the change is refused, unless the
     user deliberately set ``TAGLINC_GTM_WRITE_APPROVAL=agent``.
   - Tokens are bound to the item's fingerprint (or the workspace's change list): if
     anything changes after the preview, the token no longer matches.
3. A ``pending`` audit entry is written before the change; the outcome is recorded after.

This module deliberately does not use ``from __future__ import annotations``: the tool
factories below build parameter annotations from the model class they are given.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Annotated, Any, Final, Literal

import anyio.to_thread
from mcp.server.mcpserver import Context, Elicit, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver.resolve import Resolve
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from taglinc_gtm_mcp.api import EntityKind, GtmApiError
from taglinc_gtm_mcp.config import Capability
from taglinc_gtm_mcp.models import (
    NumericId,
    TagFields,
    TriggerFields,
    VariableFields,
    WriteOutput,
)
from taglinc_gtm_mcp.safety import AuditError, ConfirmationError
from taglinc_gtm_mcp.services import audits as A
from taglinc_gtm_mcp.services import entities as E
from taglinc_gtm_mcp.services import snapshot as S
from taglinc_gtm_mcp.services.diff import IGNORED_FIELDS, compare
from taglinc_gtm_mcp.tools._common import ToolContext, invalid, run_api, tool_error
from taglinc_gtm_mcp.tools.read import Container, ItemId, WorkspaceId, workspace_changes

CREATE: Final = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=True
)
UPDATE: Final = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=True
)
DELETE: Final = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=True
)
PUBLISH: Final = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=True
)
PREVIEW_TEXT: Final = 20_000
WORKSPACE_ONLY: Final = (
    "The change goes into the workspace only. It reaches your website only after a version "
    "is created and published."
)

Token = Annotated[
    str | None,
    Field(
        default=None,
        description="Omit to get a preview. Show the preview to the user and wait for their "
        "reply; never pass the token in the same turn as the preview. If they approve, pass "
        "the confirmation_token with exactly the same other parameters. The user is then "
        "asked to approve once more, outside the chat.",
    ),
]
Acknowledge = Annotated[
    bool,
    Field(default=False, description="Must be true to apply a change the preview marks risky."),
]
Name = Annotated[str, Field(min_length=1, max_length=256)]
Notes = Annotated[str, Field(default="", max_length=4096)]
Kind = Literal["tags", "triggers", "variables"]
SINGULAR: Final = {"tags": "tag", "triggers": "trigger", "variables": "variable"}


@dataclass
class Plan:
    target: str
    changes: dict[str, Any]
    warnings: list[str] = field(default_factory=list)
    irreversible: bool = False
    needs_ack: bool = False
    no_change: bool = False
    bind: dict[str, Any] = field(default_factory=dict)  # state the token is tied to


class HumanConfirmation(BaseModel):
    confirm: bool = Field(description="Approve this change to Google Tag Manager?")


def ask_human(
    mcp_ctx: Context, confirmation_token: str | None = None
) -> Elicit[HumanConfirmation] | None:
    """Resolver: ask the person only when a change is being applied and the client can.

    Returns None (no question) for previews and for clients without elicitation. If the
    person declines, the SDK aborts the call before the tool body runs, so nothing changes.
    """
    if confirmation_token is None:
        return None
    caps = mcp_ctx.client_capabilities
    if caps is None or caps.elicitation is None:
        return None
    return Elicit(
        "TagLinc GTM MCP: an AI agent wants to change your Google Tag Manager container. "
        "Approve it?",
        HumanConfirmation,
    )


Human = Annotated[HumanConfirmation | None, Resolve(ask_human)]
HumanStatus = Literal["elicitation", "dialog", "agent_only"]


def _expires(unix: int) -> str:
    return datetime.fromtimestamp(unix, UTC).isoformat(timespec="seconds")


def approval_message(tool: str, plan: Plan, *, demo: bool) -> str:
    """Plain-text summary for the native dialog. Values come from the agent, so it says so."""
    lines = [
        "An AI agent asks to change your Google Tag Manager container.",
        "",
        f"Action: {tool}",
        f"Target: {plan.target}",
    ]
    lines.extend(f"Warning: {w}" for w in plan.warnings)
    if plan.irreversible:
        lines.append("This can't be undone.")
    if demo:
        lines.append("(Demo mode: only in-memory demo data changes.)")
    lines.append("Change: " + json.dumps(plan.changes, ensure_ascii=False, default=str))
    lines += ["", "Approve only if you asked for this change."]
    return "\n".join(lines)


async def _human_approval(
    ctx: ToolContext, human: HumanConfirmation | None, tool: str, plan: Plan
) -> HumanStatus | Literal["declined"]:
    if human is not None:  # the client asked the person (elicitation)
        return "elicitation" if human.confirm else "declined"
    if ctx.settings.write_approval == "agent":
        return "agent_only"
    message = approval_message(tool, plan, demo=ctx.settings.demo)
    decision = await anyio.to_thread.run_sync(ctx.approver.ask, "TagLinc GTM MCP", message)
    if decision == "approved":
        return "dialog"
    if decision == "declined":
        return "declined"
    raise tool_error(
        GtmApiError(
            "permission",
            "Changes need a person's approval, but this client can't ask (no MCP "
            "elicitation) and no approval dialog can be shown here. Nothing was modified.",
            hint="Use a client with MCP elicitation, or run the server on a desktop. To "
            "rely on the agent's confirmation alone, the user can set "
            "TAGLINC_GTM_WRITE_APPROVAL=agent in the client config.",
        )
    )


async def guarded_write(  # noqa: PLR0912 - one branch per safety step, kept linear on purpose
    ctx: ToolContext,
    human: HumanConfirmation | None,
    *,
    tool: str,
    params: dict[str, Any],
    plan_fn: Callable[[], Plan],
    apply_fn: Callable[[], dict[str, Any]],
    token: str | None,
    acknowledge: bool,
) -> WriteOutput:
    if ctx.auth is not None:
        status = ctx.auth.status()
        if status.state == "needs_reauth":
            raise tool_error(
                GtmApiError(
                    "auth",
                    "The stored credential lacks the permission needed for this change "
                    f"({', '.join(status.missing_scopes)}).",
                    hint="Run `taglinc-gtm-mcp auth login` again to grant it.",
                )
            )

    if token is not None:
        # Re-read live state before applying, so the token is checked against what is in
        # Tag Manager now, not against a cached read from the preview.
        ctx.client.clear_cache()
    plan = await run_api(plan_fn)
    if ctx.settings.demo:
        plan.warnings.insert(
            0, "DEMO MODE: this change only affects in-memory demo data, not Google Tag Manager."
        )
    base: dict[str, Any] = {
        "action": tool,
        "target": plan.target,
        "changes": plan.changes,
        "warnings": plan.warnings,
        "irreversible": plan.irreversible,
        "requires_acknowledgement": plan.needs_ack,
    }
    if plan.no_change:
        return WriteOutput(status="no_change", **base)
    bound = {**params, "_state": plan.bind}

    if token is None:
        new_token, expires = ctx.confirm.issue(tool, bound)
        step = (
            "Show this preview to the user and end your turn. Do not apply it until the "
            "user explicitly approves in their own reply. Then call the tool again with the "
            "same parameters and confirmation_token"
        )
        step += " and acknowledge_risk=true." if plan.needs_ack else "."
        return WriteOutput(
            status="preview",
            confirmation_token=new_token,
            expires_at=_expires(expires),
            next_step=step,
            **base,
        )

    if plan.needs_ack and not acknowledge:
        raise invalid(
            "This change needs acknowledge_risk=true (see the preview's warnings). "
            "Your confirmation token is still valid."
        )
    try:
        ctx.confirm.verify(token, tool, bound)
    except ConfirmationError as exc:
        raise invalid(
            f"{exc} If the item changed after the preview, request a new preview."
        ) from None

    audit = ctx.audit
    profile = ctx.settings.profile
    approval = await _human_approval(ctx, human, tool, plan)
    if approval == "declined":
        if audit is not None:
            audit.record(
                outcome="declined", profile=profile, tool=tool, target=plan.target, params=params
            )
        raise ToolError("The user declined this change. Nothing was modified.")
    human_status: HumanStatus = approval

    audit_id: str | None = None
    if audit is not None:
        try:
            audit_id = audit.record(
                outcome="pending", profile=profile, tool=tool, target=plan.target, params=params
            )
        except AuditError as exc:
            raise tool_error(GtmApiError("internal", f"{exc} The change was not made.")) from None

    try:
        result = await anyio.to_thread.run_sync(apply_fn)
    except GtmApiError as exc:
        if audit is not None:
            audit.record(
                outcome="failed",
                profile=profile,
                tool=tool,
                target=plan.target,
                params=params,
                audit_id=audit_id,
                error_kind=exc.kind,
            )
        if exc.kind in {"timeout", "unavailable"}:
            exc.hint = (
                "The change may or may not have been applied. Check the current state with a "
                "read tool before trying again."
            )
        raise tool_error(exc) from None

    if audit is not None:
        audit.record(
            outcome="applied",
            profile=profile,
            tool=tool,
            target=plan.target,
            params=params,
            audit_id=audit_id,
        )
    return WriteOutput(
        status="applied",
        result=result,
        audit_id=audit_id,
        human_confirmation=human_status,
        **base,
    )


# ---- risk rules and previews -----------------------------------------------------------
def code_warning(kind: str, entity: dict[str, Any]) -> str | None:
    type_ = str(entity.get("type") or "")
    if kind == "tag" and type_ in E.CODE_TAG_TYPES:
        return (
            "HIGH RISK: this is a Custom HTML tag. Its code runs on every page where it "
            "fires. Read the full code in this preview before approving."
        )
    if kind == "variable" and type_ in E.CODE_VARIABLE_TYPES:
        return (
            "HIGH RISK: this is a Custom JavaScript variable. Its code runs on your website. "
            "Read the full code in this preview before approving."
        )
    return None


def _readable(value: Any) -> Any:
    if isinstance(value, list) and value and isinstance(value[0], dict) and "key" in value[0]:
        return {str(p.get("key")): E.param_value(p) for p in value}
    return value


def field_changes(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    keys = (before.keys() | after.keys()) - IGNORED_FIELDS
    out: dict[str, Any] = {}
    for key in sorted(keys):
        if E.canonical(before.get(key)) != E.canonical(after.get(key)):
            out[key] = {
                "before": E.clip(_readable(before.get(key)), PREVIEW_TEXT),
                "after": E.clip(_readable(after.get(key)), PREVIEW_TEXT),
            }
    return out


def register_write_tools(server: MCPServer, ctx: ToolContext) -> None:
    caps = ctx.settings.capabilities
    if Capability.CREATE in caps:
        _register_create(server, ctx)
    if Capability.UPDATE in caps:
        for kind, model in (
            ("tags", TagFields),
            ("triggers", TriggerFields),
            ("variables", VariableFields),
        ):
            _register_update(server, ctx, kind, model)  # type: ignore[arg-type]
    if Capability.DELETE in caps:
        for kind in ("tags", "triggers", "variables"):
            _register_delete(server, ctx, kind)  # type: ignore[arg-type]
    if Capability.PUBLISH in caps:
        _register_publish(server, ctx)


def _workspace(ctx: ToolContext, container: str | None, workspace_id: str | None) -> str:
    return ctx.workspace_path(ctx.container_path(container), workspace_id)


# ---- CREATE ---------------------------------------------------------------------------------
def _register_create(server: MCPServer, ctx: ToolContext) -> None:
    client = ctx.client

    @server.tool(
        name="gtm_create_workspace",
        title="Create a GTM workspace",
        description="Create a new workspace (draft) in a container, e.g. to prepare changes "
        "without touching the default workspace. Preview first; nothing changes until "
        "confirmed.",
        annotations=CREATE,
    )
    async def gtm_create_workspace(
        name: Name,
        description: Notes = "",
        container: Container = None,
        confirmation_token: Token = None,
        human: Human = None,
    ) -> WriteOutput:
        state: dict[str, str] = {}

        def plan() -> Plan:
            state["container"] = ctx.container_path(container)
            return Plan(
                target=state["container"],
                changes={"create_workspace": {"name": name, "description": description}},
            )

        def apply() -> dict[str, Any]:
            ws = client.create_workspace(state["container"], name, description)
            return {"workspace_id": ws.get("workspaceId"), "path": ws.get("path")}

        return await guarded_write(
            ctx,
            human,
            tool="gtm_create_workspace",
            params={"container": container, "name": name, "description": description},
            plan_fn=plan,
            apply_fn=apply,
            token=confirmation_token,
            acknowledge=False,
        )

    for kind, model in (
        ("tags", TagFields),
        ("triggers", TriggerFields),
        ("variables", VariableFields),
    ):
        _register_create_entity(server, ctx, kind, model)  # type: ignore[arg-type]


def _register_create_entity(
    server: MCPServer, ctx: ToolContext, kind: Kind, model: type[TagFields]
) -> None:
    client = ctx.client
    singular = SINGULAR[kind]

    async def tool(
        definition: Any,  # real annotation set below, from `model`
        container: Container = None,
        workspace_id: WorkspaceId = None,
        confirmation_token: Token = None,
        acknowledge_risk: Acknowledge = False,
        human: Human = None,
    ) -> WriteOutput:
        missing = [f for f in ("name", "type") if getattr(definition, f) is None]
        if missing:
            raise invalid(f"A new {singular} needs: {', '.join(missing)}.")
        body = definition.to_api()
        state: dict[str, str] = {}

        def plan() -> Plan:
            ws = _workspace(ctx, container, workspace_id)
            state["workspace"] = ws
            preview = E.summarize(singular, body, max_text=PREVIEW_TEXT)
            p = Plan(target=ws, changes={f"create_{singular}": preview})
            warning = code_warning(singular, body)
            if warning:
                p.warnings.append(warning)
                p.needs_ack = True
            if kind == "tags" and not body.get("firingTriggerId"):
                p.warnings.append("This tag has no firing trigger, so it won't fire.")
            p.warnings.append(WORKSPACE_ONLY)
            return p

        def apply() -> dict[str, Any]:
            created = client.create_entity(state["workspace"], kind, body)
            return {
                "id": E.entity_id(singular, created),
                "name": created.get("name"),
                "path": created.get("path"),
            }

        return await guarded_write(
            ctx,
            human,
            tool=f"gtm_create_{singular}",
            params={"container": container, "workspace_id": workspace_id, "definition": body},
            plan_fn=plan,
            apply_fn=apply,
            token=confirmation_token,
            acknowledge=acknowledge_risk,
        )

    tool.__annotations__["definition"] = Annotated[
        model, Field(description=f"The new {singular}. name and type are required.")
    ]
    server.tool(
        name=f"gtm_create_{singular}",
        title=f"Create a GTM {singular}",
        description=f"Create a {singular} in a workspace. Returns a preview and confirmation "
        "token first; nothing changes until confirmed. Changes reach the website only after "
        "a version is published.",
        annotations=CREATE,
    )(tool)


# ---- UPDATE ---------------------------------------------------------------------------------
def _register_update(
    server: MCPServer, ctx: ToolContext, kind: Kind, model: type[TagFields]
) -> None:
    client = ctx.client
    singular = SINGULAR[kind]

    async def tool(
        item_id: ItemId,
        changes: Any,  # real annotation set below, from `model`
        container: Container = None,
        workspace_id: WorkspaceId = None,
        confirmation_token: Token = None,
        acknowledge_risk: Acknowledge = False,
        human: Human = None,
    ) -> WriteOutput:
        patch = changes.to_api()
        if not patch:
            raise invalid("Pass at least one field to change.")
        state: dict[str, Any] = {}

        def plan() -> Plan:
            path = f"{_workspace(ctx, container, workspace_id)}/{kind}/{item_id}"
            current = client.get_resource(path)
            updated = {**current, **patch}
            state.update(path=path, body=updated, fingerprint=current.get("fingerprint"))
            diff = field_changes(current, updated)
            p = Plan(
                target=f"{path} ({current.get('name')})",
                changes={f"update_{singular}": diff},
                no_change=not diff,
                bind={"fingerprint": current.get("fingerprint")},
            )
            warning = code_warning(singular, updated) or code_warning(singular, current)
            if warning:
                p.warnings.append(warning)
                p.needs_ack = True
            if singular == "tag" and "paused" in diff and updated.get("paused"):
                p.warnings.append("Pausing stops this tag from firing once published.")
            p.warnings.append(WORKSPACE_ONLY)
            return p

        def apply() -> dict[str, Any]:
            saved = client.update_entity(
                state["path"], state["body"], str(state["fingerprint"] or "")
            )
            return {
                "id": item_id,
                "name": saved.get("name"),
                "fingerprint": saved.get("fingerprint"),
            }

        return await guarded_write(
            ctx,
            human,
            tool=f"gtm_update_{singular}",
            params={
                "container": container,
                "workspace_id": workspace_id,
                "item_id": item_id,
                "changes": patch,
            },
            plan_fn=plan,
            apply_fn=apply,
            token=confirmation_token,
            acknowledge=acknowledge_risk,
        )

    tool.__annotations__["changes"] = Annotated[
        model, Field(description="Only the fields to change; others stay as they are.")
    ]
    server.tool(
        name=f"gtm_update_{singular}",
        title=f"Update a GTM {singular}",
        description=f"Change fields of an existing {singular} in a workspace. The preview "
        "shows each changed field before and after. Refused if someone else changes the item "
        "after the preview.",
        annotations=UPDATE,
    )(tool)


# ---- DELETE ---------------------------------------------------------------------------------
def _users_of(ctx: ToolContext, ws: str, kind: Kind, item: dict[str, Any]) -> list[str]:
    """Names of items that would break if ``item`` were deleted."""
    client = ctx.client
    if kind == "triggers":
        tid = str(item.get("triggerId"))
        return [
            str(t.get("name"))
            for t in client.list_entities(ws, "tags").items
            if tid in (t.get("firingTriggerId") or []) or tid in (t.get("blockingTriggerId") or [])
        ]
    if kind == "variables":
        name = str(item.get("name"))
        users: list[str] = []
        kinds: tuple[EntityKind, ...] = ("tags", "triggers", "variables")
        for k in kinds:
            for entity in client.list_entities(ws, k).items:
                if name in E.references(entity) and entity.get("path") != item.get("path"):
                    users.append(str(entity.get("name")))
        return users
    return []


def _register_delete(server: MCPServer, ctx: ToolContext, kind: Kind) -> None:
    client = ctx.client
    singular = SINGULAR[kind]

    async def tool(
        item_id: ItemId,
        container: Container = None,
        workspace_id: WorkspaceId = None,
        confirmation_token: Token = None,
        acknowledge_risk: Acknowledge = False,
        human: Human = None,
    ) -> WriteOutput:
        state: dict[str, str] = {}

        def plan() -> Plan:
            ws = _workspace(ctx, container, workspace_id)
            path = f"{ws}/{kind}/{item_id}"
            current = client.get_resource(path)
            state["path"] = path
            p = Plan(
                target=f"{path} ({current.get('name')})",
                changes={f"delete_{singular}": E.summarize(singular, current)},
                needs_ack=True,
                bind={"fingerprint": current.get("fingerprint")},
            )
            users = _users_of(ctx, ws, kind, current)
            if users:
                p.warnings.append(
                    f"{len(users)} item(s) use this {singular} and may break: "
                    + ", ".join(users[:20])
                )
            p.warnings.append(
                "Deleted from the workspace. Published versions keep their copy until a new "
                "version is published."
            )
            return p

        def apply() -> dict[str, Any]:
            client.delete_entity(state["path"])
            return {"deleted": state["path"]}

        return await guarded_write(
            ctx,
            human,
            tool=f"gtm_delete_{singular}",
            params={"container": container, "workspace_id": workspace_id, "item_id": item_id},
            plan_fn=plan,
            apply_fn=apply,
            token=confirmation_token,
            acknowledge=acknowledge_risk,
        )

    server.tool(
        name=f"gtm_delete_{singular}",
        title=f"Delete a GTM {singular}",
        description=f"Delete a {singular} from a workspace. Needs a preview, "
        "acknowledge_risk=true and the user's approval.",
        annotations=DELETE,
    )(tool)


# ---- PUBLISH --------------------------------------------------------------------------------
def _register_publish(server: MCPServer, ctx: ToolContext) -> None:
    client = ctx.client

    @server.tool(
        name="gtm_create_version",
        title="Create a GTM version from a workspace",
        description="Turn a workspace's changes into a new container version. GTM then "
        "deletes that workspace. This does not publish; gtm_publish_version does.",
        annotations=PUBLISH,
    )
    async def gtm_create_version(
        name: Name,
        notes: Notes = "",
        container: Container = None,
        workspace_id: WorkspaceId = None,
        confirmation_token: Token = None,
        acknowledge_risk: Acknowledge = False,
        human: Human = None,
    ) -> WriteOutput:
        state: dict[str, str] = {}

        def plan() -> Plan:
            ws = _workspace(ctx, container, workspace_id)
            state["workspace"] = ws
            status = client.workspace_status(ws)
            conflicts = status.get("mergeConflict") or []
            if conflicts:
                raise GtmApiError(
                    "conflict",
                    f"The workspace has {len(conflicts)} merge conflict(s) with the latest "
                    "version. Resolve them in Tag Manager first.",
                )
            changes = [c.model_dump() for c in workspace_changes(status)]
            p = Plan(
                target=ws,
                changes={
                    "create_version": {"name": name, "notes": notes},
                    "workspace_changes": changes,
                },
                needs_ack=True,
                irreversible=True,
                bind={"changes": changes},
            )
            if not changes:
                p.warnings.append(
                    "The workspace has no changes; the version would match its base version."
                )
            p.warnings.append(
                "GTM deletes this workspace after creating the version. That can't be undone; "
                "its changes live on in the new version."
            )
            p.warnings.append("Nothing is published yet.")
            return p

        def apply() -> dict[str, Any]:
            result = client.create_version(state["workspace"], name, notes)
            version = result.get("containerVersion") or {}
            return {
                "version_id": version.get("containerVersionId"),
                "version_path": version.get("path"),
                "compiler_error": bool(result.get("compilerError")),
                "sync_status": result.get("syncStatus"),
                "new_workspace_path": result.get("newWorkspacePath"),
            }

        return await guarded_write(
            ctx,
            human,
            tool="gtm_create_version",
            params={
                "container": container,
                "workspace_id": workspace_id,
                "name": name,
                "notes": notes,
            },
            plan_fn=plan,
            apply_fn=apply,
            token=confirmation_token,
            acknowledge=acknowledge_risk,
        )

    @server.tool(
        name="gtm_publish_version",
        title="Publish a GTM version",
        description="Publish a container version to the live website. The preview shows "
        "what changes compared with the live version and any blocking problems. Needs "
        "acknowledge_risk=true and the user's approval.",
        annotations=PUBLISH,
    )
    async def gtm_publish_version(
        version_id: NumericId,
        container: Container = None,
        confirmation_token: Token = None,
        acknowledge_risk: Acknowledge = False,
        human: Human = None,
    ) -> WriteOutput:
        state: dict[str, Any] = {}

        def plan() -> Plan:
            path = ctx.container_path(container)
            version_path = f"{path}/versions/{version_id}"
            version = client.get_resource(version_path)
            live = client.live_version(path)
            live_id = str(live.get("containerVersionId") or "")
            target_snap = S.from_version(path, version, source="version")
            diff = compare(S.from_version(path, live, source="live_version"), target_snap)
            state.update(path=version_path, fingerprint=version.get("fingerprint"))
            p = Plan(
                target=f"{version_path} ({version.get('name')})",
                changes={
                    "publish_version": version_id,
                    "replaces_live_version": live_id,
                    "difference_from_live": diff["totals"],
                    "changed_items": {
                        k: {
                            change: [i["name"] for i in v[change]]
                            for change in ("added", "removed", "changed")
                        }
                        for k, v in diff["by_kind"].items()
                    },
                },
                needs_ack=True,
                bind={"fingerprint": version.get("fingerprint"), "live": live_id},
            )
            p.warnings.append(
                "Publishing changes your live website immediately for every visitor. "
                f"To roll back, publish version {live_id} again."
            )
            if live_id == str(version_id):
                p.warnings.append("This version is already live.")
            elif diff["identical"]:
                p.warnings.append("This version has the same configuration as the live one.")
            for finding in A.validate(target_snap).findings[:10]:
                p.warnings.append(f"Problem found: {finding.message}")
            code_tags = [
                str(t.get("name")) for t in target_snap.tags if t.get("type") in E.CODE_TAG_TYPES
            ]
            if code_tags:
                p.warnings.append(
                    f"The version contains {len(code_tags)} Custom HTML tag(s) that run code "
                    "on your site: " + ", ".join(code_tags[:10])
                )
            return p

        def apply() -> dict[str, Any]:
            result = client.publish_version(state["path"], state["fingerprint"])
            version = result.get("containerVersion") or {}
            return {
                "published_version_id": version.get("containerVersionId") or version_id,
                "compiler_error": bool(result.get("compilerError")),
            }

        return await guarded_write(
            ctx,
            human,
            tool="gtm_publish_version",
            params={"container": container, "version_id": version_id},
            plan_fn=plan,
            apply_fn=apply,
            token=confirmation_token,
            acknowledge=acknowledge_risk,
        )
