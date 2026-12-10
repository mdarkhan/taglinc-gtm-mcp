"""Container audits from API configuration (no browser, no live firing).

Each audit reads one :class:`Snapshot` and returns findings with the entities they are
about. Findings describe what the configuration says; they never claim what happens in
a visitor's browser. Values that come from non-constant variables can't be checked
from the API and are reported as unresolved instead of guessed.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Final, Literal

from taglinc_gtm_mcp.services import entities as E
from taglinc_gtm_mcp.services.snapshot import Snapshot

Severity = Literal["error", "warning", "info"]

# GTM's built-in triggers have fixed IDs in this range (All Pages is 2147479553).
BUILT_IN_TRIGGER_MIN: Final = 2147479000
BUILT_IN_TRIGGERS: Final = {
    "2147479553": "All Pages",
    "2147479572": "Consent Initialization - All Pages",
    "2147479573": "Initialization - All Pages",
}
GA4_ID_RE: Final = re.compile(r"^G-[A-Z0-9]{4,20}$")
ADS_ID_RE: Final = re.compile(r"^(?:AW-)?[0-9]{6,15}$")
PIXEL_INIT_RE: Final = re.compile(
    r"""fbq\(\s*['"]init['"]\s*,\s*['"]?([0-9]{6,20})""", re.IGNORECASE
)
PAGEVIEW_RE: Final = re.compile(r"""fbq\(\s*['"]track['"]\s*,\s*['"]PageView['"]""")
META_BASE_RE: Final = re.compile(r"connect\.facebook\.net/[^\s'\"]*fbevents\.js", re.IGNORECASE)
META_TEMPLATE_RE: Final = re.compile(r"facebook|meta pixel|meta conversions", re.IGNORECASE)
PIXEL_ID_RE: Final = re.compile(r"^[0-9]{6,20}$")
# Names GTM resolves itself in conditions (e.g. {{_event}} in custom event triggers).
IMPLICIT_VARIABLES: Final = frozenset({"_event", "_triggers", "_html_id"})
DATA_TAG_TYPES: Final = frozenset({"googtag", "gaawe", "gaawc", "ua", "awct", "sp", "html", "img"})

DISCLAIMER: Final = (
    "evidence_type=api_configuration: this audit reads the container's configuration "
    "through the Tag Manager API. It does not load your website or fire tags, so it can't "
    "confirm what actually happens in a browser (use GTM Preview / Tag Assistant for that)."
)


UNPUBLISHED_NOTE: Final = (
    "This audit read a published version. Unpublished workspace changes aren't included, so "
    "an item reported as unused may already be used by a draft tag. Run with "
    "source=workspace to include them."
)


@dataclass
class Finding:
    code: str
    severity: Severity
    message: str
    entities: list[dict[str, str]] = field(default_factory=list)
    evidence: dict[str, Any] = field(default_factory=dict)
    recommendation: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "entities": self.entities,
        }
        if self.evidence:
            out["evidence"] = self.evidence
        if self.recommendation:
            out["recommendation"] = self.recommendation
        return out


@dataclass
class AuditResult:
    audit: str
    findings: list[Finding] = field(default_factory=list)
    observed: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def add(self, *args: Any, **kwargs: Any) -> None:
        self.findings.append(Finding(*args, **kwargs))


def active(tags: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return [t for t in tags if not t.get("paused")]


def tags_of(snap: Snapshot, *types: str) -> list[dict[str, Any]]:
    return [t for t in snap.tags if t.get("type") in types]


def _tag_ref(tag: dict[str, Any]) -> dict[str, str]:
    return E.ref("tag", tag)


class Resolver:
    """Resolve ``{{Name}}`` to the value of a Constant variable, when it is one."""

    def __init__(self, snap: Snapshot) -> None:
        self.constants = {
            str(v.get("name")): E.text_param(v, "value")
            for v in snap.variables
            if v.get("type") == "c"
        }

    def resolve(self, value: str | None) -> tuple[str | None, bool]:
        """(value, resolved). Unresolvable variable references return (raw, False)."""
        if value is None:
            return None, True
        match = E.VAR_REF_RE.fullmatch(value.strip())
        if not match:
            return value.strip(), True
        const = self.constants.get(match.group(1).strip())
        if const is None:
            return value.strip(), False
        return const.strip(), True


# ---- GA4 -----------------------------------------------------------------------------
def audit_ga4(snap: Snapshot) -> AuditResult:  # noqa: PLR0912 - one block per check
    res = AuditResult("ga4")
    rv = Resolver(snap)
    configs = tags_of(snap, "googtag", "gaawc")
    events = tags_of(snap, "gaawe")
    config_ids: dict[str, list[dict[str, Any]]] = defaultdict(list)
    unresolved: list[dict[str, str]] = []

    for tag in configs:
        key = "tagId" if tag.get("type") == "googtag" else "measurementId"
        value, ok = rv.resolve(E.text_param(tag, key))
        if value is None:
            res.add(
                "GA4_CONFIG_NO_ID",
                "error",
                f"'{tag.get('name')}' has no tag ID.",
                [_tag_ref(tag)],
                recommendation="Set the Google tag ID (G-XXXXXXX).",
            )
        elif not ok:
            unresolved.append(_tag_ref(tag))
        elif GA4_ID_RE.fullmatch(value):
            config_ids[value].append(tag)
    if tags_of(snap, "gaawc"):
        res.add(
            "GA4_LEGACY_CONFIG_TAG",
            "info",
            "The container still uses the legacy 'GA4 Configuration' tag type.",
            [_tag_ref(t) for t in tags_of(snap, "gaawc")],
            recommendation="Google has replaced it with the Google tag; GTM migrates it "
            "automatically, but check the settings after migration.",
        )
    for gid, group in config_ids.items():
        live = active(group)
        if len(live) > 1:
            res.add(
                "GA4_DUPLICATE_GOOGLE_TAG",
                "warning",
                f"{len(live)} active Google tags load the same ID {gid}.",
                [_tag_ref(t) for t in live],
                {"firing_trigger_ids": {t.get("name"): t.get("firingTriggerId") for t in live}},
                "If their triggers overlap, page_view and other events can be counted twice. "
                "Keep one Google tag per ID.",
            )
    if len(config_ids) > 1:
        res.add(
            "GA4_MULTIPLE_MEASUREMENT_IDS",
            "info",
            f"Google tags use {len(config_ids)} different GA4 IDs.",
            evidence={"ids": sorted(config_ids)},
            recommendation="Fine if you send to several properties on purpose; otherwise "
            "check for an old or test ID.",
        )

    event_ids: set[str] = set()
    for tag in events:
        name = E.text_param(tag, "eventName")
        raw = E.text_param(tag, "measurementIdOverride") or E.text_param(tag, "measurementId")
        value, ok = rv.resolve(raw)
        if name is None:
            res.add(
                "GA4_EVENT_NO_NAME",
                "error",
                f"GA4 event tag '{tag.get('name')}' has no event name.",
                [_tag_ref(tag)],
            )
        if value is None:
            res.add(
                "GA4_EVENT_NO_ID",
                "error",
                f"GA4 event tag '{tag.get('name')}' has no measurement ID.",
                [_tag_ref(tag)],
            )
        elif not ok:
            unresolved.append(_tag_ref(tag))
        else:
            event_ids.add(value)
            if config_ids and value not in config_ids:
                res.add(
                    "GA4_EVENT_ID_WITHOUT_GOOGLE_TAG",
                    "warning",
                    f"'{tag.get('name')}' sends to {value}, but no Google tag in this "
                    "container loads that ID.",
                    [_tag_ref(tag)],
                    {"event_id": value, "google_tag_ids": sorted(config_ids)},
                    "Check the measurement ID, or add a Google tag for it.",
                )
    if events and not configs:
        res.add(
            "GA4_EVENTS_WITHOUT_GOOGLE_TAG",
            "warning",
            "There are GA4 event tags but no Google tag in this container.",
            [_tag_ref(t) for t in events],
            recommendation="Event tags can load gtag.js themselves, but container-wide "
            "settings (consent, cross-domain, user properties) normally live in a Google tag. "
            "Check this is intended.",
        )
    if tags_of(snap, "ua"):
        res.add(
            "GA4_UNIVERSAL_ANALYTICS_TAGS",
            "warning",
            "Universal Analytics tags are still present; Universal Analytics no longer "
            "processes data.",
            [_tag_ref(t) for t in tags_of(snap, "ua")],
            recommendation="Remove or pause them.",
        )
    if unresolved:
        res.add(
            "GA4_ID_FROM_VARIABLE",
            "info",
            "Some IDs come from variables that aren't constants, so they can't be checked "
            "from the configuration.",
            unresolved,
        )
    res.observed = {
        "google_tag_ids": sorted(config_ids),
        "event_tag_ids": sorted(event_ids),
        "google_tags": len(configs),
        "event_tags": len(events),
    }
    return res


# ---- Google Ads ------------------------------------------------------------------------
def audit_google_ads(snap: Snapshot) -> AuditResult:  # noqa: PLR0912 - one block per check
    res = AuditResult("google_ads")
    rv = Resolver(snap)
    conversions = tags_of(snap, "awct")
    linkers = tags_of(snap, "gclidw")
    seen: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    observed_ids: set[str] = set()
    enhanced: dict[str, Any] = {}

    for tag in conversions:
        cid, cid_ok = rv.resolve(E.text_param(tag, "conversionId"))
        label, label_ok = rv.resolve(E.text_param(tag, "conversionLabel"))
        missing = [n for n, v in (("conversion ID", cid), ("conversion label", label)) if not v]
        if missing:
            res.add(
                "ADS_CONVERSION_INCOMPLETE",
                "error",
                f"'{tag.get('name')}' has no {' or '.join(missing)}.",
                [_tag_ref(tag)],
            )
            continue
        if cid_ok and cid:
            observed_ids.add(cid)
        if cid_ok and label_ok and cid and label:
            seen[(cid, label)].append(tag)
        flags = {k: v for k, v in E.params(tag).items() if "nhanced" in k}
        if flags:
            enhanced[str(tag.get("name"))] = flags

    for (cid, label), group in seen.items():
        live = active(group)
        if len(live) > 1:
            res.add(
                "ADS_DUPLICATE_CONVERSION",
                "warning",
                f"{len(live)} active tags send the same conversion ({cid} / {label}).",
                [_tag_ref(t) for t in live],
                {"firing_trigger_ids": {t.get("name"): t.get("firingTriggerId") for t in live}},
                "If their triggers overlap, conversions can be counted twice.",
            )
    if active(conversions) and not active(linkers):
        res.add(
            "ADS_NO_CONVERSION_LINKER",
            "warning",
            "Google Ads conversion tags are present but there is no active Conversion Linker tag.",
            [_tag_ref(t) for t in active(conversions)],
            recommendation="Google recommends a Conversion Linker tag firing on all pages so "
            "ad click information is kept for conversion measurement.",
        )
    for tag in linkers:
        if tag.get("paused"):
            res.add(
                "ADS_CONVERSION_LINKER_PAUSED",
                "warning",
                f"Conversion Linker '{tag.get('name')}' is paused.",
                [_tag_ref(tag)],
            )
    for tag in tags_of(snap, "googtag"):
        value, ok = rv.resolve(E.text_param(tag, "tagId"))
        if ok and value and value.startswith("AW-"):
            observed_ids.add(value)
    res.observed = {
        "conversion_tags": len(conversions),
        "remarketing_tags": len(tags_of(snap, "sp")),
        "conversion_linker_tags": len(linkers),
        "conversion_ids": sorted(observed_ids),
        "enhanced_conversion_parameters": enhanced,
    }
    if conversions and not enhanced:
        res.notes.append(
            "No enhanced-conversion parameters were found on conversion tags. Enhanced "
            "conversions can also be set up in a Google tag or in Google Ads itself, which "
            "this audit can't see."
        )
    return res


# ---- Meta Pixel --------------------------------------------------------------------------
def _is_meta_template(template: dict[str, Any]) -> bool:
    gallery = template.get("galleryReference") or {}
    return bool(
        META_TEMPLATE_RE.search(str(template.get("name") or ""))
        or str(gallery.get("owner") or "").lower() in {"facebook", "facebookincubator", "meta"}
    )


def _meta_template_types(snap: Snapshot) -> set[str]:
    """Tag ``type`` values that point at a Meta/Facebook custom template."""
    types: set[str] = set()
    for template in snap.templates:
        if _is_meta_template(template):
            types |= E.template_types(template)
    return types


def audit_meta_pixel(snap: Snapshot) -> AuditResult:  # noqa: PLR0912 - one block per check
    res = AuditResult("meta_pixel")
    templates = _meta_template_types(snap)
    resolver = Resolver(snap)
    base_tags: dict[str, list[dict[str, Any]]] = defaultdict(list)
    pageview_tags: list[dict[str, Any]] = []
    template_tags: list[dict[str, Any]] = []
    pixel_ids: set[str] = set()

    for tag in snap.tags:
        if tag.get("type") == "html":
            html = E.text_param(tag, "html") or ""
            ids = set(PIXEL_INIT_RE.findall(html))
            if META_BASE_RE.search(html) or ids:
                for pid in ids or {"(unknown)"}:
                    base_tags[pid].append(tag)
                pixel_ids |= ids
            if PAGEVIEW_RE.search(html):
                pageview_tags.append(tag)
        elif str(tag.get("type", "")) in templates:
            template_tags.append(tag)
            for key, value in E.params(tag).items():
                if "pixel" in key.lower() and isinstance(value, str):
                    resolved, _ = resolver.resolve(value)
                    for part in re.split(r"[,\s]+", resolved or ""):
                        if PIXEL_ID_RE.fullmatch(part):
                            pixel_ids.add(part)

    for pid, group in base_tags.items():
        live = active(group)
        if len(live) > 1:
            res.add(
                "META_DUPLICATE_BASE_CODE",
                "warning",
                f"{len(live)} active Custom HTML tags load the Meta Pixel base code"
                + (f" for pixel {pid}." if pid != "(unknown)" else "."),
                [_tag_ref(t) for t in live],
                recommendation="Load the base code once; duplicate base code can double "
                "PageView and other events.",
            )
    live_pv = active(pageview_tags)
    if len(live_pv) > 1:
        res.add(
            "META_DUPLICATE_PAGEVIEW",
            "warning",
            f"PageView is tracked in {len(live_pv)} active Custom HTML tags.",
            [_tag_ref(t) for t in live_pv],
            {"firing_trigger_ids": {t.get("name"): t.get("firingTriggerId") for t in live_pv}},
            "If their triggers overlap, Meta can receive PageView twice.",
        )
    if len(pixel_ids) > 1:
        res.add(
            "META_MULTIPLE_PIXELS",
            "info",
            f"{len(pixel_ids)} different Meta pixel IDs are configured.",
            evidence={"pixel_ids": sorted(pixel_ids)},
        )
    if template_tags:
        res.add(
            "META_TEMPLATE_TAGS",
            "info",
            f"{len(template_tags)} tags use a Meta/Facebook custom template; their behaviour "
            "depends on the template's own code.",
            [_tag_ref(t) for t in template_tags],
        )
    if not base_tags and not template_tags:
        res.notes.append("No Meta Pixel code or Meta template tags were found.")
    res.notes.append(
        "Meta's Conversions API (server-side) isn't visible in a web container's configuration."
    )
    res.observed = {
        "pixel_ids": sorted(pixel_ids),
        "base_code_tags": sum(len(g) for g in base_tags.values()),
        "pageview_tags": len(pageview_tags),
        "template_tags": len(template_tags),
    }
    return res


# ---- Duplicates ---------------------------------------------------------------------------
def _dupes(
    items: list[dict[str, Any]], key: Callable[[dict[str, Any]], Any]
) -> list[list[dict[str, Any]]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in items:
        groups[E.canonical(key(item))].append(item)
    return [g for g in groups.values() if len(g) > 1]


def detect_duplicates(snap: Snapshot) -> AuditResult:
    res = AuditResult("duplicates")
    tag_groups = _dupes(
        active(snap.tags),
        lambda t: [t.get("type"), E.params(t), sorted(t.get("firingTriggerId") or [])],
    )
    for group in tag_groups:
        res.add(
            "DUPLICATE_TAGS",
            "warning",
            f"{len(group)} active tags have the same type, settings and triggers.",
            [_tag_ref(t) for t in group],
            recommendation="They fire together and send the same data twice. Keep one.",
        )
    trig_groups = _dupes(
        snap.triggers,
        lambda t: [
            t.get("type"),
            E.params(t),
            E.conditions(t.get("filter")),
            E.conditions(t.get("customEventFilter")),
            E.conditions(t.get("autoEventFilter")),
        ],
    )
    for group in trig_groups:
        res.add(
            "DUPLICATE_TRIGGERS",
            "info",
            f"{len(group)} triggers have identical conditions.",
            [E.ref("trigger", t) for t in group],
            recommendation="Merging them makes the container easier to maintain.",
        )
    var_groups = _dupes(snap.variables, lambda v: [v.get("type"), E.params(v)])
    for group in var_groups:
        res.add(
            "DUPLICATE_VARIABLES",
            "info",
            f"{len(group)} variables have the same type and settings.",
            [E.ref("variable", v) for v in group],
        )
    res.observed = {
        "duplicate_tag_groups": len(tag_groups),
        "duplicate_trigger_groups": len(trig_groups),
        "duplicate_variable_groups": len(var_groups),
    }
    return res


# ---- Missing / unused / broken references -----------------------------------------------
def _is_builtin_trigger(trigger_id: str) -> bool:
    return trigger_id.isdigit() and int(trigger_id) >= BUILT_IN_TRIGGER_MIN


def _used_trigger_ids(snap: Snapshot) -> set[str]:
    used: set[str] = set()
    for tag in snap.tags:
        used.update(str(x) for x in tag.get("firingTriggerId") or [])
        used.update(str(x) for x in tag.get("blockingTriggerId") or [])
    for var in snap.variables:
        used.update(str(x) for x in var.get("enablingTriggerId") or [])
        used.update(str(x) for x in var.get("disablingTriggerId") or [])
    for trig in snap.triggers:  # trigger groups reference other triggers
        if trig.get("type") == "triggerGroup":
            for value in E.strings(E.params(trig)):
                used.add(value)
    return used


def detect_missing(snap: Snapshot) -> AuditResult:  # noqa: PLR0912 - one block per check
    res = AuditResult("missing")
    trigger_ids = {E.entity_id("trigger", t) for t in snap.triggers}
    tag_names = E.names(snap.tags)
    var_names = E.names(snap.variables)
    builtin_names = E.names(snap.built_in_variables)
    setup_names = {
        str(s.get("tagName"))
        for t in snap.tags
        for s in (t.get("setupTag") or []) + (t.get("teardownTag") or [])
    }

    for tag in snap.tags:
        firing = [str(x) for x in tag.get("firingTriggerId") or []]
        if not firing:
            if str(tag.get("name")) in setup_names:
                continue  # fires as another tag's setup/teardown tag
            res.add(
                "TAG_WITHOUT_TRIGGER",
                "error" if not tag.get("paused") else "info",
                f"Tag '{tag.get('name')}' has no firing trigger, so it never fires.",
                [_tag_ref(tag)],
                recommendation="Add a firing trigger, or remove the tag.",
            )
        for tid in firing + [str(x) for x in tag.get("blockingTriggerId") or []]:
            if tid not in trigger_ids and not _is_builtin_trigger(tid):
                res.add(
                    "TAG_MISSING_TRIGGER",
                    "error",
                    f"Tag '{tag.get('name')}' references trigger {tid}, which doesn't exist.",
                    [_tag_ref(tag)],
                )
        for item in (tag.get("setupTag") or []) + (tag.get("teardownTag") or []):
            if item.get("tagName") not in tag_names:
                res.add(
                    "TAG_MISSING_SEQUENCED_TAG",
                    "error",
                    f"Tag '{tag.get('name')}' sequences tag '{item.get('tagName')}', which "
                    "doesn't exist.",
                    [_tag_ref(tag)],
                )
        if tag.get("paused"):
            res.add(
                "TAG_PAUSED",
                "info",
                f"Tag '{tag.get('name')}' is paused.",
                [_tag_ref(tag)],
            )

    used = _used_trigger_ids(snap)
    for trig in snap.triggers:
        if E.entity_id("trigger", trig) not in used:
            res.add(
                "TRIGGER_UNUSED",
                "warning",
                f"Trigger '{trig.get('name')}' isn't used by any tag, variable or trigger group.",
                [E.ref("trigger", trig)],
                recommendation="Remove it if it's no longer needed.",
            )

    referenced: dict[str, list[dict[str, str]]] = defaultdict(list)
    for kind, items in (
        ("tag", snap.tags),
        ("trigger", snap.triggers),
        ("variable", snap.variables),
    ):
        for item in items:
            for name in E.references(item):
                referenced[name].append(E.ref(kind, item))
    for var in snap.variables:
        name = str(var.get("name"))
        users = [r for r in referenced.get(name, []) if r["id"] != E.entity_id("variable", var)]
        if not users:
            res.add(
                "VARIABLE_UNUSED",
                "info",
                f"Variable '{name}' isn't referenced anywhere.",
                [E.ref("variable", var)],
            )
    if snap.built_in_variables or snap.source != "workspace":
        for name, users in sorted(referenced.items()):
            if name not in var_names | builtin_names | IMPLICIT_VARIABLES:
                res.add(
                    "VARIABLE_UNDEFINED",
                    "error",
                    f"'{{{{{name}}}}}' is used but no variable or enabled built-in variable "
                    "has that name.",
                    users,
                    recommendation="Create the variable, enable the built-in variable, or fix "
                    "the name.",
                )

    res.observed = {
        "tags": len(snap.tags),
        "paused_tags": sum(1 for t in snap.tags if t.get("paused")),
        "triggers": len(snap.triggers),
        "variables": len(snap.variables),
    }
    return res


# ---- Consent ------------------------------------------------------------------------------
def consent_audit(snap: Snapshot) -> AuditResult:
    res = AuditResult("consent")
    counts: dict[str, int] = defaultdict(int)
    not_set: list[dict[str, str]] = []
    for tag in snap.tags:
        settings = tag.get("consentSettings") or {}
        status = str(settings.get("consentStatus") or "notSet")
        counts[status] += 1
        if status == "needed" and not settings.get("consentType"):
            res.add(
                "CONSENT_NEEDED_WITHOUT_TYPES",
                "warning",
                f"Tag '{tag.get('name')}' requires additional consent but lists no consent types.",
                [_tag_ref(tag)],
            )
        is_data = tag.get("type") in DATA_TAG_TYPES or str(tag.get("type", "")).startswith("cvt_")
        if status == "notSet" and is_data and not tag.get("paused"):
            not_set.append(_tag_ref(tag))
    if not_set:
        res.add(
            "CONSENT_NOT_CONFIGURED",
            "info",
            f"{len(not_set)} active tags that can send data have no additional consent settings.",
            not_set,
            recommendation="Google tags apply Consent Mode checks by themselves; Custom HTML "
            "and third-party template tags don't. Review whether each needs 'Require "
            "additional consent'.",
        )
    consent_init = [
        _tag_ref(t) for t in snap.tags if "2147479572" in (t.get("firingTriggerId") or [])
    ]
    res.observed = {
        "consent_status_counts": dict(counts),
        "consent_initialization_tags": consent_init,
    }
    if not consent_init:
        res.notes.append(
            "No tag fires on 'Consent Initialization - All Pages'. If you use a consent "
            "management platform, its default-consent tag usually fires there."
        )
    return res


# ---- Combined ------------------------------------------------------------------------------
AUDITS: Final[dict[str, Callable[[Snapshot], AuditResult]]] = {
    "ga4": audit_ga4,
    "google_ads": audit_google_ads,
    "meta_pixel": audit_meta_pixel,
    "duplicates": detect_duplicates,
    "missing": detect_missing,
    "consent": consent_audit,
}


def run(snap: Snapshot, names: Iterable[str]) -> list[AuditResult]:
    return [AUDITS[name](snap) for name in names]


def validate(snap: Snapshot) -> AuditResult:
    """Only error-level findings from every audit: what's broken, not what's untidy."""
    res = AuditResult("validate")
    for result in run(snap, AUDITS):
        res.findings.extend(f for f in result.findings if f.severity == "error")
    res.observed = {"valid": not res.findings, "checks_run": sorted(AUDITS)}
    return res
