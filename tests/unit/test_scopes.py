from __future__ import annotations

from taglinc_gtm_mcp.auth.scopes import (
    EDIT_CONTAINERS,
    EDIT_VERSIONS,
    PUBLISH,
    READONLY,
    missing_scopes,
    required_scopes,
)
from taglinc_gtm_mcp.config import Capability


def test_read_groups_need_only_readonly() -> None:
    assert required_scopes({Capability.READ, Capability.ANALYZE}) == (READONLY,)


def test_write_groups_add_edit_scope() -> None:
    for group in (Capability.CREATE, Capability.UPDATE, Capability.DELETE):
        scopes = required_scopes({Capability.READ, group})
        assert EDIT_CONTAINERS in scopes
        assert READONLY in scopes


def test_edit_scope_covers_readonly() -> None:
    assert missing_scopes([EDIT_CONTAINERS], [READONLY]) == ()


def test_missing_scopes_reported() -> None:
    required = [READONLY, EDIT_CONTAINERS]
    assert missing_scopes([READONLY], required) == (EDIT_CONTAINERS,)


def test_publish_group_adds_version_and_publish_scopes() -> None:
    scopes = required_scopes({Capability.READ, Capability.PUBLISH})
    assert set(scopes) == {READONLY, EDIT_VERSIONS, PUBLISH}


def test_container_delete_scope_is_never_requested() -> None:
    every = required_scopes(set(Capability))
    assert not any("delete" in s for s in every)
