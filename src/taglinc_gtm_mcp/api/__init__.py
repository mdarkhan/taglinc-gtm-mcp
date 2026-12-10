"""Tag Manager API v2 access: rate limiting, retries, pagination and normalized errors."""

from taglinc_gtm_mcp.api.client import ENTITY_KINDS, EntityKind, GtmClient, RateLimiter
from taglinc_gtm_mcp.api.errors import ErrorInfo, GtmApiError, map_exception
from taglinc_gtm_mcp.api.pagination import Page
from taglinc_gtm_mcp.api.retry import NO_RETRY, RetryPolicy, call_with_retry

__all__ = [
    "ENTITY_KINDS",
    "NO_RETRY",
    "EntityKind",
    "ErrorInfo",
    "GtmApiError",
    "GtmClient",
    "Page",
    "RateLimiter",
    "RetryPolicy",
    "call_with_retry",
    "map_exception",
]
