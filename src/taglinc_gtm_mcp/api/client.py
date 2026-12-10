"""Tag Manager API v2 client over plain REST (httpx).

- Every request passes a rate limiter sized to Google's documented quota (25 requests
  per 100 seconds per project), so tools wait a little instead of failing with 403.
- Successful GET responses are cached briefly (one minute); any change clears the cache.
- Reads retry on temporary failures. Writes never retry: a write that timed out may
  still have happened.
- Updates send the item's ``fingerprint`` so a change made by someone else in between
  is refused instead of overwritten.
"""

from __future__ import annotations

import re
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Final, Literal

import google.auth.transport.requests
import httpx
from google.auth.credentials import Credentials

from taglinc_gtm_mcp import __version__
from taglinc_gtm_mcp._logging import get_logger
from taglinc_gtm_mcp.api.errors import QUOTA_HINT, GtmApiError, from_response, map_exception
from taglinc_gtm_mcp.api.pagination import Page
from taglinc_gtm_mcp.api.retry import NO_RETRY, RetryPolicy, call_with_retry
from taglinc_gtm_mcp.config import DEFAULT_REQUESTS_PER_100S

BASE_URL: Final = "https://tagmanager.googleapis.com/tagmanager/v2/"
CACHE_TTL_S: Final = 60.0
CACHE_MAX_ENTRIES: Final = 256
MAX_PAGES: Final = 20
MAX_WAIT_S: Final = 30.0

EntityKind = Literal["tags", "triggers", "variables", "built_in_variables", "folders", "templates"]
ENTITY_KINDS: Final[tuple[EntityKind, ...]] = (
    "tags",
    "triggers",
    "variables",
    "built_in_variables",
    "folders",
    "templates",
)
# Response list key for each collection.
LIST_KEYS: Final = {
    "accounts": "account",
    "containers": "container",
    "workspaces": "workspace",
    "tags": "tag",
    "triggers": "trigger",
    "variables": "variable",
    "built_in_variables": "builtInVariable",
    "folders": "folder",
    "templates": "template",
    "version_headers": "containerVersionHeader",
}

# accounts/1, accounts/1/containers/2, .../workspaces/3, .../workspaces/3/tags/4,
# .../versions/5. Only digits in ID positions, so nothing else can reach the URL.
_SAFE_PATH: Final = re.compile(
    r"^accounts/[0-9]{1,20}(?:/(?:containers|workspaces|versions|tags|triggers|variables|"
    r"folders|templates)/[0-9]{1,20})*$"
)
_PUBLIC_ID: Final = re.compile(r"^GTM-[A-Z0-9]{4,12}$")

_log = get_logger("api.client")

CredentialsProvider = Callable[[], Credentials]


def check_path(path: str) -> str:
    if not _SAFE_PATH.fullmatch(path):
        raise GtmApiError("invalid_argument", f"Not a valid Tag Manager resource path: {path!r}")
    return path


@dataclass
class RateLimiter:
    """Sliding-window limiter: at most ``limit`` requests in any ``window_s`` seconds."""

    limit: int = DEFAULT_REQUESTS_PER_100S
    window_s: float = 100.0
    max_wait_s: float = MAX_WAIT_S
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    _stamps: deque[float] = field(default_factory=deque, init=False, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)

    def _drop_old(self, now: float) -> None:
        while self._stamps and now - self._stamps[0] >= self.window_s:
            self._stamps.popleft()

    def acquire(self) -> None:
        with self._lock:
            now = self.clock()
            self._drop_old(now)
            if len(self._stamps) >= self.limit:
                wait = self.window_s - (now - self._stamps[0])
                if wait > self.max_wait_s:
                    raise GtmApiError(
                        "rate_limited",
                        "This server paused requests to stay within the Tag Manager API "
                        f"quota. Try again in about {int(wait) + 1} seconds.",
                        hint=QUOTA_HINT,
                    )
                _log.info("rate limit: waiting %.1fs before the next request", wait)
                self.sleep(wait)
                now = self.clock()
                self._drop_old(now)
            self._stamps.append(now)


