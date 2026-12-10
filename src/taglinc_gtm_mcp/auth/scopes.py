"""OAuth scopes, requested per enabled capability group (least privilege).

Scope per method comes from Google's Tag Manager API v2 discovery document:

- reads (accounts, containers, workspaces, entities, versions): ``tagmanager.readonly``
- creating, updating and deleting tags/triggers/variables and creating workspaces:
  ``tagmanager.edit.containers``
- ``workspaces.create_version``: ``tagmanager.edit.containerversions``
- ``versions.publish``: ``tagmanager.publish``

``tagmanager.delete.containers`` (needed only to delete a whole workspace, and which
also allows deleting containers) is never requested.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Final

from taglinc_gtm_mcp.config import Capability

READONLY: Final = "https://www.googleapis.com/auth/tagmanager.readonly"
EDIT_CONTAINERS: Final = "https://www.googleapis.com/auth/tagmanager.edit.containers"
EDIT_VERSIONS: Final = "https://www.googleapis.com/auth/tagmanager.edit.containerversions"
PUBLISH: Final = "https://www.googleapis.com/auth/tagmanager.publish"

_EDIT_GROUPS: Final = frozenset({Capability.CREATE, Capability.UPDATE, Capability.DELETE})


def required_scopes(capabilities: Iterable[Capability]) -> tuple[str, ...]:
    """Scopes needed for the given capability groups."""
    caps = set(capabilities)
    scopes = {READONLY}
    if _EDIT_GROUPS & caps:
        scopes.add(EDIT_CONTAINERS)
    if Capability.PUBLISH in caps:
        scopes.update({EDIT_VERSIONS, PUBLISH})
    return tuple(sorted(scopes))


def missing_scopes(granted: Iterable[str], required: Iterable[str]) -> tuple[str, ...]:
    """Required scopes not covered by the granted ones.

    Every read method also accepts ``tagmanager.edit.containers``, so that scope
    satisfies ``tagmanager.readonly``.
    """
    have = set(granted)
    if EDIT_CONTAINERS in have:
        have.add(READONLY)
    return tuple(sorted(set(required) - have))
