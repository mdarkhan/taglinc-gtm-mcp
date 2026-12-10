"""Normalize Tag Manager API failures into one structured, secret-free error type."""

from __future__ import annotations

import re
from typing import Any, Final, Literal

import google.auth.exceptions as auth_exc
import httpx
from pydantic import BaseModel

from taglinc_gtm_mcp._logging import redact
from taglinc_gtm_mcp.auth.google_creds import explain_refresh_error
from taglinc_gtm_mcp.auth.manager import LOGIN_HINT, NotAuthenticatedError

ErrorKind = Literal[
    "not_authenticated",
    "auth",
    "permission",
    "api_disabled",
    "not_found",
    "invalid_argument",
    "conflict",
    "quota_exhausted",
    "rate_limited",
    "unavailable",
    "timeout",
    "internal",
]

MAX_MESSAGE_CHARS: Final = 600

_API_DISABLED_RE: Final = re.compile(
    r"has not been used in project|is disabled|SERVICE_DISABLED|accessNotConfigured",
    re.IGNORECASE,
)
_QUOTA_RE: Final = re.compile(r"quota|rate ?limit", re.IGNORECASE)
_DAILY_RE: Final = re.compile(r"per day|daily", re.IGNORECASE)
_RATE_REASONS: Final = frozenset(
    {"rateLimitExceeded", "userRateLimitExceeded", "RATE_LIMIT_EXCEEDED", "RESOURCE_EXHAUSTED"}
)
_QUOTA_REASONS: Final = frozenset({"quotaExceeded", "dailyLimitExceeded"})

_RETRYABLE: Final = frozenset({"rate_limited", "unavailable", "timeout"})

QUOTA_HINT: Final = (
    "The Tag Manager API allows about 25 requests per 100 seconds per Google Cloud "
    "project and 10,000 per day. Wait a minute and retry, or use the audit tools, which "
    "read a whole container version in one request."
)


class ErrorInfo(BaseModel):
    """JSON-able error payload for MCP tool results."""

    kind: ErrorKind
    message: str
    retryable: bool
    http_status: int | None = None
    hint: str | None = None


class GtmApiError(Exception):
    """A Tag Manager API call failed. ``str()`` is safe to show to users."""

    def __init__(
        self,
        kind: ErrorKind,
        message: str,
        *,
        http_status: int | None = None,
        hint: str | None = None,
    ) -> None:
        clean = _clean(message)
        super().__init__(clean)
        self.kind: ErrorKind = kind
        self.message = clean
        self.http_status = http_status
        self.hint = hint

    @property
    def retryable(self) -> bool:
        return self.kind in _RETRYABLE

    def to_info(self) -> ErrorInfo:
        return ErrorInfo(
            kind=self.kind,
            message=self.message,
            retryable=self.retryable,
            http_status=self.http_status,
            hint=self.hint,
        )


def _clean(message: str) -> str:
    text = redact(" ".join(message.split()))
    if len(text) > MAX_MESSAGE_CHARS:
        text = text[: MAX_MESSAGE_CHARS - 1] + "…"
    return text


def map_exception(exc: BaseException) -> GtmApiError:  # noqa: PLR0911 - one return per case
    """Translate anything raised while calling the API into ``GtmApiError``."""
    if isinstance(exc, GtmApiError):
        return exc
    if isinstance(exc, NotAuthenticatedError):
        return GtmApiError("not_authenticated", str(exc), hint=LOGIN_HINT)
    if isinstance(exc, auth_exc.RefreshError):
        return GtmApiError(
            "auth", explain_refresh_error(exc), hint="Run `taglinc-gtm-mcp doctor --online`."
        )
    if isinstance(exc, auth_exc.TransportError):
        return GtmApiError("unavailable", "Could not reach Google's authentication service.")
    if isinstance(exc, auth_exc.DefaultCredentialsError):
        return GtmApiError("not_authenticated", "No Google credentials found.", hint=LOGIN_HINT)
    if isinstance(exc, httpx.TimeoutException):
        return GtmApiError("timeout", "The request to Google Tag Manager timed out.")
    if isinstance(exc, httpx.TransportError):
        return GtmApiError("unavailable", "Could not reach the Google Tag Manager API.")
    return GtmApiError(
        "internal", f"Unexpected error calling Google Tag Manager ({type(exc).__name__})."
    )


def _error_parts(body: Any) -> tuple[str, set[str]]:
    """Message and machine-readable reasons from Google's JSON error body."""
    if not isinstance(body, dict) or not isinstance(body.get("error"), dict):
        return "", set()
    err = body["error"]
    message = str(err.get("message") or "")
    reasons: set[str] = set()
    for key in ("errors", "details"):
        for item in err.get(key) or []:
            if isinstance(item, dict) and item.get("reason"):
                reasons.add(str(item["reason"]))
    if err.get("status"):
        reasons.add(str(err["status"]))
    return message, reasons


def from_response(response: httpx.Response) -> GtmApiError:  # noqa: PLR0911 - lookup table
    """Map a non-2xx Tag Manager API response to ``GtmApiError``."""
    status = response.status_code
    try:
        body: Any = response.json()
    except ValueError:
        body = None
    message, reasons = _error_parts(body)
    text = message or response.reason_phrase or f"HTTP {status}"
    joined = " ".join([text, *sorted(reasons)])

    if status == 401:
        return GtmApiError(
            "auth",
            f"Google rejected the credentials: {text}",
            http_status=status,
            hint="Run `taglinc-gtm-mcp doctor --online`, then `auth login` if needed.",
        )
    if status in (403, 429):
        if _API_DISABLED_RE.search(joined):
            return GtmApiError(
                "api_disabled",
                f"The Tag Manager API is not enabled for your Google Cloud project: {text}",
                http_status=status,
                hint="Enable the Tag Manager API in Google Cloud Console (APIs & Services → "
                "Library), wait a few minutes, then retry.",
            )
        if status == 429 or reasons & (_RATE_REASONS | _QUOTA_REASONS) or _QUOTA_RE.search(text):
            daily = "dailyLimitExceeded" in reasons or bool(_DAILY_RE.search(text))
            return GtmApiError(
                "quota_exhausted" if daily else "rate_limited",
                f"Tag Manager API quota reached: {text}",
                http_status=status,
                hint=QUOTA_HINT,
            )
        return GtmApiError(
            "permission",
            f"The connected Google account can't do this: {text}",
            http_status=status,
            hint="Check this account's GTM permission on the account/container: Read for "
            "reads, Edit for changes, Approve to create versions, Publish to publish.",
        )
    if status == 404:
        return GtmApiError(
            "not_found",
            f"Not found: {text}",
            http_status=status,
            hint="Check the IDs. gtm_list_accounts and gtm_list_containers show what this "
            "account can see.",
        )
    if status in (409, 412):
        return GtmApiError(
            "conflict",
            f"This item changed in Tag Manager after it was read: {text}",
            http_status=status,
            hint="Read it again and make a new preview.",
        )
    if 400 <= status < 500:
        return GtmApiError("invalid_argument", text, http_status=status)
    if status >= 500:
        return GtmApiError(
            "unavailable",
            f"Google Tag Manager is temporarily unavailable: {text}",
            http_status=status,
        )
    return GtmApiError("internal", text, http_status=status)
