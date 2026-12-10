"""Structured difference between two snapshots (versions or a workspace)."""

from __future__ import annotations

from typing import Any, Final

from taglinc_gtm_mcp.services import entities as E
from taglinc_gtm_mcp.services.snapshot import Snapshot

# Bookkeeping fields that change without the configuration changing.
IGNORED_FIELDS: Final = frozenset(
    {"fingerprint", "path", "tagManagerUrl", "workspaceId", "accountId", "containerId"}
)
MAX_VALUE_CHARS: Final = 500


def _comparable(entity: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in entity.items() if k not in IGNORED_FIELDS}


def _show(value: Any) -> Any:
    if isinstance(value, list) and value and isinstance(value[0], dict) and "key" in value[0]:
        value = {str(p.get("key")): E.param_value(p) for p in value}
    return E.clip(value, MAX_VALUE_CHARS)


def diff_kind(
    kind: str, before: list[dict[str, Any]], after: list[dict[str, Any]]
) -> dict[str, Any]:
    old = {E.entity_id(kind, e): e for e in before}
    new = {E.entity_id(kind, e): e for e in after}
    added = [E.ref(kind, new[i]) for i in sorted(new.keys() - old.keys())]
    removed = [E.ref(kind, old[i]) for i in sorted(old.keys() - new.keys())]
    changed: list[dict[str, Any]] = []
    for item_id in sorted(old.keys() & new.keys()):
        a, b = _comparable(old[item_id]), _comparable(new[item_id])
        if E.canonical(a) == E.canonical(b):
            continue
        fields = sorted(
            k for k in a.keys() | b.keys() if E.canonical(a.get(k)) != E.canonical(b.get(k))
        )
        changed.append(
            {
                **E.ref(kind, new[item_id]),
                "fields": {
                    f: {"before": _show(a.get(f)), "after": _show(b.get(f))} for f in fields
                },
            }
        )
    return {"added": added, "removed": removed, "changed": changed}


def compare(before: Snapshot, after: Snapshot) -> dict[str, Any]:
    kinds: dict[str, Any] = {}
    totals = {"added": 0, "removed": 0, "changed": 0}
    old_by, new_by = before.by_kind(), after.by_kind()
    for kind in old_by:
        result = diff_kind(kind, old_by[kind], new_by[kind])
        if any(result.values()):
            kinds[kind] = result
        for key in totals:
            totals[key] += len(result[key])
    return {"totals": totals, "by_kind": kinds, "identical": not any(totals.values())}
