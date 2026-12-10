"""Shared test isolation: no test may touch the real OS keyring or user config dir."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import keyring
import keyring.backend
import keyring.errors
import pytest

# Fake values shaped like real Google credentials. They are canaries: tests assert
# they never appear in output, logs or MCP responses. They are not real secrets.
CANARY_REFRESH = "1//0CANARYrefreshTOKENmustNEVERleak-xyz"
CANARY_CLIENT_SECRET = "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eak"
CANARY_CLIENT_ID = "1234567890-canary.apps.googleusercontent.com"

READ_TOOLS = frozenset(
    {
        "gtm_server_info",
        "gtm_list_accounts",
        "gtm_list_containers",
        "gtm_get_container",
        "gtm_list_workspaces",
        "gtm_get_workspace_status",
        "gtm_list_tags",
        "gtm_list_triggers",
        "gtm_list_variables",
        "gtm_list_built_in_variables",
        "gtm_list_folders",
        "gtm_list_templates",
        "gtm_get_tag",
        "gtm_get_trigger",
        "gtm_get_variable",
        "gtm_list_versions",
        "gtm_get_version",
        "gtm_get_live_version",
    }
)
ANALYZE_TOOLS = frozenset(
    {
        "gtm_audit_ga4",
        "gtm_audit_google_ads",
        "gtm_audit_meta_pixel",
        "gtm_detect_duplicates",
        "gtm_detect_missing",
        "gtm_consent_audit",
        "gtm_validate_container",
        "gtm_container_health",
        "gtm_compare_versions",
    }
)
CREATE_TOOLS = frozenset(
    {"gtm_create_workspace", "gtm_create_tag", "gtm_create_trigger", "gtm_create_variable"}
)
UPDATE_TOOLS = frozenset({"gtm_update_tag", "gtm_update_trigger", "gtm_update_variable"})
DELETE_TOOLS = frozenset({"gtm_delete_tag", "gtm_delete_trigger", "gtm_delete_variable"})
PUBLISH_TOOLS = frozenset({"gtm_create_version", "gtm_publish_version"})
DEFAULT_TOOLS = READ_TOOLS | ANALYZE_TOOLS


class FakeKeyring(keyring.backend.KeyringBackend):
    priority = 1

    def __init__(self) -> None:
        super().__init__()
        self.items: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.items.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.items[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        try:
            del self.items[(service, username)]
        except KeyError:
            raise keyring.errors.PasswordDeleteError("not found") from None


@pytest.fixture(autouse=True)
def fake_keyring() -> Iterator[FakeKeyring]:
    previous = keyring.get_keyring()
    fake = FakeKeyring()
    keyring.set_keyring(fake)
    try:
        yield fake
    finally:
        keyring.set_keyring(previous)


@dataclass
class FakeDialog:
    """Stands in for the native approval dialog so tests never open a real window."""

    answer: str = "approved"
    asked: list[tuple[str, str]] = field(default_factory=list)

    def ask(self, title: str, message: str) -> str:
        self.asked.append((title, message))
        return self.answer


@pytest.fixture(autouse=True)
def dialog(monkeypatch: pytest.MonkeyPatch) -> FakeDialog:
    fake = FakeDialog()
    monkeypatch.setattr(
        "taglinc_gtm_mcp.safety.approval.DialogApprover.ask",
        lambda self, title, message: fake.ask(title, message),
    )
    return fake


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    for name in (
        "TAGLINC_GTM_CAPABILITIES",
        "TAGLINC_GTM_PROFILE",
        "TAGLINC_GTM_DEMO",
        "TAGLINC_GTM_DEFAULT_CONTAINER",
        "TAGLINC_GTM_REQUESTS_PER_100S",
        "TAGLINC_GTM_CREDENTIAL_STORE",
        "TAGLINC_LOG_LEVEL",
        "TAGLINC_GTM_WRITE_APPROVAL",
    ):
        monkeypatch.delenv(name, raising=False)
    config_dir = tmp_path / "config"
    monkeypatch.setenv("TAGLINC_GTM_CONFIG_DIR", str(config_dir))
    # Make sure no real Google ADC is picked up by accident.
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(tmp_path / "no-adc.json"))
    return config_dir


@pytest.fixture
def client_secrets_file(tmp_path: Path) -> Path:
    path = tmp_path / "client_secret.json"
    installed = {
        "client_id": CANARY_CLIENT_ID,
        "client_secret": CANARY_CLIENT_SECRET,
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
        "redirect_uris": ["http://localhost"],
    }
    path.write_text(json.dumps({"installed": installed}), encoding="utf-8")
    return path
