"""Which key encrypts the replay store: SECRETS_MASTER_KEY, or (development only) the
key derived from SECRET_KEY, matching the API's core/secrets."""

from __future__ import annotations

import base64
import hashlib

import pytest
import replay_store


def _derived(secret: str) -> bytes:
    return base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest())


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("SECRETS_MASTER_KEY", "SECRET_KEY", "ENVIRONMENT"):
        monkeypatch.delenv(name, raising=False)


def test_master_key_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SECRETS_MASTER_KEY", "first-passphrase,second-passphrase")
    monkeypatch.setenv("SECRET_KEY", "s" * 40)
    monkeypatch.setenv("ENVIRONMENT", "development")
    assert replay_store.master_keys() == [
        _derived("first-passphrase"),
        _derived("second-passphrase"),
    ]


def test_development_falls_back_to_secret_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SECRET_KEY", "dev-secret-key-of-reasonable-length")
    monkeypatch.setenv("ENVIRONMENT", "development")
    assert replay_store.master_keys() == [_derived("dev-secret-key-of-reasonable-length")]


@pytest.mark.parametrize("environment", ["production", "staging", ""])
def test_no_fallback_outside_development(monkeypatch: pytest.MonkeyPatch, environment: str) -> None:
    monkeypatch.setenv("SECRET_KEY", "a-secret-key")
    monkeypatch.setenv("ENVIRONMENT", environment)
    assert replay_store.master_keys() == []


def test_explicit_empty_configuration_stays_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SECRET_KEY", "a-secret-key")
    monkeypatch.setenv("ENVIRONMENT", "development")
    assert replay_store.master_keys("") == []
