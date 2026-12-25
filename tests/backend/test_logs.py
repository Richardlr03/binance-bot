"""Secrets must not reach the logs, even by accident, and nothing may bury what matters there."""

import logging
import sys
import threading
import time
from typing import Any

import httpx2
import pytest
import uvicorn

from app.core.logs import SafeFormatter, hide_secrets, is_worth_a_line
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


async def _answer(scope: Any, _: Any, send: Any) -> None:
    """With the status that the address asks for."""
    await send({"type": "http.response.start", "status": int(scope["path"][1:]), "headers": []})
    await send({"type": "http.response.body", "body": b""})


def test_an_open_page_does_not_fill_the_log(caplog: pytest.LogCaptureFixture) -> None:
    """With the real web server, because it decides what a line about a request consists of."""
    lines = logging.getLogger("uvicorn.access")
    server = uvicorn.Server(uvicorn.Config(_answer, port=0, lifespan="off", log_config=None))
    thread = threading.Thread(target=server.run)
    lines.addFilter(is_worth_a_line)
    try:
        with caplog.at_level(logging.INFO):
            thread.start()
            while thread.is_alive() and not server.started:
                time.sleep(0.01)
            port = server.servers[0].sockets[0].getsockname()[1]
            with httpx2.Client(base_url=f"http://127.0.0.1:{port}") as page:
                for method, path in [("GET", "/200"), ("POST", "/200"), ("GET", "/500")]:
                    page.request(method, path)
            server.should_exit = True
            thread.join()
    finally:
        lines.removeFilter(is_worth_a_line)
    logged = [record.getMessage() for record in caplog.records if record.name == lines.name]
    assert [line.split('"', 1)[1] for line in logged] == [
        'POST /200 HTTP/1.1" 200',
        'GET /500 HTTP/1.1" 500',
    ]
