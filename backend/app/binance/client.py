"""Asks Binance questions. It cannot place an order or move coins.

It can only send GET requests, and only those on the list in endpoints.py. Reading is safe to
repeat, so it tries again by itself when Binance is busy or cannot be reached.
"""

import json
import logging
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import quote, urlencode

import httpx2

from app.binance.endpoints import READ_ONLY, SERVER_TIME, BudgetName, Endpoint
from app.binance.errors import (
    BinanceProblem,
    KeyRefused,
    RequestRefused,
    SlowDown,
    UnexpectedAnswer,
    Unreachable,
)
from app.binance.limits import Pacer
from app.binance.signing import ApiKey
from app.core.clock import from_milliseconds, to_milliseconds
from app.core.settings import AccountKind

# A key only works at its own address: each of the two has its own accounts and its own keys.
ADDRESSES: Mapping[AccountKind, str] = {
    "demo": "https://demo-api.binance.com",
    "real": "https://api.binance.com",
}
# What refuses a key, and where the key may come from instead.
_PLACES: Mapping[AccountKind, tuple[str, str]] = {
    "demo": ("Demo Trading", "your real account"),
    "real": ("Binance", "Demo Trading"),
}
# How long a signed request stays valid, in milliseconds.
VALID_FOR = 10_000
# Seconds to wait before each new try. About a minute and a half in total.
RETRY_AFTER = (1, 5, 20, 60)

_USED_WEIGHT: dict[BudgetName, str] = {
    "trading": "x-mbx-used-weight-1m",
    "wallet": "x-sapi-used-ip-weight-1m",
    "account": "x-sapi-used-uid-weight-1m",
}
# Successful answers from some wallet requests also carry a code.
_SUCCESS = {None, 0, 200, "0", "200", "000000"}
_TEMPORARY = {-1000, -1001, -1006, -1007, -1008, -1016}
_TOO_MANY = {-1003}
_WRONG_TIME = {-1021}
_WRONG_SIGNATURE = {-1022}
_WRONG_KEY = {-1002, -2008, -2014, -2015}


# These would write down the whole address of every request, which includes its signature.
for _name in ("httpx2", "httpcore2"):
    logging.getLogger(_name).setLevel(logging.WARNING)


def new_http(transport: httpx2.BaseTransport | None = None) -> httpx2.Client:
    # Redirects are not followed, so the key can never be sent to another address.
    return httpx2.Client(timeout=30, follow_redirects=False, transport=transport)


class Binance:
    def __init__(
        self,
        account: AccountKind,
        http: httpx2.Client,
        pacer: Pacer,
        now: Callable[[], datetime],
        key: ApiKey | None = None,
        retry_after: Sequence[int] = RETRY_AFTER,
    ) -> None:
        self._account = account
        self._http = http
        self._pacer = pacer
        self._now = now
        self._key = key
        self._retry_after = retry_after
        # How far Binance's clock is ahead of this computer's. Unknown until it is measured.
        self._ahead: timedelta | None = None

    def get(self, endpoint: Endpoint, **params: str | int) -> Any:
        """Numbers with decimals come back as text, so that no digit gets lost."""
        if endpoint not in READ_ONLY:
            raise ValueError(f"{endpoint.path} is not a request this app may send.")
        tries = 0
        while True:
            self._pacer.wait_for_turn(endpoint.budget, endpoint.weight)
            try:
                return self._ask(endpoint, params)
            except Unreachable:
                if tries == len(self._retry_after):
                    raise
                self._pacer.rest(self._retry_after[tries])
                # After a break, or after this computer slept, the clocks can differ again.
                self._ahead = None
            except SlowDown as problem:
                # Binance says how long to wait, but that has been seen to be zero.
                self._pacer.pause(max(problem.seconds, 60 * 2**tries))
                if tries == len(self._retry_after):
                    raise
            tries += 1

    def time(self) -> datetime:
        """The time on Binance's clock, which is the one that all of its records use."""
        return from_milliseconds(self._timestamp())

    def _ask(self, endpoint: Endpoint, params: dict[str, str | int]) -> Any:
        query = urlencode(params)
        headers = {}
        if endpoint.signed:
            if self._key is None:
                raise ValueError(f"{endpoint.path} needs a key.")
            query = urlencode({**params, "recvWindow": VALID_FOR, "timestamp": self._timestamp()})
            query += f"&signature={quote(self._key.sign(query), safe='')}"
            headers["X-MBX-APIKEY"] = self._key.key.get_secret_value()
        try:
            answer = self._http.get(
                f"{ADDRESSES[self._account]}{endpoint.path}?{query}".rstrip("?"), headers=headers
            )
        except httpx2.RequestError as error:
            # Only the kind of error, because the whole error knows the address and the key.
            raise Unreachable(f"Binance did not answer ({type(error).__name__}).") from None
        used = answer.headers.get(_USED_WEIGHT[endpoint.budget], "")
        if used.isdecimal():
            self._pacer.heard(endpoint.budget, int(used))
        return _read(self._account, endpoint, answer)

    def _timestamp(self) -> int:
        if self._ahead is None:
            before = self._now()
            server = self._ask(SERVER_TIME, {})
            after = self._now()
            self._ahead = from_milliseconds(server["serverTime"]) - (before + (after - before) / 2)
        return to_milliseconds(self._now() + self._ahead)


def _read(account: AccountKind, endpoint: Endpoint, answer: httpx2.Response) -> Any:
    status = answer.status_code
    if status in (418, 429):
        wait = answer.headers.get("retry-after", "")
        raise SlowDown(float(wait) if wait.isdecimal() else 0)
    if status == 403:
        # Binance's firewall, which reacts to too many requests as well.
        raise SlowDown(600)
    if status == 451:
        raise Unreachable("Binance does not serve the place this computer connects from.")
    if status >= 500:
        raise Unreachable(f"Binance has a problem on its side (error {status}).")
    try:
        body = json.loads(answer.content, parse_float=str, parse_constant=str)
    except ValueError:
        raise UnexpectedAnswer(f"Binance's answer to {endpoint.path} cannot be read.") from None

    code = body.get("code") if isinstance(body, dict) else None
    if not isinstance(code, int | str | None):
        code = str(code)
    refused = isinstance(body, dict) and body.get("success") is False
    if status == 200 and code in _SUCCESS and not refused:
        return _storable(body)
    message = str(body.get("msg") or body.get("message") or "") if isinstance(body, dict) else ""
    raise _problem(account, status, code, message)


def _problem(account: AccountKind, status: int, code: Any, message: str) -> BinanceProblem:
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


def _storable(value: Any) -> Any:
    """Removes two things that JSON can hold but the database cannot.

    These are the character zero, and half of a character, which is what is left of an emoji after a
    nickname was cut off.
    """
    if isinstance(value, str):
        if value.isascii():
            return value.replace("\0", "")
        return value.replace("\0", "").encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    if isinstance(value, list):
        return [_storable(item) for item in value]
    if isinstance(value, dict):
        return {_storable(name): _storable(item) for name, item in value.items()}
    return value
