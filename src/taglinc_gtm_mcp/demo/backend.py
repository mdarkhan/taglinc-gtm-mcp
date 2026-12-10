"""Offline demo: an in-memory fake of the Tag Manager API v2, served via httpx.

``GtmClient`` talks to it through ``httpx.MockTransport``, so demo mode and tests run
the exact same client, tools and audits as real use, with no Google account. The demo
container contains deliberate problems (duplicate Google tag, missing Conversion
Linker, duplicate Meta base code, a tag without a trigger, an undefined variable, …)
so every audit has something to find.
"""

from __future__ import annotations

import copy
import itertools
import json
import re
from typing import Any, Final

import httpx

DEMO_ACCOUNT_ID: Final = "6000000001"
DEMO_CONTAINER_ID: Final = "7000000001"
DEMO_PUBLIC_ID: Final = "GTM-DEMO123"
DEMO_CONTAINER: Final = f"accounts/{DEMO_ACCOUNT_ID}/containers/{DEMO_CONTAINER_ID}"
DEMO_NOTE: Final = "Demo data: a synthetic GTM container, not a real Google account."
ALL_PAGES: Final = "2147479553"

# collection -> (API key in versions/workspaces, ID field)
KINDS: Final[dict[str, tuple[str, str | None]]] = {
    "tags": ("tag", "tagId"),
    "triggers": ("trigger", "triggerId"),
    "variables": ("variable", "variableId"),
    "built_in_variables": ("builtInVariable", None),
    "folders": ("folder", "folderId"),
    "templates": ("customTemplate", "templateId"),
}
_LIST_KEY: Final = {"templates": "template"}
_PREFIX: Final = "/tagmanager/v2/"
_ENTITY_RE: Final = re.compile(
    r"/(tags|triggers|variables|built_in_variables|folders|templates)(?:/([0-9]+))?"
)


def _p(key: str, value: str, type_: str = "template") -> dict[str, Any]:
    return {"type": type_, "key": key, "value": value}


def _event_filter(event: str) -> list[dict[str, Any]]:
    return [{"type": "equals", "parameter": [_p("arg0", "{{_event}}"), _p("arg1", event)]}]


META_BASE: Final = (
    "<script>\n!function(f,b,e,v,n,t,s){if(f.fbq)return;n=f.fbq=function(){};"
    "t=b.createElement(e);t.async=!0;t.src=v;s=b.getElementsByTagName(e)[0];"
    "s.parentNode.insertBefore(t,s)}(window, document,'script',"
    "'https://connect.facebook.net/en_US/fbevents.js');\n"
    "fbq('init', '1234567890123');\nfbq('track', 'PageView');\n</script>"
)


def _tags() -> list[dict[str, Any]]:
    purchase_params = {
        "type": "list",
        "key": "eventSettingsTable",
        "list": [
            {
                "type": "map",
                "map": [
                    _p("parameter", "transaction_id"),
                    _p("parameterValue", "{{DLV - transaction_id}}"),
                ],
            },
            {
                "type": "map",
                "map": [_p("parameter", "value"), _p("parameterValue", "{{DLV - value}}")],
            },
        ],
    }
    return [
        {
            "tagId": "1",
            "name": "Google tag - GA4",
            "type": "googtag",
            "parameter": [_p("tagId", "{{GA4 Measurement ID}}")],
            "firingTriggerId": [ALL_PAGES],
            "tagFiringOption": "oncePerEvent",
        },
        {
            "tagId": "2",
            "name": "Google tag (old copy)",
            "type": "googtag",
            "parameter": [_p("tagId", "G-DEMO12345")],
            "firingTriggerId": [ALL_PAGES],
        },
        {
            "tagId": "3",
            "name": "GA4 - purchase",
            "type": "gaawe",
            "parameter": [
                _p("eventName", "purchase"),
                _p("measurementIdOverride", "{{GA4 Measurement ID}}"),
                purchase_params,
            ],
            "firingTriggerId": ["10"],
        },
        {
            "tagId": "4",
            "name": "GA4 - sign_up",
            "type": "gaawe",
            "parameter": [_p("eventName", "sign_up"), _p("measurementIdOverride", "G-OTHER999")],
        },
        {
            "tagId": "5",
            "name": "Google Ads - Purchase conversion",
            "type": "awct",
            "parameter": [
                _p("conversionId", "{{Google Ads Conversion ID}}"),
                _p("conversionLabel", "AbC-dEf_123"),
                _p("conversionValue", "{{DLV - value}}"),
            ],
            "firingTriggerId": ["10"],
        },
        {
            "tagId": "6",
            "name": "Meta Pixel - Base",
            "type": "html",
            "parameter": [_p("html", META_BASE)],
            "firingTriggerId": [ALL_PAGES],
        },
        {
            "tagId": "7",
            "name": "Meta Pixel - Base (agency)",
            "type": "html",
            "parameter": [_p("html", META_BASE)],
            "firingTriggerId": [ALL_PAGES],
        },
        {
            "tagId": "8",
            "name": "UA - Pageview",
            "type": "ua",
            "parameter": [_p("trackingId", "UA-000000-1")],
            "firingTriggerId": [ALL_PAGES],
            "paused": True,
        },
        {
            "tagId": "9",
            "name": "Heatmap script",
            "type": "html",
            "parameter": [_p("html", "<script>window.heatmapId = '{{Heatmap Site ID}}';</script>")],
            "firingTriggerId": [ALL_PAGES],
        },
    ]


