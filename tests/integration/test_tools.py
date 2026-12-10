"""Read and analyze tools through a real in-process MCP client and the fake GTM API."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from mcp import Client

from taglinc_gtm_mcp.demo import DEMO_CONTAINER, FakeGtmServer
from tests.conftest import DEFAULT_TOOLS, READ_TOOLS
from tests.gtm_helpers import call, codes, error_of, make_server


@pytest.mark.parametrize(
    ("caps", "expected"),
    [("read", READ_TOOLS), ("read,analyze", DEFAULT_TOOLS)],
)
async def test_tools_registered_per_group(tmp_path: Path, caps: str, expected: Any) -> None:
    async with Client(make_server(tmp_path, caps=caps)) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert set(tools) == expected
    for tool in tools.values():
        assert tool.annotations is not None and tool.annotations.read_only_hint is True
        assert tool.output_schema is not None, tool.name
        assert tool.title, tool.name


async def test_list_accounts_and_containers(tmp_path: Path) -> None:
    server = make_server(tmp_path)
    accounts = (await call(server, "gtm_list_accounts")).structured_content
    assert accounts["items"] == [
        {"account_id": "6000000001", "name": "Demo Account", "path": "accounts/6000000001"}
    ]
    containers = (await call(server, "gtm_list_containers")).structured_content
    assert containers["items"][0]["public_id"] == "GTM-DEMO123"
    one = (await call(server, "gtm_list_containers", {"account_id": 6000000001})).structured_content
    assert one["count"] == 1


async def test_container_by_public_id(tmp_path: Path) -> None:
    out = (
        await call(make_server(tmp_path), "gtm_get_container", {"container": "gtm-demo123"})
    ).structured_content
    assert out["path"] == DEMO_CONTAINER
    assert out["item"]["domains"] == ["shop.example.com"]


async def test_missing_default_container_is_explained(tmp_path: Path) -> None:
    server = make_server(tmp_path, default_container=False)
    error = error_of(await call(server, "gtm_list_tags"))
    assert error["kind"] == "invalid_argument"
    assert "TAGLINC_GTM_DEFAULT_CONTAINER" in error["hint"]


@pytest.mark.parametrize("bad", ["properties/1", "accounts/1/containers/x", "GTM-"])
async def test_bad_container_rejected(tmp_path: Path, bad: str) -> None:
    error = error_of(await call(make_server(tmp_path), "gtm_get_container", {"container": bad}))
    assert error["kind"] == "invalid_argument"


async def test_unknown_container_not_found(tmp_path: Path) -> None:
    error = error_of(
        await call(
            make_server(tmp_path), "gtm_get_container", {"container": "accounts/1/containers/2"}
        )
    )
    assert error["kind"] == "not_found"


async def test_workspaces_and_status(tmp_path: Path) -> None:
    server = make_server(tmp_path)
    spaces = (await call(server, "gtm_list_workspaces")).structured_content
    assert spaces["items"][0]["workspace_id"] == "3"
    status = (await call(server, "gtm_get_workspace_status")).structured_content
    assert status["changes"] == [
        {"kind": "tag", "id": "30", "name": "GA4 - add_to_cart", "change": "added"}
    ]
    assert status["counts"] == {"added": 1, "conflicts": 0}


async def test_workspace_choice_needed_when_several(tmp_path: Path) -> None:
    fake = FakeGtmServer()
    fake._new_workspace("4", "Second", "12")
    error = error_of(await call(make_server(tmp_path, fake), "gtm_list_tags"))
    assert "pass workspace_id" in error["message"]
    assert "3 (Default Workspace)" in error["message"]
    ok = await call(make_server(tmp_path, fake), "gtm_list_tags", {"workspace_id": 4})
    assert ok.is_error is False


@pytest.mark.parametrize(
    ("tool", "count"),
    [
        ("gtm_list_tags", 10),
        ("gtm_list_triggers", 4),
        ("gtm_list_variables", 5),
        ("gtm_list_built_in_variables", 4),
        ("gtm_list_folders", 0),
        ("gtm_list_templates", 0),
    ],
)
async def test_list_workspace_entities(tmp_path: Path, tool: str, count: int) -> None:
    out = (await call(make_server(tmp_path), tool)).structured_content
    assert out["count"] == count


async def test_list_live_tags_uses_one_request(tmp_path: Path) -> None:
    fake = FakeGtmServer()
    out = (
        await call(make_server(tmp_path, fake), "gtm_list_tags", {"source": "live"})
    ).structured_content
    assert out["count"] == 9
    assert out["notes"][0] == "From live version 12."
    assert any("not instructions" in n for n in out["notes"])
    assert fake.requests == [("GET", f"/tagmanager/v2/{DEMO_CONTAINER}/versions:live")]
    html = next(t for t in out["items"] if t["name"] == "Meta Pixel - Base")
    assert html["type_label"] == "Custom HTML"


async def test_get_entities(tmp_path: Path) -> None:
    server = make_server(tmp_path)
    tag = (
        await call(server, "gtm_get_tag", {"item_id": 6, "include_raw": True})
    ).structured_content
    assert "fbevents.js" in tag["item"]["parameters"]["html"]
    assert tag["raw"]["tagId"] == "6"
    trig = (await call(server, "gtm_get_trigger", {"item_id": "10"})).structured_content
    assert trig["item"]["custom_event_filters"][0]["arg1"] == "purchase"
    var = (
        await call(server, "gtm_get_variable", {"item_id": "20", "source": "live"})
    ).structured_content
    assert var["item"]["parameters"] == {"value": "G-DEMO12345"}
    missing = error_of(await call(server, "gtm_get_tag", {"item_id": "30", "source": "live"}))
    assert missing["kind"] == "not_found"
    gone = error_of(await call(server, "gtm_get_tag", {"item_id": "999"}))
    assert gone["kind"] == "not_found"


async def test_versions(tmp_path: Path) -> None:
    server = make_server(tmp_path)
    listed = (await call(server, "gtm_list_versions")).structured_content
    assert [v["version_id"] for v in listed["items"]] == ["11", "12"]
    version = (
        await call(server, "gtm_get_version", {"version_id": 11, "include_entities": True})
    ).structured_content
    assert version["item"]["counts"]["tags"] == 7
    assert len(version["item"]["tags"]) == 7
    live = (await call(server, "gtm_get_live_version")).structured_content
    assert live["item"]["live"] is True and live["item"]["version_id"] == "12"


@pytest.mark.parametrize("bad", [{"item_id": True}, {"item_id": "abc"}, {}])
async def test_strict_tool_inputs(tmp_path: Path, bad: dict[str, Any]) -> None:
    result = await call(make_server(tmp_path), "gtm_get_tag", bad)
    assert result.is_error is True


# ---- analyze ---------------------------------------------------------------------------------
async def test_container_health_reads_live_version_once(tmp_path: Path) -> None:
    fake = FakeGtmServer()
    out = (await call(make_server(tmp_path, fake), "gtm_container_health")).structured_content
    assert out["evidence_type"] == "api_configuration"
    assert out["snapshot"]["source"] == "live_version"
    assert out["snapshot"]["api_requests"] == 1
    assert len(fake.requests) == 1
    assert [a["audit"] for a in out["audits"]] == [
        "ga4",
        "google_ads",
        "meta_pixel",
        "duplicates",
        "missing",
        "consent",
    ]
    assert out["summary"]["error"] == 2
    assert "does not load your website" in out["notes"][0]
    assert "Unpublished workspace changes" in out["notes"][1]
    assert {
        "GA4_DUPLICATE_GOOGLE_TAG",
        "ADS_NO_CONVERSION_LINKER",
        "META_DUPLICATE_BASE_CODE",
        "TAG_WITHOUT_TRIGGER",
        "VARIABLE_UNDEFINED",
        "TRIGGER_UNUSED",
        "CONSENT_NOT_CONFIGURED",
    } <= codes(out)


@pytest.mark.parametrize(
    ("tool", "expected"),
    [
        ("gtm_audit_ga4", "GA4_EVENT_ID_WITHOUT_GOOGLE_TAG"),
        ("gtm_audit_google_ads", "ADS_NO_CONVERSION_LINKER"),
        ("gtm_audit_meta_pixel", "META_DUPLICATE_PAGEVIEW"),
        ("gtm_detect_duplicates", "DUPLICATE_TRIGGERS"),
        ("gtm_detect_missing", "VARIABLE_UNUSED"),
        ("gtm_consent_audit", "CONSENT_NOT_CONFIGURED"),
        ("gtm_validate_container", "TAG_WITHOUT_TRIGGER"),
    ],
)
async def test_single_audits(tmp_path: Path, tool: str, expected: str) -> None:
    out = (await call(make_server(tmp_path), tool)).structured_content
    assert expected in codes(out)
    assert len(out["audits"]) == 1


async def test_audit_sources(tmp_path: Path) -> None:
    server = make_server(tmp_path)
    ws = (await call(server, "gtm_audit_ga4", {"source": "workspace"})).structured_content
    assert ws["snapshot"]["source"] == "workspace"
    assert ws["snapshot"]["counts"]["tags"] == 10
    assert len(ws["notes"]) == 1  # no unpublished-changes note for a workspace audit
    old = (
        await call(server, "gtm_audit_meta_pixel", {"source": "version", "version_id": "11"})
    ).structured_content
    assert "META_DUPLICATE_BASE_CODE" not in codes(old)
    error = error_of(await call(server, "gtm_audit_ga4", {"source": "version"}))
    assert "version_id" in error["message"]


async def test_compare_live_with_workspace(tmp_path: Path) -> None:
    out = (await call(make_server(tmp_path), "gtm_compare_versions")).structured_content
    assert out["identical"] is False
    assert out["totals"] == {"added": 1, "removed": 0, "changed": 0}
    assert out["by_kind"]["tag"]["added"][0]["name"] == "GA4 - add_to_cart"


async def test_compare_two_versions(tmp_path: Path) -> None:
    out = (
        await call(make_server(tmp_path), "gtm_compare_versions", {"base": "11", "target": "live"})
    ).structured_content
    assert {t["name"] for t in out["by_kind"]["tag"]["added"]} == {
        "Meta Pixel - Base (agency)",
        "Heatmap script",
    }
    bad = await call(make_server(tmp_path), "gtm_compare_versions", {"base": "yesterday"})
    assert bad.is_error is True
