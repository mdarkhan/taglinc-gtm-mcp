"""Read GTM entities: parameter values, variable references and compact summaries.

GTM stores tag/trigger/variable settings as a recursive ``Parameter`` list
(``{"type": "template", "key": "tagId", "value": "G-ABC"}``; ``list`` and ``map``
nest further). These helpers turn that into plain Python values and short summaries,
so tool outputs stay small and audits don't depend on raw API shapes.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Iterator
from typing import Any, Final

VAR_REF_RE: Final = re.compile(r"\{\{([^{}]{1,256})\}\}")
MAX_TEXT: Final = 2000

TAG_TYPES: Final = {
    "googtag": "Google tag",
    "gaawe": "GA4 Event",
    "gaawc": "GA4 Configuration (legacy)",
    "ua": "Universal Analytics (retired)",
    "awct": "Google Ads Conversion Tracking",
    "sp": "Google Ads Remarketing",
    "gclidw": "Conversion Linker",
    "awcc": "Google Ads Calls from Website Conversion",
    "flc": "Floodlight Counter",
    "fls": "Floodlight Sales",
    "html": "Custom HTML",
    "img": "Custom Image",
}
VARIABLE_TYPES: Final = {
    "c": "Constant",
    "v": "Data Layer Variable",
    "jsm": "Custom JavaScript",
    "j": "JavaScript Variable",
    "u": "URL",
    "k": "1st-Party Cookie",
    "f": "HTTP Referrer",
    "e": "Custom Event",
    "d": "DOM Element",
    "aev": "Auto-Event Variable",
    "smm": "Lookup Table",
    "remm": "RegEx Table",
    "gas": "Google Analytics Settings (legacy)",
    "awec": "User-Provided Data",
    "gtes": "Google Tag: Event Settings",
    "gtcs": "Google Tag: Configuration Settings",
}
# High-risk types: they run arbitrary JavaScript on the user's website.
CODE_TAG_TYPES: Final = frozenset({"html"})
CODE_VARIABLE_TYPES: Final = frozenset({"jsm"})


def param_value(param: dict[str, Any]) -> Any:
    """One ``Parameter`` as a plain value (str for scalars, list, or dict for maps)."""
    ptype = param.get("type")
    if ptype == "list":
        return [param_value(p) for p in param.get("list") or []]
    if ptype == "map":
        return {str(p.get("key")): param_value(p) for p in param.get("map") or []}
    return param.get("value")


def params(entity: dict[str, Any]) -> dict[str, Any]:
    """Top-level parameters of an entity as ``{key: value}``."""
    return {
        str(p.get("key")): param_value(p)
        for p in entity.get("parameter") or []
        if p.get("key") is not None
    }


def param(entity: dict[str, Any], key: str) -> Any:
    return params(entity).get(key)


def text_param(entity: dict[str, Any], key: str) -> str | None:
    value = param(entity, key)
    return value if isinstance(value, str) and value.strip() else None


def strings(value: Any) -> Iterator[str]:
    """Every string inside a JSON-like value."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)


def references(entity: dict[str, Any]) -> set[str]:
    """Names of variables referenced as ``{{Name}}`` anywhere in the entity."""
    found: set[str] = set()
    for text in strings(entity):
        found.update(m.strip() for m in VAR_REF_RE.findall(text))
    return found


def type_label(kind: str, type_: str | None) -> str | None:
    if not type_:
        return None
    if type_.startswith("cvt_"):
        return "Custom template"
    if kind == "tag":
        return TAG_TYPES.get(type_)
    if kind == "variable":
        return VARIABLE_TYPES.get(type_)
    return type_


def template_types(template: dict[str, Any]) -> set[str]:
    """Tag/variable ``type`` values that refer to this custom template.

    Gallery templates are referenced as ``cvt_<galleryTemplateId>``; templates written in the
    container as ``cvt_<containerId>_<templateId>``.
    """
    types: set[str] = set()
    gallery = template.get("galleryReference") or {}
    if gallery.get("galleryTemplateId"):
        types.add(f"cvt_{gallery['galleryTemplateId']}")
    if template.get("templateId"):
        if template.get("containerId"):
            types.add(f"cvt_{template['containerId']}_{template['templateId']}")
        types.add(f"cvt_{template['templateId']}")
    return types


_ID_KEYS: Final = {
    "tag": "tagId",
    "trigger": "triggerId",
    "variable": "variableId",
    "folder": "folderId",
    "template": "templateId",
}


def entity_id(kind: str, entity: dict[str, Any]) -> str:
    key = _ID_KEYS.get(kind)
    if key is None:  # built-in variables have no ID; their type is unique
        return str(entity.get("type") or entity.get("name") or "")
    return str(entity.get(key) or "")