def _triggers() -> list[dict[str, Any]]:
    return [
        {
            "triggerId": "10",
            "name": "CE - purchase",
            "type": "customEvent",
            "customEventFilter": _event_filter("purchase"),
        },
        {
            "triggerId": "11",
            "name": "CE - add_to_cart",
            "type": "customEvent",
            "customEventFilter": _event_filter("add_to_cart"),
        },
        {
            "triggerId": "12",
            "name": "Click - Old banner",
            "type": "linkClick",
            "filter": [
                {
                    "type": "contains",
                    "parameter": [_p("arg0", "{{Click URL}}"), _p("arg1", "/sale")],
                }
            ],
        },
        {
            "triggerId": "13",
            "name": "CE - purchase (copy)",
            "type": "customEvent",
            "customEventFilter": _event_filter("purchase"),
        },
    ]


def _variables() -> list[dict[str, Any]]:
    return [
        {
            "variableId": "20",
            "name": "GA4 Measurement ID",
            "type": "c",
            "parameter": [_p("value", "G-DEMO12345")],
        },
        {
            "variableId": "21",
            "name": "DLV - transaction_id",
            "type": "v",
            "parameter": [_p("name", "transaction_id"), _p("dataLayerVersion", "2", "integer")],
        },
        {
            "variableId": "22",
            "name": "DLV - value",
            "type": "v",
            "parameter": [_p("name", "value"), _p("dataLayerVersion", "2", "integer")],
        },
        {
            "variableId": "23",
            "name": "Old cookie",
            "type": "k",
            "parameter": [_p("name", "old_cookie")],
        },
        {
            "variableId": "24",
            "name": "Google Ads Conversion ID",
            "type": "c",
            "parameter": [_p("value", "123456789")],
        },
    ]


def _builtins() -> list[dict[str, Any]]:
    return [
        {"name": n, "type": t}
        for n, t in (
            ("Page URL", "pageUrl"),
            ("Page Path", "pagePath"),
            ("Event", "event"),
            ("Click URL", "clickUrl"),
        )
    ]


