"""Write and publish tools: preview, token, human approval, audit log, fake GTM state."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import mcp.types as mt
import pytest
from mcp import Client
from pydantic import SecretStr

from taglinc_gtm_mcp.auth import AuthManager
from taglinc_gtm_mcp.auth.scopes import READONLY
from taglinc_gtm_mcp.auth.store import CredentialStore, MemoryBackend, StoredCredential
from taglinc_gtm_mcp.config import load_settings
from taglinc_gtm_mcp.demo import FakeGtmServer
from tests.conftest import CREATE_TOOLS, DELETE_TOOLS, PUBLISH_TOOLS, UPDATE_TOOLS
from tests.gtm_helpers import (
    ALL,
    audit_outcomes,
    call,
    error_of,
    make_server,
    preview_then_apply,
)

WRITE_TOOLS = CREATE_TOOLS | UPDATE_TOOLS | DELETE_TOOLS | PUBLISH_TOOLS
LINKER = {
    "definition": {
        "name": "Conversion Linker",
        "type": "gclidw",
        "firing_trigger_ids": ["2147479553"],
    }
}


def ws_tags(fake: FakeGtmServer, ws: str = "3") -> dict[str, dict[str, Any]]:
    return {t["tagId"]: t for t in fake.workspaces[ws]["tag"]}


def writes(fake: FakeGtmServer) -> list[tuple[str, str]]:
    return [r for r in fake.requests if r[0] != "GET"]


@pytest.mark.parametrize(
    ("caps", "expected"),
    [
        ("read,analyze", set()),
        ("read,create", CREATE_TOOLS),
        ("read,update", UPDATE_TOOLS),
        ("read,delete", DELETE_TOOLS),
        ("read,publish", PUBLISH_TOOLS),
        (ALL, WRITE_TOOLS),
    ],
)
async def test_write_tools_registered_per_group(tmp_path: Path, caps: str, expected: Any) -> None:
    async with Client(make_server(tmp_path, caps=caps)) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert set(tools) & WRITE_TOOLS == expected
    for name in expected:
        ann = tools[name].annotations
        assert ann is not None and ann.read_only_hint is False


async def test_create_tag_preview_then_apply(tmp_path: Path, dialog: Any) -> None:
    fake = FakeGtmServer()
    preview, applied = await preview_then_apply(
        make_server(tmp_path, fake), "gtm_create_tag", LINKER
    )
    assert preview["status"] == "preview"
    assert preview["changes"]["create_tag"]["type_label"] == "Conversion Linker"
    assert "end your turn" in preview["next_step"]
    assert preview["requires_acknowledgement"] is False
    out = applied.structured_content
    assert out["status"] == "applied"
    assert out["human_confirmation"] == "dialog"
    new_id = out["result"]["id"]
    assert ws_tags(fake)[new_id]["type"] == "gclidw"
    assert audit_outcomes(tmp_path) == ["pending", "applied"]
    title, message = dialog.asked[0]
    assert title == "TagLinc GTM MCP"
    assert "gtm_create_tag" in message and "Conversion Linker" in message


async def test_preview_alone_changes_nothing(tmp_path: Path) -> None:
    fake = FakeGtmServer()
    out = (await call(make_server(tmp_path, fake), "gtm_create_tag", LINKER)).structured_content
    assert out["confirmation_token"]
    assert writes(fake) == []
    assert audit_outcomes(tmp_path) == []


async def test_new_tag_needs_name_and_type(tmp_path: Path) -> None:
    error = error_of(
        await call(make_server(tmp_path), "gtm_create_tag", {"definition": {"name": "x"}})
    )
    assert "needs: type" in error["message"]


async def test_tag_without_trigger_warns(tmp_path: Path) -> None:
    out = (
        await call(
            make_server(tmp_path), "gtm_create_tag", {"definition": {"name": "x", "type": "img"}}
        )
    ).structured_content
    assert any("won't fire" in w for w in out["warnings"])


async def test_token_reuse_and_tampering(tmp_path: Path) -> None:
    server = make_server(tmp_path)
    async with Client(server) as client:
        preview = (await client.call_tool("gtm_create_tag", LINKER)).structured_content
        token = preview["confirmation_token"]
        other = {"definition": {**LINKER["definition"], "name": "Other"}}
        tampered = await client.call_tool("gtm_create_tag", {**other, "confirmation_token": token})
        assert "doesn't match" in error_of(tampered)["message"]
        ok = await client.call_tool("gtm_create_tag", {**LINKER, "confirmation_token": token})
        assert ok.is_error is False
        again = await client.call_tool("gtm_create_tag", {**LINKER, "confirmation_token": token})
        assert again.is_error is True


async def test_custom_html_is_high_risk(tmp_path: Path) -> None:
    fake = FakeGtmServer()
    args = {
        "definition": {
            "name": "Chat",
            "type": "html",
            "firing_trigger_ids": [2147479553],
            "parameters": [{"key": "html", "value": "<script>chat()</script>"}],
        }
    }
    server = make_server(tmp_path, fake)
    preview = (await call(server, "gtm_create_tag", args)).structured_content
    assert preview["requires_acknowledgement"] is True
    assert "HIGH RISK" in preview["warnings"][0]
    assert preview["changes"]["create_tag"]["parameters"]["html"] == "<script>chat()</script>"
    async with Client(server) as client:
        p = (await client.call_tool("gtm_create_tag", args)).structured_content
        no_ack = await client.call_tool(
            "gtm_create_tag", {**args, "confirmation_token": p["confirmation_token"]}
        )
        assert "acknowledge_risk=true" in error_of(no_ack)["message"]
        ok = await client.call_tool(
            "gtm_create_tag",
            {**args, "confirmation_token": p["confirmation_token"], "acknowledge_risk": True},
        )
        assert ok.structured_content["status"] == "applied"


async def test_custom_js_variable_is_high_risk(tmp_path: Path) -> None:
    args = {
        "definition": {
            "name": "JS",
            "type": "jsm",
            "parameters": [{"key": "javascript", "value": "function(){return 1}"}],
        }
    }
    out = (await call(make_server(tmp_path), "gtm_create_variable", args)).structured_content
    assert out["requires_acknowledgement"] is True


async def test_create_trigger_and_workspace(tmp_path: Path) -> None:
    fake = FakeGtmServer()
    trig = {
        "definition": {
            "name": "CE - lead",
            "type": "customEvent",
            "custom_event_filters": [{"type": "equals", "arg0": "{{_event}}", "arg1": "lead"}],
        }
    }
    _, applied = await preview_then_apply(make_server(tmp_path, fake), "gtm_create_trigger", trig)
    assert applied.structured_content["result"]["name"] == "CE - lead"
    _, ws = await preview_then_apply(
        make_server(tmp_path, fake), "gtm_create_workspace", {"name": "Agent changes"}
    )
    new_id = ws.structured_content["result"]["workspace_id"]
    assert fake.workspaces[new_id]["meta"]["name"] == "Agent changes"


async def test_update_shows_before_after_and_uses_fingerprint(tmp_path: Path) -> None:
    fake = FakeGtmServer()
    args = {"item_id": "4", "changes": {"firing_trigger_ids": ["11"], "paused": True}}
    preview, applied = await preview_then_apply(make_server(tmp_path, fake), "gtm_update_tag", args)
    change = preview["changes"]["update_tag"]
    assert change["firingTriggerId"] == {"before": None, "after": ["11"]}
    assert change["paused"] == {"before": None, "after": True}
    assert any("Pausing" in w for w in preview["warnings"])
    assert applied.structured_content["status"] == "applied"
    tag = ws_tags(fake)["4"]
    assert tag["firingTriggerId"] == ["11"] and tag["paused"] is True
    assert tag["parameter"][0]["value"] == "sign_up"  # untouched fields kept


async def test_update_refused_if_item_changed_after_preview(tmp_path: Path) -> None:
    fake = FakeGtmServer()
    server = make_server(tmp_path, fake)
    args = {"item_id": "4", "changes": {"notes": "x"}}
    async with Client(server) as client:
        preview = (await client.call_tool("gtm_update_tag", args)).structured_content
        ws_tags(fake)["4"]["fingerprint"] = "someone-else"  # changed in the GTM UI
        server_client = client
        result = await server_client.call_tool(
            "gtm_update_tag", {**args, "confirmation_token": preview["confirmation_token"]}
        )
    assert "doesn't match" in error_of(result)["message"]
    assert writes(fake) == []


async def test_update_conflict_from_api_is_reported(tmp_path: Path) -> None:
    fake = FakeGtmServer()
    original = fake._workspace

    def stale_put(method: str, ws_id: str, tail: str, query: dict[str, str], body: Any) -> Any:
        if method == "PUT":
            query = {**query, "fingerprint": "stale"}
        return original(method, ws_id, tail, query, body)

    fake._workspace = stale_put  # type: ignore[method-assign]
    _, applied = await preview_then_apply(
        make_server(tmp_path, fake),
        "gtm_update_variable",
        {"item_id": "23", "changes": {"notes": "n"}},
    )
    assert error_of(applied)["kind"] == "conflict"
    assert audit_outcomes(tmp_path) == ["pending", "failed"]


async def test_update_with_no_difference(tmp_path: Path) -> None:
    out = (
        await call(
            make_server(tmp_path),
            "gtm_update_tag",
            {"item_id": "4", "changes": {"name": "GA4 - sign_up"}},
        )
    ).structured_content
    assert out["status"] == "no_change"
    empty = error_of(
        await call(make_server(tmp_path), "gtm_update_tag", {"item_id": "4", "changes": {}})
    )
    assert "at least one field" in empty["message"]


async def test_delete_trigger_warns_about_users(tmp_path: Path) -> None:
    fake = FakeGtmServer()
    preview, applied = await preview_then_apply(
        make_server(tmp_path, fake), "gtm_delete_trigger", {"item_id": "10"}, acknowledge_risk=True
    )
    assert preview["requires_acknowledgement"] is True
    assert any("GA4 - purchase" in w for w in preview["warnings"])
    assert applied.structured_content["status"] == "applied"
    assert "10" not in {t["triggerId"] for t in fake.workspaces["3"]["trigger"]}


async def test_delete_variable_lists_references(tmp_path: Path) -> None:
    out = (
        await call(make_server(tmp_path), "gtm_delete_variable", {"item_id": "20"})
    ).structured_content
    warning = next(w for w in out["warnings"] if "use this variable" in w)
    assert "Google tag - GA4" in warning


async def test_delete_tag(tmp_path: Path) -> None:
    fake = FakeGtmServer()
    _, applied = await preview_then_apply(
        make_server(tmp_path, fake), "gtm_delete_tag", {"item_id": "8"}, acknowledge_risk=True
    )
    assert applied.structured_content["result"]["deleted"].endswith("/tags/8")
    assert "8" not in ws_tags(fake)


async def test_create_version_then_publish(tmp_path: Path) -> None:
    fake = FakeGtmServer()
    server = make_server(tmp_path, fake)
    preview, applied = await preview_then_apply(
        server, "gtm_create_version", {"name": "Add to cart"}, acknowledge_risk=True
    )
    assert preview["irreversible"] is True
    assert preview["changes"]["workspace_changes"][0]["name"] == "GA4 - add_to_cart"
    assert any("deletes this workspace" in w for w in preview["warnings"])
    result = applied.structured_content["result"]
    assert result["version_id"] == "13" and result["compiler_error"] is False
    assert "3" not in fake.workspaces
    assert fake.live_id == "12"  # creating a version never publishes

    publish, done = await preview_then_apply(
        server, "gtm_publish_version", {"version_id": "13"}, acknowledge_risk=True
    )
    assert publish["changes"]["replaces_live_version"] == "12"
    assert publish["changes"]["changed_items"]["tag"]["added"] == ["GA4 - add_to_cart"]
    assert any("publish version 12 again" in w for w in publish["warnings"])
    assert any(w.startswith("Problem found:") for w in publish["warnings"])
    assert any("Custom HTML" in w for w in publish["warnings"])
    assert done.structured_content["result"]["published_version_id"] == "13"
    assert fake.live_id == "13"
    assert audit_outcomes(tmp_path) == ["pending", "applied", "pending", "applied"]


async def test_publish_requires_acknowledgement_and_approval(tmp_path: Path, dialog: Any) -> None:
    fake = FakeGtmServer()
    dialog.answer = "declined"
    _, applied = await preview_then_apply(
        make_server(tmp_path, fake),
        "gtm_publish_version",
        {"version_id": "11"},
        acknowledge_risk=True,
    )
    assert "declined" in applied.content[0].text
    assert fake.live_id == "12"
    assert audit_outcomes(tmp_path) == ["declined"]


async def test_publish_already_live_version_warns(tmp_path: Path) -> None:
    out = (
        await call(make_server(tmp_path), "gtm_publish_version", {"version_id": "12"})
    ).structured_content
    assert "This version is already live." in out["warnings"]


async def test_create_version_refuses_conflicts(tmp_path: Path) -> None:
    fake = FakeGtmServer()
    original = fake._status
    fake._status = lambda ws: {**original(ws), "mergeConflict": [{"x": 1}]}  # type: ignore[method-assign]
    error = error_of(await call(make_server(tmp_path, fake), "gtm_create_version", {"name": "v"}))
    assert error["kind"] == "conflict"


async def test_publish_token_bound_to_live_version(tmp_path: Path) -> None:
    fake = FakeGtmServer()
    server = make_server(tmp_path, fake)
    async with Client(server) as client:
        preview = (
            await client.call_tool("gtm_publish_version", {"version_id": "11"})
        ).structured_content
        fake.live_id = "11"  # someone published in the meantime
        result = await client.call_tool(
            "gtm_publish_version",
            {
                "version_id": "11",
                "confirmation_token": preview["confirmation_token"],
                "acknowledge_risk": True,
            },
        )
    assert "doesn't match" in error_of(result)["message"]


# ---- human approval -------------------------------------------------------------------------
@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_elicitation_approves(tmp_path: Path, mode: str, dialog: Any) -> None:
    asked: list[str] = []

    async def approve(context: Any, params: mt.ElicitRequestParams) -> mt.ElicitResult:
        asked.append(params.message)
        return mt.ElicitResult(action="accept", content={"confirm": True})

    _, applied = await preview_then_apply(
        make_server(tmp_path),
        "gtm_create_tag",
        LINKER,
        client_kw={"elicitation_callback": approve, "mode": mode},
    )
    assert len(asked) == 1
    assert "Google Tag Manager container" in asked[0]
    assert applied.structured_content["human_confirmation"] == "elicitation"
    assert dialog.asked == []


@pytest.mark.parametrize(
    ("action", "confirm", "audit"), [("decline", False, []), ("accept", False, ["declined"])]
)
async def test_elicitation_declined(
    tmp_path: Path, action: str, confirm: bool, audit: list[str]
) -> None:
    async def answer(context: Any, params: mt.ElicitRequestParams) -> mt.ElicitResult:
        return mt.ElicitResult(action=action, content={"confirm": confirm})  # type: ignore[arg-type]

    fake = FakeGtmServer()
    _, applied = await preview_then_apply(
        make_server(tmp_path, fake),
        "gtm_create_tag",
        LINKER,
        client_kw={"elicitation_callback": answer},
    )
    assert applied.is_error is True
    assert writes(fake) == []
    assert audit_outcomes(tmp_path) == audit


async def test_no_way_to_ask_a_person_refuses(tmp_path: Path, dialog: Any) -> None:
    dialog.answer = "unavailable"
    fake = FakeGtmServer()
    _, applied = await preview_then_apply(make_server(tmp_path, fake), "gtm_create_tag", LINKER)
    error = error_of(applied)
    assert error["kind"] == "permission"
    assert "TAGLINC_GTM_WRITE_APPROVAL=agent" in error["hint"]
    assert writes(fake) == []


async def test_agent_mode_skips_the_dialog(tmp_path: Path, dialog: Any) -> None:
    server = make_server(tmp_path, env={"TAGLINC_GTM_WRITE_APPROVAL": "agent"})
    _, applied = await preview_then_apply(server, "gtm_create_tag", LINKER)
    assert applied.structured_content["human_confirmation"] == "agent_only"
    assert dialog.asked == []


async def test_missing_edit_scope_requires_relogin(tmp_path: Path) -> None:
    settings = load_settings(
        {"TAGLINC_GTM_CAPABILITIES": ALL, "TAGLINC_GTM_CONFIG_DIR": str(tmp_path)}
    )
    store = CredentialStore(MemoryBackend(), tmp_path)
    store.put(
        "default",
        StoredCredential(
            kind="oauth_user",
            scopes=[READONLY],
            client_id="cid",
            client_secret=SecretStr("s"),
            refresh_token=SecretStr("r"),
        ),
    )
    fake = FakeGtmServer()
    server = make_server(tmp_path, fake, auth=AuthManager(settings, store=store))
    error = error_of(await call(server, "gtm_create_tag", LINKER))
    assert error["kind"] == "auth"
    assert "tagmanager" in error["message"]
    assert writes(fake) == []


async def test_unwritable_audit_log_blocks_the_change(tmp_path: Path) -> None:
    config_file = tmp_path / "config-is-a-file"
    config_file.write_text("x", encoding="utf-8")
    fake = FakeGtmServer()
    _, applied = await preview_then_apply(make_server(config_file, fake), "gtm_create_tag", LINKER)
    assert "change was not made" in error_of(applied)["message"]
    assert writes(fake) == []


async def test_demo_mode_labels_writes(tmp_path: Path) -> None:
    from taglinc_gtm_mcp.server import build_server

    settings = load_settings(
        {
            "TAGLINC_GTM_DEMO": "1",
            "TAGLINC_GTM_CAPABILITIES": ALL,
            "TAGLINC_GTM_CONFIG_DIR": str(tmp_path),
        }
    )
    out = (await call(build_server(settings), "gtm_create_tag", LINKER)).structured_content
    assert out["warnings"][0].startswith("DEMO MODE")
