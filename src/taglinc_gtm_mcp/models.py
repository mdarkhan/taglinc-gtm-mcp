"""Tool input and output models.

Inputs are strict: unknown keys are rejected instead of silently ignored, because a
misspelled setting in a tag definition would otherwise be dropped without warning.
Outputs say where every value came from (``source``, ``snapshot``) and audits carry
``evidence_type="api_configuration"``.
"""

from __future__ import annotations

import re
from typing import Annotated, Any, Final, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator

STRICT: Final = ConfigDict(extra="forbid", populate_by_name=True)
_TYPE_RE: Final = re.compile(r"^[A-Za-z0-9_]{1,128}$")
MAX_NAME: Final = 256
MAX_VALUE: Final = 100_000  # Custom HTML can be long; the API enforces its own limits.


def _id_as_text(value: Any) -> Any:
    """Agents often send numeric IDs as JSON numbers; accept them, reject booleans."""
    if isinstance(value, bool):
        raise ValueError("IDs are numbers or numeric strings, not true/false.")
    if isinstance(value, int):
        return str(value)
    return value


NumericId = Annotated[
    str,
    BeforeValidator(_id_as_text),
    Field(pattern=r"^[0-9]{1,20}$", description="Numeric ID, e.g. 12."),
]

ParamType = Literal[
    "template", "integer", "boolean", "list", "map", "triggerReference", "tagReference"
]
ConditionType = Literal[
    "equals",
    "contains",
    "startsWith",
    "endsWith",
    "matchRegex",
    "greater",
    "greaterOrEquals",
    "less",
    "lessOrEquals",
    "cssSelector",
    "urlMatches",
]
TriggerType = Literal[
    "pageview",
    "domReady",
    "windowLoaded",
    "customEvent",
    "triggerGroup",
    "init",
    "consentInit",
    "serverPageview",
    "always",
    "formSubmission",
    "click",
    "linkClick",
    "jsError",
    "historyChange",
    "timer",
    "youTubeVideo",
    "scrollDepth",
    "elementVisibility",
    "ampClick",
    "ampTimer",
    "ampScroll",
    "ampVisibility",
]
FiringOption = Literal["unlimited", "oncePerEvent", "oncePerLoad"]
ConsentStatus = Literal["notSet", "notNeeded", "needed"]


class ParameterInput(BaseModel):
    """One GTM parameter. Scalars use ``value``; lists use ``list``; maps use ``map``."""

    model_config = STRICT

    type: ParamType = "template"
    key: str | None = Field(default=None, max_length=MAX_NAME)
    value: str | None = Field(default=None, max_length=MAX_VALUE)
    items: list[ParameterInput] | None = Field(default=None, alias="list", max_length=500)
    entries: list[ParameterInput] | None = Field(default=None, alias="map", max_length=500)

    @field_validator("value", mode="before")
    @classmethod
    def _scalar_text(cls, value: Any) -> Any:
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, int | float):
            return str(value)
        return value

    def to_api(self) -> dict[str, Any]:
        out: dict[str, Any] = {"type": self.type}
        if self.key is not None:
            out["key"] = self.key
        if self.value is not None:
            out["value"] = self.value
        if self.items is not None:
            out["list"] = [p.to_api() for p in self.items]
        if self.entries is not None:
            out["map"] = [p.to_api() for p in self.entries]
        return out


class ConditionInput(BaseModel):
    """A trigger condition, e.g. type=contains, arg0={{Page URL}}, arg1=/checkout."""

    model_config = STRICT

    type: ConditionType
    arg0: str = Field(max_length=MAX_NAME, description="Usually a variable, e.g. {{Page URL}}.")
    arg1: str = Field(max_length=4096, description="The value to compare with.")
    negate: bool = Field(default=False, description="True for 'does not …'.")
    ignore_case: bool = Field(default=False, description="Case-insensitive match.")

    def to_api(self) -> dict[str, Any]:
        params: list[dict[str, Any]] = [
            {"type": "template", "key": "arg0", "value": self.arg0},
            {"type": "template", "key": "arg1", "value": self.arg1},
        ]
        if self.negate:
            params.append({"type": "boolean", "key": "negate", "value": "true"})
        if self.ignore_case:
            params.append({"type": "boolean", "key": "ignore_case", "value": "true"})
        return {"type": self.type, "parameter": params}