def ref(kind: str, entity: dict[str, Any]) -> dict[str, str]:
    return {"kind": kind, "id": entity_id(kind, entity), "name": str(entity.get("name") or "")}


def clip(value: Any, max_text: int = MAX_TEXT) -> Any:
    if isinstance(value, str) and len(value) > max_text:
        return value[:max_text] + f"… [{len(value) - max_text} more characters]"
    if isinstance(value, list):
        return [clip(v, max_text) for v in value]
    if isinstance(value, dict):
        return {k: clip(v, max_text) for k, v in value.items()}
    return value


def _common(kind: str, entity: dict[str, Any], max_text: int) -> dict[str, Any]:
    out: dict[str, Any] = {"id": entity_id(kind, entity)} if entity_id(kind, entity) else {}
    out |= {
        "name": entity.get("name"),
        "type": entity.get("type"),
        "type_label": type_label(kind, entity.get("type")),
    }
    if entity.get("parameter"):
        out["parameters"] = clip(params(entity), max_text)
    if entity.get("notes"):
        out["notes"] = clip(entity["notes"], max_text)
    if entity.get("parentFolderId"):
        out["folder_id"] = entity["parentFolderId"]
    if entity.get("fingerprint"):
        out["fingerprint"] = entity["fingerprint"]
    return out


def summarize_tag(tag: dict[str, Any], *, max_text: int = MAX_TEXT) -> dict[str, Any]:
    out = _common("tag", tag, max_text)
    out["paused"] = bool(tag.get("paused"))
    out["firing_trigger_ids"] = list(tag.get("firingTriggerId") or [])
    if tag.get("blockingTriggerId"):
        out["blocking_trigger_ids"] = list(tag["blockingTriggerId"])
    if tag.get("tagFiringOption"):
        out["firing_option"] = tag["tagFiringOption"]
    consent = tag.get("consentSettings") or {}
    out["consent_status"] = consent.get("consentStatus", "notSet")
    if consent.get("consentType"):
        out["consent_types"] = param_value(consent["consentType"])
    if tag.get("setupTag"):
        out["setup_tags"] = [t.get("tagName") for t in tag["setupTag"]]
    if tag.get("teardownTag"):
        out["teardown_tags"] = [t.get("tagName") for t in tag["teardownTag"]]
    return out


def conditions(items: Any) -> list[dict[str, Any]]:
    return [{"type": c.get("type"), **params(c)} for c in items or [] if isinstance(c, dict)]


def summarize_trigger(trigger: dict[str, Any], *, max_text: int = MAX_TEXT) -> dict[str, Any]:
    out = _common("trigger", trigger, max_text)
    for src, dst in (
        ("filter", "filters"),
        ("customEventFilter", "custom_event_filters"),
        ("autoEventFilter", "auto_event_filters"),
    ):
        if trigger.get(src):
            out[dst] = clip(conditions(trigger[src]), max_text)
    return out


def summarize(kind: str, entity: dict[str, Any], *, max_text: int = MAX_TEXT) -> dict[str, Any]:  # noqa: PLR0911 - one return per kind
    if kind == "tag":
        return summarize_tag(entity, max_text=max_text)
    if kind == "trigger":
        return summarize_trigger(entity, max_text=max_text)
    if kind == "variable":
        return _common("variable", entity, max_text)
    if kind == "template":
        return summarize_template(entity)
    if kind == "built_in_variable":
        return {"type": entity.get("type"), "name": entity.get("name")}
    if kind == "folder":
        return {"id": entity.get("folderId"), "name": entity.get("name")}
    out = {k: v for k, v in entity.items() if k not in {"path", "tagManagerUrl"}}
    if "templateData" in out:
        out["templateData"] = clip(out["templateData"], max_text)
    return out


def summarize_template(entity: dict[str, Any]) -> dict[str, Any]:
    """Name, gallery source and the type values tags use for it; the template code is omitted."""
    gallery = entity.get("galleryReference") or {}
    out: dict[str, Any] = {
        "id": entity.get("templateId"),
        "name": entity.get("name"),
        "used_as_types": sorted(template_types(entity)),
        "code_length": len(str(entity.get("templateData") or "")),
    }
    if gallery:
        out["gallery"] = {
            k: gallery.get(k)
            for k in ("host", "owner", "repository", "version", "galleryTemplateId")
            if gallery.get(k)
        }
    if entity.get("fingerprint"):
        out["fingerprint"] = entity.get("fingerprint")
    return out


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def names(entities: Iterable[dict[str, Any]]) -> set[str]:
    return {str(e.get("name")) for e in entities if e.get("name")}
