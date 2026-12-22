"""Secrets must not reach the logs, even by accident."""

import logging
import sys

import pytest

from app.core.logs import SafeFormatter, hide_secrets
from app.core.settings import Settings

KEY = "vmPUZE6mv9SD5VNHk4HlWFsOr6aKE2zvsw0MuIgwCIPy6utIco14y7Ju91duEh8A"  # pragma: allowlist secret


@pytest.mark.parametrize(
    "line",
    [
        "postgresql+psycopg://bot:s3cret-value@127.0.0.1:5433/x",  # pragma: allowlist secret
        "password=s3cret-value",
        '{"password": "s3cret-value", "username": "a"}',
        "GET /api/v3/account?timestamp=1&signature=s3cret-value",
        "X-MBX-APIKEY: s3cret-value",
        "api_key='s3cret-value'",
        "session_token=s3cret-value;",
    ],
)
def test_named_secrets_are_hidden(line: str) -> None:
    cleaned = hide_secrets(line)
    assert "s3cret-value" not in cleaned
    assert "[hidden]" in cleaned


def test_binance_keys_are_hidden_anywhere() -> None:
    assert hide_secrets(f"unexpected answer for {KEY}.") == "unexpected answer for [hidden]."


@pytest.mark.parametrize(
    "line",
    [
        "Placed order bot-3f2a1c for BTCUSDT at 61234.50",
        "GET /api/sessions 200",
        "Account created",
    ],
)
def test_ordinary_lines_are_unchanged(line: str) -> None:
    assert hide_secrets(line) == line


def test_error_traces_are_cleaned() -> None:
    try:
        raise ValueError(f"bad key {KEY}")
    except ValueError:
        record = logging.LogRecord("x", logging.ERROR, "", 0, "Failed", None, sys.exc_info())
    assert KEY not in SafeFormatter().format(record)


def test_settings_do_not_print_secrets(settings: Settings) -> None:
    printed = f"{settings!r} {settings}"
    assert settings.secret_key.get_secret_value() not in printed
    assert settings.database_url.get_secret_value() not in printed
