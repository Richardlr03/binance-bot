"""Asks Binance questions. It cannot place an order or move coins.

It can only send GET requests, and only those on the list in endpoints.py. Reading is safe to
repeat, so it tries again by itself when Binance is busy or cannot be reached.
"""

import logging
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import httpx2

from app.binance.answers import read_answer
from app.binance.endpoints import READ_ONLY, SERVER_TIME, BudgetName, Endpoint
from app.binance.errors import SlowDown, Unreachable
from app.binance.limits import Pacer
from app.binance.signing import ApiKey, signed
from app.core.clock import from_milliseconds, to_milliseconds
from app.core.settings import AccountKind

# A key only works at its own address: each of the two has its own accounts and its own keys.
ADDRESSES: Mapping[AccountKind, str] = {
    "demo": "https://demo-api.binance.com",
    "real": "https://api.binance.com",
}
# How long a signed request stays valid, in milliseconds.
VALID_FOR = 10_000
# Clocks drift apart, so the difference to Binance's is measured again after a while.
MEASURE_AGAIN = timedelta(minutes=10)
# Seconds to wait before each new try. About a minute and a half in total.
RETRY_AFTER = (1, 5, 20, 60)

_USED_WEIGHT: dict[BudgetName, str] = {
    "trading": "x-mbx-used-weight-1m",
    "wallet": "x-sapi-used-ip-weight-1m",
    "account": "x-sapi-used-uid-weight-1m",
}


# These would write down the whole address of every request, which includes its signature.
for _name in ("httpx2", "httpcore2"):
    logging.getLogger(_name).setLevel(logging.WARNING)


def new_http(transport: httpx2.BaseTransport | None = None, timeout: float = 30) -> httpx2.Client:
    # Redirects are not followed, so the key can never be sent to another address.
    return httpx2.Client(timeout=timeout, follow_redirects=False, transport=transport)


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
        self._measured_at: datetime | None = None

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
                # After a break, or after this computer slept, the clocks can differ again.
                self._ahead = None
                if tries == len(self._retry_after):
                    raise
                self._pacer.rest(self._retry_after[tries])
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
            query = signed(self._key, params, self._timestamp(), VALID_FOR)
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
        return read_answer(self._account, endpoint.path, answer)

    def _timestamp(self) -> int:
        since = self._now() - self._measured_at if self._measured_at else MEASURE_AGAIN
        # A negative time means that this computer's own clock was corrected.
        if self._ahead is None or not timedelta(0) <= since < MEASURE_AGAIN:
            before = self._now()
            server = self._ask(SERVER_TIME, {})
            after = self._now()
            self._ahead = from_milliseconds(server["serverTime"]) - (before + (after - before) / 2)
            self._measured_at = after
        return to_milliseconds(self._now() + self._ahead)