class GtmClient:
    """Thin access to the Tag Manager API v2 REST resources this server uses."""

    def __init__(
        self,
        credentials: CredentialsProvider | None,
        *,
        transport: httpx.BaseTransport | None = None,
        limiter: RateLimiter | None = None,
        retry: RetryPolicy | None = None,
        clock: Callable[[], float] = time.monotonic,
        timeout_s: float = 30.0,
    ) -> None:
        self._credentials_provider = credentials
        self._credentials: Credentials | None = None
        self._http = httpx.Client(
            base_url=BASE_URL,
            transport=transport,
            timeout=timeout_s,
            headers={"User-Agent": f"taglinc-gtm-mcp/{__version__}"},
        )
        self.limiter = limiter or RateLimiter()
        self.retry = retry or RetryPolicy(base_delay_s=2.0, max_delay_s=16.0, max_attempts=3)
        self._clock = clock
        self._cache: dict[str, tuple[float, Any]] = {}
        self._lock = threading.Lock()

    # ---- plumbing -------------------------------------------------------------------
    def _auth_header(self) -> dict[str, str]:
        if self._credentials_provider is None:  # demo mode: in-memory fake, no Google
            return {}
        with self._lock:
            if self._credentials is None:
                self._credentials = self._credentials_provider()
            creds = self._credentials
            if not creds.valid:
                creds.refresh(google.auth.transport.requests.Request())  # type: ignore[no-untyped-call]
            token = creds.token
        return {"Authorization": f"Bearer {token}"}

    def _send(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
    ) -> Any:
        try:
            headers = self._auth_header()
            self.limiter.acquire()
            response = self._http.request(method, path, params=params, json=body, headers=headers)
        except GtmApiError:
            raise
        except Exception as exc:
            raise map_exception(exc) from None
        if response.status_code >= 400:
            raise from_response(response)
        if not response.content:
            return {}
        return response.json()

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        key = path + "?" + "&".join(f"{k}={v}" for k, v in sorted((params or {}).items()))
        now = self._clock()
        cached = self._cache.get(key)
        if cached is not None and now - cached[0] < CACHE_TTL_S:
            return cached[1]
        result = call_with_retry(
            lambda: self._send("GET", path, params=params), self.retry, operation=f"GET {path}"
        )
        if len(self._cache) >= CACHE_MAX_ENTRIES:
            self._cache.clear()
        self._cache[key] = (now, result)
        return result

    def write(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
    ) -> Any:
        """A change: never retried, and every cached read is dropped afterwards."""
        try:
            return call_with_retry(
                lambda: self._send(method, path, params=params, body=body),
                NO_RETRY,
                operation=f"{method} {path}",
            )
        finally:
            self._cache.clear()

    def clear_cache(self) -> None:
        self._cache.clear()

    def list_all(
        self,
        path: str,
        collection: str,
        *,
        page_token: str | None = None,
        max_pages: int = MAX_PAGES,
        extra: dict[str, Any] | None = None,
    ) -> Page:
        key = LIST_KEYS[collection]
        items: list[dict[str, Any]] = []
        token = page_token
        pages = 0
        while True:
            params: dict[str, Any] = dict(extra or {})
            if token:
                params["pageToken"] = token
            data = self.get(path, params or None)
            items.extend(data.get(key) or [])
            pages += 1
            token = data.get("nextPageToken") or None
            if token is None or pages >= max_pages:
                break
        return Page(items=items, next_page_token=token, pages_fetched=pages)

    # ---- reads ------------------------------------------------------------------------
    def list_accounts(self, page_token: str | None = None) -> Page:
        return self.list_all("accounts", "accounts", page_token=page_token)

    def list_containers(self, account: str, page_token: str | None = None) -> Page:
        return self.list_all(
            f"{check_path(account)}/containers", "containers", page_token=page_token
        )

    def resolve_container(self, container: str) -> str:
        """``accounts/1/containers/2`` unchanged, or a ``GTM-XXXX`` public ID looked up."""
        if _PUBLIC_ID.fullmatch(container):
            found = self.get("accounts/containers:lookup", {"tagId": container})
            path = str(found.get("path") or "")
            if not path:
                raise GtmApiError("not_found", f"No container with public ID {container}.")
            return check_path(path)
        return check_path(container)

    def get_resource(self, path: str) -> dict[str, Any]:
        result: dict[str, Any] = self.get(check_path(path))
        return result

    def list_workspaces(self, container: str) -> Page:
        return self.list_all(f"{check_path(container)}/workspaces", "workspaces")

    def workspace_status(self, workspace: str) -> dict[str, Any]:
        result: dict[str, Any] = self.get(f"{check_path(workspace)}/status")
        return result

    def list_entities(
        self, workspace: str, kind: EntityKind, page_token: str | None = None
    ) -> Page:
        return self.list_all(f"{check_path(workspace)}/{kind}", kind, page_token=page_token)

    def list_version_headers(self, container: str, *, include_deleted: bool = False) -> Page:
        extra = {"includeDeleted": "true"} if include_deleted else None
        return self.list_all(
            f"{check_path(container)}/version_headers", "version_headers", extra=extra
        )

    def live_version(self, container: str) -> dict[str, Any]:
        result: dict[str, Any] = self.get(f"{check_path(container)}/versions:live")
        return result

    # ---- writes -----------------------------------------------------------------------
    def create_workspace(self, container: str, name: str, description: str) -> dict[str, Any]:
        result: dict[str, Any] = self.write(
            "POST",
            f"{check_path(container)}/workspaces",
            body={"name": name, "description": description},
        )
        return result

    def create_entity(
        self, workspace: str, kind: EntityKind, body: dict[str, Any]
    ) -> dict[str, Any]:
        result: dict[str, Any] = self.write("POST", f"{check_path(workspace)}/{kind}", body=body)
        return result

    def update_entity(self, path: str, body: dict[str, Any], fingerprint: str) -> dict[str, Any]:
        result: dict[str, Any] = self.write(
            "PUT", check_path(path), params={"fingerprint": fingerprint}, body=body
        )
        return result

    def delete_entity(self, path: str) -> None:
        self.write("DELETE", check_path(path))

    def create_version(self, workspace: str, name: str, notes: str) -> dict[str, Any]:
        result: dict[str, Any] = self.write(
            "POST",
            f"{check_path(workspace)}:create_version",
            body={"name": name, "notes": notes},
        )
        return result

    def publish_version(self, version: str, fingerprint: str | None) -> dict[str, Any]:
        params = {"fingerprint": fingerprint} if fingerprint else None
        result: dict[str, Any] = self.write("POST", f"{check_path(version)}:publish", params=params)
        return result
