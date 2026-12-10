from __future__ import annotations

import pytest

from taglinc_gtm_mcp.config import (
    DEFAULT_CAPABILITIES,
    Capability,
    ConfigError,
    load_settings,
    normalize_container,
    parse_capabilities,
)


def test_defaults_are_read_only() -> None:
    settings = load_settings({})
    assert settings.profile == "default"
    assert settings.capabilities == DEFAULT_CAPABILITIES
    assert settings.writes_enabled is False
    assert settings.demo is False
    assert settings.default_container is None
    assert settings.requests_per_100s == 20
    assert settings.log_level == "INFO"


def test_parse_capabilities_normalizes_case_space_and_duplicates() -> None:
    caps = parse_capabilities(" READ, analyze ,read,create ")
    assert caps == {Capability.READ, Capability.ANALYZE, Capability.CREATE}


@pytest.mark.parametrize("raw", ["", " , ", "read,deploy", "analyze"])
def test_parse_capabilities_rejects_invalid(raw: str) -> None:
    with pytest.raises(ConfigError):
        parse_capabilities(raw)


def test_write_groups_enable_writes() -> None:
    settings = load_settings({"TAGLINC_GTM_CAPABILITIES": "read,analyze,update"})
    assert settings.writes_enabled is True


def test_publish_is_its_own_group() -> None:
    settings = load_settings({"TAGLINC_GTM_CAPABILITIES": "read,publish"})
    assert Capability.PUBLISH in settings.capabilities
    assert settings.writes_enabled is True


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("accounts/1/containers/2", "accounts/1/containers/2"),
        (" gtm-abc1234 ", "GTM-ABC1234"),
    ],
)
def test_normalize_container(raw: str, expected: str) -> None:
    assert normalize_container(raw) == expected


@pytest.mark.parametrize(
    "raw",
    ["abc", "accounts/1", "accounts/1/containers/x", "GTM-", "accounts/../containers/2", "123"],
)
def test_normalize_container_rejects_bad_values(raw: str) -> None:
    with pytest.raises(ConfigError):
        normalize_container(raw)


@pytest.mark.parametrize(("raw", "expected"), [("1", True), ("TRUE", True), ("off", False)])
def test_demo_flag(raw: str, expected: bool) -> None:
    assert load_settings({"TAGLINC_GTM_DEMO": raw}).demo is expected


def test_demo_flag_rejects_garbage() -> None:
    with pytest.raises(ConfigError):
        load_settings({"TAGLINC_GTM_DEMO": "maybe"})


@pytest.mark.parametrize("profile", ["../etc", "a b", "-leading", "x" * 65])
def test_profile_name_validated(profile: str) -> None:
    with pytest.raises(ConfigError):
        load_settings({"TAGLINC_GTM_PROFILE": profile})


def test_log_level_validated_and_uppercased() -> None:
    assert load_settings({"TAGLINC_LOG_LEVEL": "debug"}).log_level == "DEBUG"
    with pytest.raises(ConfigError):
        load_settings({"TAGLINC_LOG_LEVEL": "verbose"})


def test_default_container_loaded() -> None:
    settings = load_settings({"TAGLINC_GTM_DEFAULT_CONTAINER": "GTM-XYZ9876"})
    assert settings.default_container == "GTM-XYZ9876"


def test_default_container_error_names_the_variable() -> None:
    with pytest.raises(ConfigError, match="TAGLINC_GTM_DEFAULT_CONTAINER"):
        load_settings({"TAGLINC_GTM_DEFAULT_CONTAINER": "properties/1"})


@pytest.mark.parametrize(
    ("raw", "ok"), [("25", True), ("0", False), ("x", False), ("99999", False)]
)
def test_requests_per_100s(raw: str, ok: bool) -> None:
    env = {"TAGLINC_GTM_REQUESTS_PER_100S": raw}
    if ok:
        assert load_settings(env).requests_per_100s == int(raw)
    else:
        with pytest.raises(ConfigError):
            load_settings(env)