def check_type_code(value: str | None) -> str | None:
    if value is not None and not _TYPE_RE.fullmatch(value):
        raise ValueError("type must be a GTM type code such as gaawe, html, awct, v or c.")
    return value


class _EntityFields(BaseModel):
    model_config = STRICT

    name: str | None = Field(default=None, min_length=1, max_length=MAX_NAME)
    parameters: list[ParameterInput] | None = Field(default=None, max_length=500)
    notes: str | None = Field(default=None, max_length=4096)
    folder_id: NumericId | None = None

    def _base(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        fields = self.model_fields_set
        if "name" in fields:
            out["name"] = self.name
        if "parameters" in fields:
            out["parameter"] = [p.to_api() for p in self.parameters or []]
        if "notes" in fields:
            out["notes"] = self.notes or ""
        if "folder_id" in fields:
            out["parentFolderId"] = self.folder_id
        return out


class TagFields(_EntityFields):
    """Tag settings. On update, only the fields you pass are changed."""

    type: str | None = Field(
        default=None,
        description="GTM tag type code: googtag (Google tag), gaawe (GA4 event), awct "
        "(Google Ads conversion), gclidw (Conversion Linker), html (Custom HTML), …",
    )
    firing_trigger_ids: list[NumericId] | None = Field(default=None, max_length=100)
    blocking_trigger_ids: list[NumericId] | None = Field(default=None, max_length=100)
    paused: bool | None = None
    firing_option: FiringOption | None = None
    consent_status: ConsentStatus | None = None
    consent_types: list[str] | None = Field(
        default=None, max_length=20, description="e.g. ad_storage, analytics_storage."
    )

    @field_validator("type")
    @classmethod
    def _type_code(cls, value: str | None) -> str | None:
        return check_type_code(value)

    def to_api(self) -> dict[str, Any]:
        out = self._base()
        fields = self.model_fields_set
        if "type" in fields:
            out["type"] = self.type
        if "firing_trigger_ids" in fields:
            out["firingTriggerId"] = list(self.firing_trigger_ids or [])
        if "blocking_trigger_ids" in fields:
            out["blockingTriggerId"] = list(self.blocking_trigger_ids or [])
        if "paused" in fields:
            out["paused"] = bool(self.paused)
        if "firing_option" in fields:
            out["tagFiringOption"] = self.firing_option
        if "consent_status" in fields or "consent_types" in fields:
            consent: dict[str, Any] = {"consentStatus": self.consent_status or "notSet"}
            if self.consent_types:
                consent["consentType"] = {
                    "type": "list",
                    "list": [{"type": "template", "value": c} for c in self.consent_types],
                }
            out["consentSettings"] = consent
        return out


class TriggerFields(_EntityFields):
    """Trigger settings. On update, only the fields you pass are changed."""

    type: TriggerType | None = None
    filters: list[ConditionInput] | None = Field(
        default=None, max_length=50, description="Conditions that must all match."
    )
    custom_event_filters: list[ConditionInput] | None = Field(
        default=None, max_length=50, description="For customEvent triggers: event match."
    )
    auto_event_filters: list[ConditionInput] | None = Field(default=None, max_length=50)

    def to_api(self) -> dict[str, Any]:
        out = self._base()
        fields = self.model_fields_set
        if "type" in fields:
            out["type"] = self.type
        for name, key in (
            ("filters", "filter"),
            ("custom_event_filters", "customEventFilter"),
            ("auto_event_filters", "autoEventFilter"),
        ):
            if name in fields:
                out[key] = [c.to_api() for c in getattr(self, name) or []]
        return out


class VariableFields(_EntityFields):
    """Variable settings. On update, only the fields you pass are changed."""

    type: str | None = Field(
        default=None,
        description="GTM variable type code: c (Constant), v (Data Layer), u (URL), "
        "k (1st-party cookie), jsm (Custom JavaScript), …",
    )

    @field_validator("type")
    @classmethod
    def _type_code(cls, value: str | None) -> str | None:
        return check_type_code(value)

    def to_api(self) -> dict[str, Any]:
        out = self._base()
        if "type" in self.model_fields_set:
            out["type"] = self.type
        return out


# ---- outputs ------------------------------------------------------------------------------
Source = Literal["gtm"]


class ListOutput(BaseModel):
    source: Source = "gtm"
    items: list[dict[str, Any]]
    count: int
    next_page_token: str | None = None
    notes: list[str] = Field(default_factory=list)


class EntityOutput(BaseModel):
    source: Source = "gtm"
    kind: str
    path: str
    item: dict[str, Any] = Field(description="Compact summary of the item's settings.")
    raw: dict[str, Any] | None = Field(
        default=None, description="Full API resource, only when include_raw=true."
    )
    notes: list[str] = Field(default_factory=list)


class ChangeItem(BaseModel):
    kind: str
    id: str
    name: str
    change: str = Field(description="added, updated or deleted, as reported by GTM.")


class WorkspaceStatusOutput(BaseModel):
    source: Source = "gtm"
    workspace: str
    changes: list[ChangeItem]
    conflicts: list[dict[str, Any]]
    counts: dict[str, int]


class EntityRef(BaseModel):
    kind: str
    id: str
    name: str


class FindingOut(BaseModel):
    code: str
    severity: Literal["error", "warning", "info"]
    message: str
    entities: list[EntityRef] = Field(default_factory=list)
    evidence: dict[str, Any] = Field(default_factory=dict)
    recommendation: str | None = None


class AuditSection(BaseModel):
    audit: str
    summary: dict[str, int]
    findings: list[FindingOut]
    observed: dict[str, Any] = Field(
        default_factory=dict, description="Values read from the configuration."
    )
    notes: list[str] = Field(default_factory=list)


class AuditOutput(BaseModel):
    source: Source = "gtm"
    evidence_type: Literal["api_configuration"] = "api_configuration"
    container: str
    snapshot: dict[str, Any] = Field(description="Which version or workspace was audited.")
    summary: dict[str, int] = Field(description="Number of findings per severity.")
    audits: list[AuditSection]
    notes: list[str] = Field(default_factory=list)


class CompareOutput(BaseModel):
    source: Source = "gtm"
    container: str
    before: dict[str, Any]
    after: dict[str, Any]
    identical: bool
    totals: dict[str, int]
    by_kind: dict[str, Any] = Field(
        description="Per entity kind: added, removed and changed items (changed fields "
        "with before/after values)."
    )


class WriteOutput(BaseModel):
    """Result of a write tool: a preview to confirm, an applied change, or no change."""

    source: Source = "gtm"
    status: Literal["preview", "applied", "no_change"]
    action: str
    target: str
    changes: dict[str, Any] = Field(description="What will change / changed (before/after).")
    warnings: list[str] = Field(default_factory=list)
    irreversible: bool = False
    requires_acknowledgement: bool = Field(
        default=False, description="Apply only with acknowledge_risk=true."
    )
    confirmation_token: str | None = Field(
        default=None, description="Pass back unchanged, with identical parameters, to apply."
    )
    expires_at: str | None = None
    next_step: str | None = None
    result: dict[str, Any] | None = None
    audit_id: str | None = None
    human_confirmation: Literal["elicitation", "dialog", "agent_only"] | None = Field(
        default=None,
        description="How a person approved an applied change: the client's form "
        "(elicitation), TagLinc's native dialog, or agent_only (approval by the agent alone, "
        "chosen by the user with TAGLINC_GTM_WRITE_APPROVAL=agent).",
    )
