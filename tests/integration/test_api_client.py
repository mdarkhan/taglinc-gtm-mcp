"""GtmClient against scripted HTTP responses: auth, paging, cache, retries, errors, limits."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import google.auth.exceptions as auth_exc
import httpx
import pytest

from taglinc_gtm_mcp.api import GtmApiError, GtmClient, RateLimiter, RetryPolicy, map_exception
from taglinc_gtm_mcp.api.client import check_path
from taglinc_gtm_mcp.auth.manager import NotAuthenticatedError

C = "accounts/1/containers/2"


def client_for(
    handler: Callable[[httpx.Request], httpx.Response],
    *,
    credentials: Any = None,
    attempts: int = 3,
    clock: Callable[[], float] | None = None,
) -> GtmClient:
    extra: dict[str, Any] = {"clock": clock} if clock else {}
    return GtmClient(
        credentials,
        transport=httpx.MockTransport(handler),
        limiter=RateLimiter(limit=1000),
        retry=RetryPolicy(max_attempts=attempts, sleep=lambda _: None),
        **extra,
    )


def google_error(
    status: int, message: str, reason: str = "", status_name: str = ""
) -> httpx.Response:
    error: dict[str, Any] = {"code": status, "message": message}
    if reason:
        error["errors"] = [{"reason": reason}]
    if status_name:
        error["status"] = status_name
    return httpx.Response(status, json={"error": error})


class FakeCreds:
    def __init__(self) -> None:
        self.valid = False
        self.token: str | None = None
        self.refreshed = 0

    def refresh(self, request: Any) -> None:
        self.refreshed += 1
        self.valid = True
        self.token = "ya29.CANARY-access-token"


def test_sends_bearer_token_and_refreshes_once() -> None:
    creds = FakeCreds()
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("authorization", ""))
        assert request.headers["user-agent"].startswith("taglinc-gtm-mcp/")
        return httpx.Response(200, json={"account": []})

    client = client_for(handler, credentials=lambda: creds)
    client.list_accounts()
    client.clear_cache()
    client.list_accounts()
    assert seen == ["Bearer ya29.CANARY-access-token"] * 2
    assert creds.refreshed == 1


def test_pagination_follows_next_page_token() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        token = request.url.params.get("pageToken")
        if token is None:
            return httpx.Response(200, json={"tag": [{"tagId": "1"}], "nextPageToken": "p2"})
        assert token == "p2"
        return httpx.Response(200, json={"tag": [{"tagId": "2"}]})

    page = client_for(handler).list_entities(f"{C}/workspaces/3", "tags")
    assert [t["tagId"] for t in page.items] == ["1", "2"]
    assert page.pages_fetched == 2
    assert page.next_page_token is None


def test_pagination_stops_at_max_pages_with_token() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"container": [{}], "nextPageToken": "more"})

    page = client_for(handler).list_all("accounts/1/containers", "containers", max_pages=3)
    assert page.pages_fetched == 3
    assert page.has_more is True


def test_get_is_cached_and_writes_clear_cache() -> None:
    calls: list[str] = []
    now = [0.0]

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        return httpx.Response(200, json={"containerVersionId": "1"})

    client = client_for(handler, clock=lambda: now[0])
    client.live_version(C)
    client.live_version(C)
    assert calls == ["GET"]
    now[0] = 61.0  # cache expires after a minute
    client.live_version(C)
    assert calls == ["GET", "GET"]
    client.delete_entity(f"{C}/workspaces/3/tags/4")
    client.live_version(C)
    assert calls == ["GET", "GET", "DELETE", "GET"]


def test_reads_retry_temporary_failures() -> None:
    attempts = iter([google_error(503, "backend"), httpx.Response(200, json={"account": []})])
    client = client_for(lambda r: next(attempts))
    assert client.list_accounts().items == []


def test_writes_are_never_retried() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        return google_error(503, "backend")

    with pytest.raises(GtmApiError) as exc:
        client_for(handler).create_entity(f"{C}/workspaces/3", "tags", {"name": "x"})
    assert exc.value.kind == "unavailable"
    assert calls == ["POST"]


def test_update_sends_fingerprint_and_maps_conflict() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "PUT"
        assert request.url.params["fingerprint"] == "fp1"
        return google_error(409, "Fingerprint mismatch")

    with pytest.raises(GtmApiError) as exc:
        client_for(handler).update_entity(f"{C}/workspaces/3/tags/4", {"name": "x"}, "fp1")
    assert exc.value.kind == "conflict"
    assert exc.value.hint is not None and "new preview" in exc.value.hint


@pytest.mark.parametrize(
    ("response", "kind"),
    [
        (google_error(401, "Request had invalid authentication credentials."), "auth"),
        (google_error(403, "The caller does not have permission"), "permission"),
        (
            google_error(
                403,
                "Tag Manager API has not been used in project 1 before or it is disabled.",
                status_name="PERMISSION_DENIED",
            ),
            "api_disabled",
        ),
        (google_error(403, "Quota exceeded for quota metric", "rateLimitExceeded"), "rate_limited"),
        (google_error(403, "Daily Limit Exceeded", "dailyLimitExceeded"), "quota_exhausted"),
        (google_error(429, "Too many requests"), "rate_limited"),
        (google_error(404, "Not found"), "not_found"),
        (google_error(412, "Precondition failed"), "conflict"),
        (google_error(400, "Invalid value"), "invalid_argument"),
        (google_error(500, "Internal"), "unavailable"),
        (httpx.Response(418, text="teapot"), "invalid_argument"),
    ],
)
def test_error_mapping(response: httpx.Response, kind: str) -> None:
    with pytest.raises(GtmApiError) as exc:
        client_for(lambda r: response, attempts=1).list_accounts()
    assert exc.value.kind == kind
    assert exc.value.http_status == response.status_code


def test_quota_errors_explain_the_limit() -> None:
    with pytest.raises(GtmApiError) as exc:
        client_for(lambda r: google_error(429, "slow down"), attempts=1).list_accounts()
    assert exc.value.hint is not None and "25 requests per 100 seconds" in exc.value.hint


def test_transport_failures_are_mapped() -> None:
    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    with pytest.raises(GtmApiError) as exc:
        client_for(timeout, attempts=1).list_accounts()
    assert exc.value.kind == "timeout"
    with pytest.raises(GtmApiError) as exc:
        client_for(broken, attempts=1).list_accounts()
    assert exc.value.kind == "unavailable"


@pytest.mark.parametrize(
    ("raised", "kind"),
    [
        (NotAuthenticatedError("log in"), "not_authenticated"),
        (auth_exc.RefreshError("invalid_grant: Token has been expired or revoked."), "auth"),
        (auth_exc.TransportError("no network"), "unavailable"),
        (auth_exc.DefaultCredentialsError("none"), "not_authenticated"),
        (RuntimeError("boom"), "internal"),
    ],
)
def test_map_exception(raised: Exception, kind: str) -> None:
    assert map_exception(raised).kind == kind


def test_credential_failure_surfaces_as_error() -> None:
    def no_creds() -> Any:
        raise NotAuthenticatedError("Run auth login")

    client = client_for(lambda r: httpx.Response(200, json={}), credentials=no_creds)
    with pytest.raises(GtmApiError) as exc:
        client.list_accounts()
    assert exc.value.kind == "not_authenticated"


def test_secrets_are_redacted_from_error_messages() -> None:
    leak = google_error(400, "bad token ya29.CANARY-access-token-value in request")
    with pytest.raises(GtmApiError) as exc:
        client_for(lambda r: leak, attempts=1).list_accounts()
    assert "CANARY-access-token-value" not in str(exc.value)


@pytest.mark.parametrize(
    "path",
    ["accounts/1/../2", "accounts/x", "https://evil.example/x", "accounts/1/containers/2?x=1", ""],
)
def test_unsafe_paths_rejected(path: str) -> None:
    with pytest.raises(GtmApiError):
        check_path(path)


def test_public_id_lookup() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("accounts/containers:lookup")
        assert request.url.params["tagId"] == "GTM-ABC1234"
        return httpx.Response(200, json={"path": C})

    assert client_for(handler).resolve_container("GTM-ABC1234") == C


def test_public_id_lookup_without_result() -> None:
    with pytest.raises(GtmApiError) as exc:
        client_for(lambda r: httpx.Response(200, json={})).resolve_container("GTM-ABC1234")
    assert exc.value.kind == "not_found"


def test_publish_and_create_version_requests() -> None:
    seen: list[tuple[str, str, dict[str, Any]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path, dict(request.url.params)))
        return httpx.Response(200, json={"ok": True})

    client = client_for(handler)
    client.create_version(f"{C}/workspaces/3", "v1", "notes")
    client.publish_version(f"{C}/versions/7", "fp")
    client.publish_version(f"{C}/versions/7", None)
    client.create_workspace(C, "ws", "d")
    assert seen[0][1].endswith("/workspaces/3:create_version")
    assert seen[1][1].endswith("/versions/7:publish") and seen[1][2] == {"fingerprint": "fp"}
    assert seen[2][2] == {}
    assert seen[3][0] == "POST" and seen[3][1].endswith("/containers/2/workspaces")


def test_empty_response_body_is_ok() -> None:
    client = client_for(lambda r: httpx.Response(204))
    client.delete_entity(f"{C}/workspaces/3/tags/4")


# ---- rate limiter -------------------------------------------------------------------------
def test_rate_limiter_waits_when_window_is_full() -> None:
    now = [0.0]
    slept: list[float] = []

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        now[0] += seconds

    limiter = RateLimiter(limit=2, window_s=100, max_wait_s=200, clock=lambda: now[0], sleep=sleep)
    limiter.acquire()
    now[0] = 10
    limiter.acquire()
    now[0] = 20
    limiter.acquire()  # waits until the first request leaves the window
    assert slept == [80.0]


def test_rate_limiter_refuses_long_waits() -> None:
    now = [0.0]
    limiter = RateLimiter(limit=1, window_s=100, max_wait_s=30, clock=lambda: now[0])
    limiter.acquire()
    with pytest.raises(GtmApiError) as exc:
        limiter.acquire()
    assert exc.value.kind == "rate_limited"
    assert "Try again in about" in exc.value.message
