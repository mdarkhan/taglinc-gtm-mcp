"""Entity helpers, audits, diff and input models, on hand-built snapshots."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from taglinc_gtm_mcp.demo import DEMO_CONTAINER, FakeGtmServer
from taglinc_gtm_mcp.models import ConditionInput, ParameterInput, TagFields, TriggerFields
from taglinc_gtm_mcp.services import audits as A
from taglinc_gtm_mcp.services import diff as D
from taglinc_gtm_mcp.services import entities as E
from taglinc_gtm_mcp.services.snapshot import Snapshot, from_version

ALL_PAGES = "2147479553"


def p(key: str, value: str, type_: str = "template") -> dict[str, Any]:
    return {"type": type_, "key": key, "value": value}


def tag(tid: str, name: str, type_: str, *params: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {
        "tagId": tid,
        "name": name,
        "type": type_,
        "parameter": list(params),
        "firingTriggerId": [ALL_PAGES],
        **extra,
    }


def snap(**kwargs: Any) -> Snapshot:
    return Snapshot(source="live_version", container="accounts/1/containers/2", label="t", **kwargs)


def found(result: A.AuditResult) -> set[str]:
    return {f.code for f in result.findings}


# ---- entity helpers ------------------------------------------------------------------------
def test_param_values_nest() -> None:
    row = {"type": "map", "map": [p("parameter", "value"), p("parameterValue", "{{v}}")]}
    entity = {
        "parameter": [p("eventName", "purchase"), {"type": "list", "key": "rows", "list": [row]}]
    }
    assert E.params(entity) == {
        "eventName": "purchase",
        "rows": [{"parameter": "value", "parameterValue": "{{v}}"}],
    }
    assert E.references(entity) == {"v"}
    assert E.text_param(entity, "missing") is None


def test_summaries_clip_long_code_and_label_types() -> None:
    long_html = "<script>" + "x" * 5000 + "</script>"
    summary = E.summarize("tag", tag("1", "HTML", "html", p("html", long_html)), max_text=100)
    assert summary["type_label"] == "Custom HTML"
    assert "more characters" in summary["parameters"]["html"]
    assert E.type_label("tag", "cvt_123_456") == "Custom template"
    assert E.type_label("variable", "jsm") == "Custom JavaScript"
    assert E.entity_id("built_in_variable", {"type": "pageUrl"}) == "pageUrl"


# ---- GA4 -------------------------------------------------------------------------------------
def test_ga4_audit_resolves_constants_and_finds_problems() -> None:
    s = snap(
        tags=[
            tag("1", "Google tag", "googtag", p("tagId", "{{ID}}")),
            tag("2", "Google tag copy", "googtag", p("tagId", "G-ABC1234")),
            tag("3", "ok", "gaawe", p("eventName", "x"), p("measurementIdOverride", "{{ID}}")),
            tag(
                "4", "other", "gaawe", p("eventName", "y"), p("measurementIdOverride", "G-ZZZ9999")
            ),
            tag("5", "no name", "gaawe", p("measurementIdOverride", "G-ABC1234")),
            tag("6", "var", "gaawe", p("eventName", "z"), p("measurementIdOverride", "{{Lookup}}")),
            tag("7", "UA", "ua", p("trackingId", "UA-1-1")),
            tag("8", "legacy", "gaawc", p("measurementId", "G-NEW0001")),
            tag("9", "config no id", "googtag"),
        ],
        variables=[
            {"variableId": "20", "name": "ID", "type": "c", "parameter": [p("value", "G-ABC1234")]}
        ],
    )
    result = A.audit_ga4(s)
    assert {
        "GA4_DUPLICATE_GOOGLE_TAG",
        "GA4_EVENT_ID_WITHOUT_GOOGLE_TAG",
        "GA4_EVENT_NO_NAME",
        "GA4_ID_FROM_VARIABLE",
        "GA4_UNIVERSAL_ANALYTICS_TAGS",
        "GA4_LEGACY_CONFIG_TAG",
        "GA4_MULTIPLE_MEASUREMENT_IDS",
        "GA4_CONFIG_NO_ID",
    } <= found(result)
    assert result.observed["google_tag_ids"] == ["G-ABC1234", "G-NEW0001"]


def test_ga4_events_without_google_tag_and_missing_id() -> None:
    s = snap(tags=[tag("1", "e", "gaawe", p("eventName", "x"))])
    assert found(A.audit_ga4(s)) == {"GA4_EVENT_NO_ID", "GA4_EVENTS_WITHOUT_GOOGLE_TAG"}


def test_paused_duplicates_are_not_counted() -> None:
    s = snap(
        tags=[
            tag("1", "a", "googtag", p("tagId", "G-ABC1234")),
            tag("2", "b", "googtag", p("tagId", "G-ABC1234"), paused=True),
        ]
    )
    assert "GA4_DUPLICATE_GOOGLE_TAG" not in found(A.audit_ga4(s))


# ---- Google Ads ------------------------------------------------------------------------------
def test_google_ads_audit() -> None:
    conv = (p("conversionId", "123456"), p("conversionLabel", "abc"))
    s = snap(
        tags=[
            tag("1", "conv", "awct", *conv, p("enhancedConversion", "true")),
            tag("2", "conv dup", "awct", *conv),
            tag("3", "conv broken", "awct", p("conversionId", "123456")),
            tag("4", "linker", "gclidw", paused=True),
            tag("5", "gtag", "googtag", p("tagId", "AW-999")),
        ]
    )
    result = A.audit_google_ads(s)
    assert {
        "ADS_DUPLICATE_CONVERSION",
        "ADS_CONVERSION_INCOMPLETE",
        "ADS_NO_CONVERSION_LINKER",
        "ADS_CONVERSION_LINKER_PAUSED",
    } <= found(result)
    assert result.observed["conversion_ids"] == ["123456", "AW-999"]
    assert result.observed["enhanced_conversion_parameters"] == {
        "conv": {"enhancedConversion": "true"}
    }


def test_google_ads_note_when_no_enhanced_settings() -> None:
    s = snap(
        tags=[
            tag("1", "c", "awct", p("conversionId", "1"), p("conversionLabel", "l")),
            tag("2", "l", "gclidw"),
        ]
    )
    result = A.audit_google_ads(s)
    assert found(result) == set()
    assert any("enhanced" in n for n in result.notes)


# ---- Meta ------------------------------------------------------------------------------------
BASE = (
    "<script>connect.facebook.net/en_US/fbevents.js fbq('init', '111222333444');"
    "fbq('track', 'PageView');</script>"
)


def test_meta_audit_html_and_templates() -> None:
    s = snap(
        tags=[
            tag("1", "base", "html", p("html", BASE)),
            tag("2", "base 2", "html", p("html", BASE.replace("111222333444", "555666777888"))),
            tag("3", "base 3", "html", p("html", BASE)),
            tag("4", "template", "cvt_7_42", p("pixelId", "999888777666")),
            tag("5", "other template", "cvt_7_43", p("pixelId", "123123123123")),
        ],
        templates=[
            {"containerId": "7", "templateId": "42", "name": "Facebook Pixel"},
            {"containerId": "7", "templateId": "43", "name": "Something else"},
        ],
    )
    result = A.audit_meta_pixel(s)
    assert {
        "META_DUPLICATE_BASE_CODE",
        "META_DUPLICATE_PAGEVIEW",
        "META_MULTIPLE_PIXELS",
        "META_TEMPLATE_TAGS",
    } <= found(result)
    assert result.observed["pixel_ids"] == ["111222333444", "555666777888", "999888777666"]


def test_meta_audit_gallery_template_and_constant_pixel_id() -> None:
    # Shape seen in the real API: gallery templates are referenced as cvt_<galleryTemplateId>,
    # and the pixel ID often comes from a Constant variable.
    s = snap(
        tags=[
            tag("9", "FB Pixel - Page View", "cvt_ABC12", p("pixelId", "{{Pixel ID}}")),
            tag("10", "Event ID helper", "cvt_ZZZ99"),
        ],
        variables=[
            {
                "variableId": "5",
                "name": "Pixel ID",
                "type": "c",
                "parameter": [p("value", "424242424242")],
            }
        ],
        templates=[
            {
                "containerId": "7",
                "templateId": "4",
                "name": "Pixel",
                "galleryReference": {"owner": "facebook", "galleryTemplateId": "ABC12"},
            },
            {
                "containerId": "7",
                "templateId": "6",
                "name": "Event Id",
                "galleryReference": {"owner": "someone", "galleryTemplateId": "ZZZ99"},
            },
        ],
    )
    result = A.audit_meta_pixel(s)
    assert "META_TEMPLATE_TAGS" in found(result)
    assert result.observed["template_tags"] == 1
    assert result.observed["pixel_ids"] == ["424242424242"]


def test_template_types() -> None:
    assert E.template_types(
        {"containerId": "7", "templateId": "4", "galleryReference": {"galleryTemplateId": "X1"}}
    ) == {"cvt_X1", "cvt_7_4", "cvt_4"}
    assert E.template_types({}) == set()


def test_meta_audit_nothing_found() -> None:
    result = A.audit_meta_pixel(snap(tags=[tag("1", "x", "img")]))
    assert result.findings == []
    assert any("No Meta Pixel" in n for n in result.notes)


# ---- duplicates / missing / consent ---------------------------------------------------------
def test_duplicates() -> None:
    cond = [{"type": "equals", "parameter": [p("arg0", "{{_event}}"), p("arg1", "buy")]}]
    s = snap(
        tags=[tag("1", "a", "img", p("url", "x")), tag("2", "b", "img", p("url", "x"))],
        triggers=[
            {"triggerId": "10", "name": "t1", "type": "customEvent", "customEventFilter": cond},
            {"triggerId": "11", "name": "t2", "type": "customEvent", "customEventFilter": cond},
        ],
        variables=[
            {"variableId": "20", "name": "v1", "type": "v", "parameter": [p("name", "x")]},
            {"variableId": "21", "name": "v2", "type": "v", "parameter": [p("name", "x")]},
        ],
    )
    assert found(A.detect_duplicates(s)) == {
        "DUPLICATE_TAGS",
        "DUPLICATE_TRIGGERS",
        "DUPLICATE_VARIABLES",
    }


def test_missing_references_and_unused_items() -> None:
    group_ref = {
        "type": "list",
        "key": "triggerIds",
        "list": [{"type": "triggerReference", "value": "11"}],
    }
    s = snap(
        tags=[
            {"tagId": "1", "name": "no trigger", "type": "img"},
            {"tagId": "2", "name": "setup only", "type": "img"},
            tag(
                "3",
                "main",
                "html",
                p("html", "{{Defined}} {{Undefined}} {{Page URL}}"),
                setupTag=[{"tagName": "setup only"}],
                teardownTag=[{"tagName": "ghost"}],
            ),
            {**tag("4", "bad trigger", "img"), "firingTriggerId": ["999"], "paused": True},
        ],
        triggers=[
            {"triggerId": "10", "name": "unused", "type": "pageview"},
            {"triggerId": "11", "name": "grouped", "type": "pageview"},
            {"triggerId": "12", "name": "group", "type": "triggerGroup", "parameter": [group_ref]},
        ],
        variables=[
            {"variableId": "20", "name": "Defined", "type": "c", "parameter": [p("value", "1")]},
            {"variableId": "21", "name": "Lonely", "type": "c", "parameter": [p("value", "1")]},
        ],
        built_in_variables=[{"name": "Page URL", "type": "pageUrl"}],
    )
    result = A.detect_missing(s)
    by_code = {f.code: f for f in result.findings}
    assert by_code["TAG_WITHOUT_TRIGGER"].entities[0]["name"] == "no trigger"
    assert by_code["TAG_MISSING_TRIGGER"].severity == "error"
    assert by_code["TAG_MISSING_SEQUENCED_TAG"].message.endswith("doesn't exist.")
    unused_triggers = {f.entities[0]["name"] for f in result.findings if f.code == "TRIGGER_UNUSED"}
    assert unused_triggers == {"unused", "group"}
    unused_vars = {f.entities[0]["name"] for f in result.findings if f.code == "VARIABLE_UNUSED"}
    assert unused_vars == {"Lonely"}
    undefined = [f.message for f in result.findings if f.code == "VARIABLE_UNDEFINED"]
    assert undefined == [
        "'{{Undefined}}' is used but no variable or enabled built-in variable has that name."
    ]
    assert "TAG_PAUSED" in by_code


def test_consent_audit() -> None:
    s = snap(
        tags=[
            tag("1", "pixel", "html", p("html", "x")),
            tag("2", "needed", "awct", consentSettings={"consentStatus": "needed"}),
            {
                **tag("3", "cmp", "html", p("html", "cmp")),
                "firingTriggerId": ["2147479572"],
                "consentSettings": {"consentStatus": "notNeeded"},
            },
        ]
    )
    result = A.consent_audit(s)
    assert found(result) == {"CONSENT_NOT_CONFIGURED", "CONSENT_NEEDED_WITHOUT_TYPES"}
    assert result.observed["consent_status_counts"] == {"notSet": 1, "needed": 1, "notNeeded": 1}
    assert result.observed["consent_initialization_tags"][0]["name"] == "cmp"


def test_consent_audit_notes_missing_consent_initialization() -> None:
    assert A.consent_audit(snap(tags=[])).notes


def test_demo_container_triggers_every_audit() -> None:
    fake = FakeGtmServer()
    s = from_version(DEMO_CONTAINER, fake.versions["12"], source="live_version")
    results = A.run(s, A.AUDITS)
    assert all(r.findings for r in results), [r.audit for r in results if not r.findings]
    validation = A.validate(s)
    assert validation.observed["valid"] is False
    assert {f.severity for f in validation.findings} == {"error"}


# ---- diff ------------------------------------------------------------------------------------
def test_diff_reports_added_removed_and_changed_fields() -> None:
    before = snap(tags=[tag("1", "a", "img", p("url", "x")), tag("2", "b", "img")])
    after = snap(
        tags=[tag("1", "a", "img", p("url", "y"), fingerprint="new"), tag("3", "c", "img")]
    )
    result = D.compare(before, after)
    assert result["totals"] == {"added": 1, "removed": 1, "changed": 1}
    changed = result["by_kind"]["tag"]["changed"][0]
    assert changed["fields"] == {"parameter": {"before": {"url": "x"}, "after": {"url": "y"}}}
    assert D.compare(before, before)["identical"] is True


# ---- input models ----------------------------------------------------------------------------
def test_tag_fields_build_api_body_from_set_fields_only() -> None:
    fields = TagFields.model_validate(
        {
            "name": "T",
            "type": "gaawe",
            "parameters": [
                {"key": "eventName", "value": "x"},
                {"type": "list", "key": "l", "list": [{"value": 1}]},
            ],
            "firing_trigger_ids": [10],
            "consent_types": ["ad_storage"],
        }
    )
    body = fields.to_api()
    assert body["firingTriggerId"] == ["10"]
    assert body["parameter"][1] == {
        "type": "list",
        "key": "l",
        "list": [{"type": "template", "value": "1"}],
    }
    assert body["consentSettings"]["consentStatus"] == "notSet"
    assert TagFields.model_validate({"paused": True}).to_api() == {"paused": True}


def test_trigger_conditions() -> None:
    trig = TriggerFields.model_validate(
        {
            "name": "t",
            "type": "customEvent",
            "custom_event_filters": [
                {
                    "type": "equals",
                    "arg0": "{{_event}}",
                    "arg1": "buy",
                    "negate": True,
                    "ignore_case": True,
                }
            ],
        }
    ).to_api()
    keys = [x["key"] for x in trig["customEventFilter"][0]["parameter"]]
    assert keys == ["arg0", "arg1", "negate", "ignore_case"]


@pytest.mark.parametrize(
    "bad",
    [
        {"name": "x", "type": "bad type!"},
        {"name": "x", "typo": 1},
        {"firing_trigger_ids": [True]},
        {"parameters": [{"key": "a", "negate": True}]},
    ],
)
def test_strict_inputs(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        TagFields.model_validate(bad)


def test_parameter_and_condition_models() -> None:
    assert ParameterInput.model_validate({"value": True}).value == "true"
    with pytest.raises(ValidationError):
        ConditionInput.model_validate({"type": "like", "arg0": "a", "arg1": "b"})