class FakeGtmServer:
    """Stateful fake. ``handle`` is an ``httpx.MockTransport`` handler."""

    def __init__(self) -> None:
        self._ids = itertools.count(100)
        self._fp = itertools.count(1_700_000_000_000)
        self.requests: list[tuple[str, str]] = []
        self.account = {
            "accountId": DEMO_ACCOUNT_ID,
            "name": "Demo Account",
            "path": f"accounts/{DEMO_ACCOUNT_ID}",
        }
        self.container = {
            "accountId": DEMO_ACCOUNT_ID,
            "containerId": DEMO_CONTAINER_ID,
            "name": "Demo Store (web)",
            "publicId": DEMO_PUBLIC_ID,
            "usageContext": ["web"],
            "domainName": ["shop.example.com"],
            "path": DEMO_CONTAINER,
        }
        base: dict[str, list[dict[str, Any]]] = {
            "tag": _tags(),
            "trigger": _triggers(),
            "variable": _variables(),
            "builtInVariable": _builtins(),
            "folder": [],
            "customTemplate": [],
        }
        older = copy.deepcopy(base)
        older["tag"] = [t for t in older["tag"] if t["tagId"] not in ("7", "9")]
        self.versions: dict[str, dict[str, Any]] = {}
        self._add_version("11", "Launch setup", older)
        self._add_version("12", "Meta pixel and heatmap", base)
        self.live_id = "12"
        self.workspaces: dict[str, dict[str, Any]] = {}
        ws = self._new_workspace("3", "Default Workspace", "12")
        added = {
            "tagId": "30",
            "name": "GA4 - add_to_cart",
            "type": "gaawe",
            "parameter": [
                _p("eventName", "add_to_cart"),
                _p("measurementIdOverride", "{{GA4 Measurement ID}}"),
            ],
            "firingTriggerId": ["11"],
        }
        ws["tag"].append(self._stamp(added, "tags", "3"))

    # ---- state helpers ------------------------------------------------------------------
    def _fingerprint(self) -> str:
        return str(next(self._fp))

    def _stamp(self, entity: dict[str, Any], kind: str, ws_id: str | None) -> dict[str, Any]:
        entity.setdefault("accountId", DEMO_ACCOUNT_ID)
        entity.setdefault("containerId", DEMO_CONTAINER_ID)
        id_key = KINDS[kind][1]
        parent = f"{DEMO_CONTAINER}/workspaces/{ws_id}" if ws_id else DEMO_CONTAINER
        if ws_id:
            entity["workspaceId"] = ws_id
        entity["path"] = f"{parent}/{kind}/{entity[id_key]}" if id_key else f"{parent}/{kind}"
        entity["fingerprint"] = self._fingerprint()
        return entity

    def _add_version(self, vid: str, name: str, content: dict[str, list[dict[str, Any]]]) -> None:
        version: dict[str, Any] = {
            "accountId": DEMO_ACCOUNT_ID,
            "containerId": DEMO_CONTAINER_ID,
            "containerVersionId": vid,
            "name": name,
            "path": f"{DEMO_CONTAINER}/versions/{vid}",
            "container": self.container,
            "fingerprint": self._fingerprint(),
        }
        for kind, (api_key, _) in KINDS.items():
            version[api_key] = [
                self._stamp(copy.deepcopy(e), kind, None) for e in content.get(api_key) or []
            ]
        self.versions[vid] = version

    def _new_workspace(self, ws_id: str, name: str, base_version: str) -> dict[str, Any]:
        base = self.versions[base_version]
        ws: dict[str, Any] = {
            "meta": {
                "accountId": DEMO_ACCOUNT_ID,
                "containerId": DEMO_CONTAINER_ID,
                "workspaceId": ws_id,
                "name": name,
                "description": "",
                "path": f"{DEMO_CONTAINER}/workspaces/{ws_id}",
                "fingerprint": self._fingerprint(),
            },
            "base": base_version,
        }
        for kind, (api_key, _) in KINDS.items():
            ws[api_key] = [
                self._stamp(copy.deepcopy(e), kind, ws_id) for e in base.get(api_key) or []
            ]
        self.workspaces[ws_id] = ws
        return ws

    # ---- HTTP ---------------------------------------------------------------------------
    @staticmethod
    def _error(status: int, message: str, reason: str = "") -> httpx.Response:
        error: dict[str, Any] = {"code": status, "message": message}
        if reason:
            error["errors"] = [{"reason": reason}]
        return httpx.Response(status, json={"error": error})

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.requests.append((request.method, path))
        if not path.startswith(_PREFIX):
            return self._error(404, "Unknown path")
        rel = path[len(_PREFIX) :]
        body = json.loads(request.content) if request.content else {}
        try:
            return self._route(request.method, rel, dict(request.url.params), body)
        except (KeyError, StopIteration):
            return self._error(404, "Requested entity was not found.", "notFound")

    def _route(  # noqa: PLR0911 - a small router
        self, method: str, rel: str, query: dict[str, str], body: dict[str, Any]
    ) -> httpx.Response:
        if rel == "accounts":
            return httpx.Response(200, json={"account": [self.account]})
        if rel == "accounts/containers:lookup":
            if query.get("tagId") == DEMO_PUBLIC_ID:
                return httpx.Response(200, json=self.container)
            raise KeyError(rel)
        if rel == f"accounts/{DEMO_ACCOUNT_ID}":
            return httpx.Response(200, json=self.account)
        if rel == f"accounts/{DEMO_ACCOUNT_ID}/containers":
            return httpx.Response(200, json={"container": [self.container]})
        if not rel.startswith(DEMO_CONTAINER):
            raise KeyError(rel)
        rest = rel[len(DEMO_CONTAINER) :]
        if rest == "":
            return httpx.Response(200, json=self.container)
        if rest == "/version_headers":
            headers = [self._header(v) for v in self.versions.values()]
            return httpx.Response(200, json={"containerVersionHeader": headers})
        if rest == "/versions:live":
            return httpx.Response(200, json=self.versions[self.live_id])
        if m := re.fullmatch(r"/versions/([0-9]+)(:publish)?", rest):
            return self._version(method, m.group(1), bool(m.group(2)), query)
        if rest == "/workspaces":
            return self._workspaces(method, body)
        m = re.fullmatch(r"/workspaces/([0-9]+)(.*)", rest)
        if not m:
            raise KeyError(rel)
        return self._workspace(method, m.group(1), m.group(2), query, body)

    def _version(
        self, method: str, vid: str, publish: bool, query: dict[str, str]
    ) -> httpx.Response:
        version = self.versions[vid]
        if publish and method == "POST":
            if query.get("fingerprint") and query["fingerprint"] != version["fingerprint"]:
                return self._error(409, "Fingerprint mismatch.", "conflict")
            self.live_id = vid
            return httpx.Response(200, json={"containerVersion": version, "compilerError": False})
        return httpx.Response(200, json=version)

    def _workspaces(self, method: str, body: dict[str, Any]) -> httpx.Response:
        if method == "POST":
            ws = self._new_workspace(
                str(next(self._ids)), str(body.get("name", "Workspace")), self.live_id
            )
            ws["meta"]["description"] = body.get("description", "")
            return httpx.Response(200, json=ws["meta"])
        spaces = [w["meta"] for w in self.workspaces.values()]
        return httpx.Response(200, json={"workspace": spaces})

    def _workspace(  # noqa: PLR0911 - a small router
        self, method: str, ws_id: str, tail: str, query: dict[str, str], body: dict[str, Any]
    ) -> httpx.Response:
        ws = self.workspaces[ws_id]
        if tail == "":
            return httpx.Response(200, json=ws["meta"])
        if tail == "/status":
            return httpx.Response(200, json=self._status(ws))
        if tail == ":create_version" and method == "POST":
            return httpx.Response(200, json=self._create_version(ws_id, body))
        m = _ENTITY_RE.fullmatch(tail)
        if not m:
            raise KeyError(tail)
        kind, item_id = m.group(1), m.group(2)
        api_key, id_key = KINDS[kind]
        items: list[dict[str, Any]] = ws[api_key]
        if item_id is None:
            if method == "POST":
                entity = dict(body)
                if id_key:
                    entity[id_key] = str(next(self._ids))
                items.append(self._stamp(entity, kind, ws_id))
                return httpx.Response(200, json=entity)
            return httpx.Response(200, json={_LIST_KEY.get(kind, api_key): items})
        if id_key is None:
            raise KeyError(tail)
        found = next(e for e in items if e.get(id_key) == item_id)
        if method == "GET":
            return httpx.Response(200, json=found)
        if method == "DELETE":
            items.remove(found)
            return httpx.Response(204)
        if method == "PUT":
            if query.get("fingerprint") != found["fingerprint"]:
                return self._error(
                    409, "Fingerprint mismatch: the entity was modified.", "conflict"
                )
            updated = {**body, id_key: item_id}
            items[items.index(found)] = self._stamp(updated, kind, ws_id)
            return httpx.Response(200, json=updated)
        raise KeyError(tail)

    @staticmethod
    def _header(version: dict[str, Any]) -> dict[str, Any]:
        return {
            "containerVersionId": version["containerVersionId"],
            "name": version.get("name"),
            "path": version["path"],
            "numTags": str(len(version.get("tag") or [])),
            "numTriggers": str(len(version.get("trigger") or [])),
            "numVariables": str(len(version.get("variable") or [])),
        }

    def _status(self, ws: dict[str, Any]) -> dict[str, Any]:
        base = self.versions[ws["base"]]
        changes: list[dict[str, Any]] = []
        ignore = {"fingerprint", "path", "workspaceId"}
        for api_key, id_key in KINDS.values():
            if not id_key:
                continue
            old = {e[id_key]: e for e in base.get(api_key) or []}
            new = {e[id_key]: e for e in ws[api_key]}
            for item_id in sorted(new.keys() - old.keys()):
                changes.append({"changeStatus": "added", api_key: new[item_id]})
            for item_id in sorted(old.keys() - new.keys()):
                changes.append({"changeStatus": "deleted", api_key: old[item_id]})
            for item_id in sorted(new.keys() & old.keys()):
                a = {k: v for k, v in old[item_id].items() if k not in ignore}
                b = {k: v for k, v in new[item_id].items() if k not in ignore}
                if json.dumps(a, sort_keys=True) != json.dumps(b, sort_keys=True):
                    changes.append({"changeStatus": "updated", api_key: new[item_id]})
        return {"workspaceChange": changes, "mergeConflict": []}

    def _create_version(self, ws_id: str, body: dict[str, Any]) -> dict[str, Any]:
        ws = self.workspaces.pop(ws_id)
        vid = str(max(int(v) for v in self.versions) + 1)
        content = {api_key: ws[api_key] for api_key, _ in KINDS.values()}
        self._add_version(vid, str(body.get("name") or f"Version {vid}"), content)
        self.versions[vid]["description"] = body.get("notes", "")
        new_ws = self._new_workspace(str(next(self._ids)), "Default Workspace", vid)
        return {
            "containerVersion": self.versions[vid],
            "compilerError": False,
            "syncStatus": {"mergeConflict": False, "syncError": False},
            "newWorkspacePath": new_ws["meta"]["path"],
        }


def demo_transport(server: FakeGtmServer | None = None) -> httpx.MockTransport:
    return httpx.MockTransport((server or FakeGtmServer()).handle)
