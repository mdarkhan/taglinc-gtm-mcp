"""Runtime configuration read from environment variables.

Only non-secret settings live here. Credentials are never read from the
environment by this module; they are stored in the OS keyring.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Final, Literal

from platformdirs import user_config_dir


class Capability(StrEnum):
    """Tool capability groups. Only enabled groups are registered with the server."""

    READ = "read"
    ANALYZE = "analyze"
    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"
    PUBLISH = "publish"


DEFAULT_CAPABILITIES: Final = frozenset({Capability.READ, Capability.ANALYZE})
LOG_LEVELS: Final = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")

ENV_PROFILE: Final = "TAGLINC_GTM_PROFILE"
ENV_CAPABILITIES: Final = "TAGLINC_GTM_CAPABILITIES"
ENV_DEFAULT_CONTAINER: Final = "TAGLINC_GTM_DEFAULT_CONTAINER"
ENV_REQUESTS_PER_100S: Final = "TAGLINC_GTM_REQUESTS_PER_100S"
ENV_DEMO: Final = "TAGLINC_GTM_DEMO"
ENV_LOG_LEVEL: Final = "TAGLINC_LOG_LEVEL"
ENV_CREDENTIAL_STORE: Final = "TAGLINC_GTM_CREDENTIAL_STORE"
ENV_CONFIG_DIR: Final = "TAGLINC_GTM_CONFIG_DIR"
ENV_WRITE_APPROVAL: Final = "TAGLINC_GTM_WRITE_APPROVAL"

APP_NAME: Final = "taglinc-gtm-mcp"
CredentialStoreKind = Literal["keyring", "file"]
# dialog: a person approves each change (client form or native dialog). agent: the agent's
# confirmation token is enough. Only for setups with no screen, chosen deliberately.
WriteApproval = Literal["dialog", "agent"]
_STORE_KINDS: Final = ("keyring", "file")

_PROFILE_RE: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_CONTAINER_RE: Final = re.compile(r"^accounts/([0-9]{1,20})/containers/([0-9]{1,20})$")
_PUBLIC_ID_RE: Final = re.compile(r"^GTM-[A-Z0-9]{4,12}$")
# Google's documented Tag Manager API limit is 25 requests per 100 seconds per project.
DEFAULT_REQUESTS_PER_100S: Final = 20
MAX_REQUESTS_PER_100S: Final = 10_000
_TRUE: Final = frozenset({"1", "true", "yes", "on"})
_FALSE: Final = frozenset({"0", "false", "no", "off", ""})


def default_config_dir() -> Path:
    """Per-user config directory (non-secret metadata; file credential store if opted in)."""
    return Path(user_config_dir(APP_NAME, appauthor=False))


class ConfigError(ValueError):
    """Raised when a configuration value is invalid. Messages never echo secrets."""


@dataclass(frozen=True, slots=True)
class Settings:
    profile: str = "default"
    capabilities: frozenset[Capability] = DEFAULT_CAPABILITIES
    default_container: str | None = None
    requests_per_100s: int = DEFAULT_REQUESTS_PER_100S
    demo: bool = False
    log_level: str = "INFO"
    credential_store: CredentialStoreKind = "keyring"
    config_dir: Path = field(default_factory=default_config_dir)
    write_approval: WriteApproval = "dialog"

    @property
    def writes_enabled(self) -> bool:
        return bool(self.capabilities - DEFAULT_CAPABILITIES)


def validate_profile(profile: str) -> str:
    if not _PROFILE_RE.fullmatch(profile):
        raise ConfigError(
            "Profile names may contain letters, digits, '.', '_' and '-' (max 64 characters)."
        )
    return profile


def parse_capabilities(raw: str) -> frozenset[Capability]:
    """Parse a comma-separated capability list such as ``"read,analyze"``."""
    items = [part.strip().lower() for part in raw.split(",") if part.strip()]
    if not items:
        raise ConfigError(f"{ENV_CAPABILITIES} must list at least one capability group.")
    valid = {c.value for c in Capability}
    unknown = sorted(set(items) - valid)
    if unknown:
        raise ConfigError(
            f"Unknown capability group(s) in {ENV_CAPABILITIES}: {', '.join(unknown)}. "
            f"Valid groups: {', '.join(c.value for c in Capability)}."
        )
    caps = frozenset(Capability(i) for i in items)
    if Capability.READ not in caps:
        raise ConfigError(f"{ENV_CAPABILITIES} must include 'read'.")
    return caps


def parse_bool(name: str, raw: str) -> bool:
    value = raw.strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise ConfigError(f"{name} must be one of 1/0, true/false, yes/no, on/off.")


def normalize_container(raw: str) -> str:
    """Accept ``accounts/1/containers/2`` or a public ID such as ``GTM-ABC123``.

    A public ID is returned unchanged (upper-cased); the API client resolves it to a
    container path with one lookup call.
    """
    value = raw.strip()
    if _CONTAINER_RE.fullmatch(value):
        return value
    if _PUBLIC_ID_RE.fullmatch(value.upper()):
        return value.upper()
    raise ConfigError(
        "Containers are given as accounts/<account id>/containers/<container id> "
        "(e.g. accounts/6001234567/containers/123456789) or a public ID like GTM-ABC1234."
    )


def parse_requests_per_100s(raw: str) -> int:
    try:
        value = int(raw.strip())
    except ValueError:
        raise ConfigError(f"{ENV_REQUESTS_PER_100S} must be a whole number.") from None
    if not 1 <= value <= MAX_REQUESTS_PER_100S:
        raise ConfigError(f"{ENV_REQUESTS_PER_100S} must be between 1 and {MAX_REQUESTS_PER_100S}.")
    return value


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    """Build :class:`Settings` from environment variables (``os.environ`` by default)."""
    source = os.environ if env is None else env

    profile = source.get(ENV_PROFILE, "default").strip() or "default"
    try:
        validate_profile(profile)
    except ConfigError as exc:
        raise ConfigError(f"{ENV_PROFILE}: {exc}") from None

    caps_raw = source.get(ENV_CAPABILITIES)
    capabilities = DEFAULT_CAPABILITIES if caps_raw is None else parse_capabilities(caps_raw)

    container_raw = source.get(ENV_DEFAULT_CONTAINER, "").strip()
    try:
        default_container = normalize_container(container_raw) if container_raw else None
    except ConfigError as exc:
        raise ConfigError(f"{ENV_DEFAULT_CONTAINER}: {exc}") from None

    rate_raw = source.get(ENV_REQUESTS_PER_100S, "").strip()
    requests_per_100s = parse_requests_per_100s(rate_raw) if rate_raw else DEFAULT_REQUESTS_PER_100S

    demo = parse_bool(ENV_DEMO, source.get(ENV_DEMO, "0"))

    log_level = source.get(ENV_LOG_LEVEL, "INFO").strip().upper() or "INFO"
    if log_level not in LOG_LEVELS:
        raise ConfigError(f"{ENV_LOG_LEVEL} must be one of {', '.join(LOG_LEVELS)}.")

    store = source.get(ENV_CREDENTIAL_STORE, "keyring").strip().lower() or "keyring"
    if store not in _STORE_KINDS:
        raise ConfigError(f"{ENV_CREDENTIAL_STORE} must be 'keyring' (default) or 'file'.")

    config_dir_raw = source.get(ENV_CONFIG_DIR, "").strip()
    config_dir = Path(config_dir_raw).expanduser() if config_dir_raw else default_config_dir()

    approval = source.get(ENV_WRITE_APPROVAL, "dialog").strip().lower() or "dialog"
    if approval not in ("dialog", "agent"):
        raise ConfigError(f"{ENV_WRITE_APPROVAL} must be 'dialog' (default) or 'agent'.")

    return Settings(
        profile=profile,
        capabilities=capabilities,
        default_container=default_container,
        requests_per_100s=requests_per_100s,
        demo=demo,
        log_level=log_level,
        credential_store="file" if store == "file" else "keyring",
        config_dir=config_dir,
        write_approval="agent" if approval == "agent" else "dialog",
    )
