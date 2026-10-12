"""MEDIALORE_* env vars win; the 1.x ALMANAC_* names keep working."""

from pathlib import Path

import pytest

from config.settings import env_with_legacy

NEW = "MEDIALORE_AUTO_LOGIN_USERNAME"
OLD = "ALMANAC_AUTO_LOGIN_USERNAME"
SUPERVISORD = Path(__file__).resolve().parents[3] / "supervisord.conf"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv(NEW, raising=False)
    monkeypatch.delenv(OLD, raising=False)


def test_new_name_wins(monkeypatch):
    """Test the new name is used when both are set."""
    monkeypatch.setenv(NEW, "new_user")
    monkeypatch.setenv(OLD, "old_user")
    assert env_with_legacy(NEW, OLD) == "new_user"  # noqa: S101


def test_old_name_still_works(monkeypatch):
    """Test the old name alone still sets the value."""
    monkeypatch.setenv(OLD, "old_user")
    assert env_with_legacy(NEW, OLD) == "old_user"  # noqa: S101


def test_neither_set_returns_default():
    """Test the default comes back when neither name is set."""
    assert env_with_legacy(NEW, OLD) is None  # noqa: S101


def test_empty_new_name_falls_back(monkeypatch):
    """Test an empty new value counts as unset."""
    monkeypatch.setenv(NEW, "")
    monkeypatch.setenv(OLD, "old_user")
    assert env_with_legacy(NEW, OLD) == "old_user"  # noqa: S101


def test_supervisord_reads_both_ipv6_names():
    """Test nginx picks the IPv6 config from either variable name."""
    assert (  # noqa: S101
        "${MEDIALORE_IPV6_ENABLED:-${ALMANAC_IPV6_ENABLED:-False}}"
        in SUPERVISORD.read_text()
    )
