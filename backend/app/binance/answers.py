"""Turns Binance's answers into data, or into a problem with a message for you."""

import json
from collections.abc import Mapping
from typing import Any

import httpx2

from app.binance.errors import (
    BinanceProblem,
    KeyRefused,
    RequestRefused,
    SlowDown,
    UnexpectedAnswer,
    Unreachable,
)
from app.core.settings import AccountKind

# What refuses a key, and where the key may come from instead.
_PLACES: Mapping[AccountKind, tuple[str, str]] = {
    "demo": ("Demo Trading", "your real account"),
    "real": ("Binance", "Demo Trading"),
}
# Successful answers from some wallet requests also carry a code.
_SUCCESS = {None, 0, 200, "0", "200", "000000"}
_TEMPORARY = {-1000, -1001, -1006, -1007, -1008, -1016}
_TOO_MANY = {-1003}
_WRONG_TIME = {-1021}
_WRONG_SIGNATURE = {-1022}
_WRONG_KEY = {-1002, -2008, -2014, -2015}


def read_answer(account: AccountKind, path: str, answer: httpx2.Response) -> Any:
    """What Binance said, or the problem that it stands for.

    Numbers with decimals stay text, so that no digit gets lost.
    """
    status = answer.status_code
    if (problem := problem_with_status(status, answer.headers)) is not None:
        raise problem
    try:
        body = json.loads(answer.content, parse_float=str, parse_constant=str)
    except ValueError:
        raise UnexpectedAnswer(f"Binance's answer to {path} cannot be read.") from None

    code = body.get("code") if isinstance(body, dict) else None
    if not isinstance(code, int | str | None):
        code = str(code)
    refused = isinstance(body, dict) and body.get("success") is False
    if status == 200 and code in _SUCCESS and not refused:
        return storable(body)
    message = str(body.get("msg") or body.get("message") or "") if isinstance(body, dict) else ""
    raise problem_with_code(account, status, code, message)


def problem_with_status(status: int, headers: Mapping[str, str]) -> BinanceProblem | None:
    """When Binance did not even look at the question."""
    if status in (418, 429):
        wait = headers.get("retry-after", "")
        return SlowDown(float(wait) if wait.isdecimal() else 0)
    if status == 403:
        # Binance's firewall, which reacts to too many requests as well.
        return SlowDown(600)
    if status == 451:
        return Unreachable("Binance does not serve the place this computer connects from.")
    if status >= 500:
        return Unreachable(f"Binance has a problem on its side (error {status}).")
    return None


def problem_with_code(account: AccountKind, status: int, code: Any, message: str) -> BinanceProblem:
    if code in _TOO_MANY:
        return SlowDown(0)
    if code in _TEMPORARY:
        return Unreachable(f"Binance has a problem on its side: {message}")
    if code in _WRONG_TIME:
        return Unreachable("Binance says that this computer's clock is wrong.")
    if code in _WRONG_SIGNATURE:
        return KeyRefused("The API key and the other half of the key do not belong together.")
    if status == 401 or code in _WRONG_KEY:
        here, elsewhere = _PLACES[account]
        return KeyRefused(
            f"{here} does not accept the key. It may be mistyped, deleted, limited to another "
            f'internet address, or a key of {elsewhere}. Binance says: "{message}"'
        )
    return RequestRefused(code if code is not None else status, message or "no reason given")


def storable(value: Any) -> Any:
    """Removes two things that JSON can hold but the database cannot.

    These are the character zero, and half of a character, which is what is left of an emoji after a
    nickname was cut off.
    """
    if isinstance(value, str):
        if value.isascii():
            return value.replace("\0", "")
        return value.replace("\0", "").encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    if isinstance(value, list):
        return [storable(item) for item in value]
    if isinstance(value, dict):
        return {storable(name): storable(item) for name, item in value.items()}
    return value
