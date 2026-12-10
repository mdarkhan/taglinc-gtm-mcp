"""Offline demo mode: a synthetic GTM container served by an in-memory fake API."""

from taglinc_gtm_mcp.demo.backend import (
    DEMO_ACCOUNT_ID,
    DEMO_CONTAINER,
    DEMO_NOTE,
    DEMO_PUBLIC_ID,
    FakeGtmServer,
    demo_transport,
)

__all__ = [
    "DEMO_ACCOUNT_ID",
    "DEMO_CONTAINER",
    "DEMO_NOTE",
    "DEMO_PUBLIC_ID",
    "FakeGtmServer",
    "demo_transport",
]
