"""Connections to Binance that stay open, over which it sends messages by itself.

- **Your account.** All that a message says to this app is that something happened, such as a trade.
  What it was is read in the usual way, so a message that gets lost cannot make the records wrong.
- **Prices.** Binance sends the last price of a trading pair about once a second. Everybody can see
  them, so this needs no key, and the app never sends anything there.
"""

import json
import logging
import secrets
from collections.abc import Callable, Collection, Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import quote

from websockets.exceptions import InvalidStatus, WebSocketException
from websockets.sync.client import ClientConnection, connect

from app.binance.answers import problem_with_code, problem_with_status
from app.binance.client import VALID_FOR
from app.binance.errors import UnexpectedAnswer, Unreachable
from app.binance.signing import ApiKey
from app.core.clock import to_milliseconds
from app.core.settings import AccountKind

ADDRESSES: Mapping[AccountKind, str] = {
    "demo": "wss://demo-ws-api.binance.com/ws-api/v3",
    "real": "wss://ws-api.binance.com/ws-api/v3",
}
PRICES: Mapping[AccountKind, str] = {
    "demo": "wss://demo-stream.binance.com/stream",
    "real": "wss://stream.binance.com:9443/stream",
}
# The only thing this app ever asks for here.
SUBSCRIBE = "userDataStream.subscribe.signature"
# In seconds.
ANSWER_WITHIN = 10
# After these, no more messages come over this connection.
LAST_WORDS = {"eventStreamTerminated", "serverShutdown"}

# Its most detailed messages would include the key.
logging.getLogger("websockets").setLevel(logging.WARNING)

# Waits for a message, at most this many seconds. Returns whether there was one.
type Hear = Callable[[float], bool]
# Waits as long for the next price. Returns the pair and its last price.
type NextPrice = Callable[[float], tuple[str, Decimal] | None]


@contextmanager
def listening(account: AccountKind, key: ApiKey, at: datetime) -> Iterator[Hear]:
    """`at` is the time on Binance's clock. Raises a `BinanceProblem` as soon as it is over."""
    with _connected(ADDRESSES[account]) as connection:
        _subscribe(connection, account, key, at)
        yield lambda seconds: _hear(connection, seconds)


@contextmanager
def prices_of(account: AccountKind, symbols: Collection[str]) -> Iterator[NextPrice]:
    """Of a pair that nobody trades, nothing comes. Ends with a `BinanceProblem` as well."""
    streams = "/".join(f"{quote(symbol.lower())}@miniTicker" for symbol in symbols)
    with _connected(f"{PRICES[account]}?streams={streams}") as connection:
        yield lambda seconds: _next_price(connection, seconds)


@contextmanager
def _connected(address: str) -> Iterator[ClientConnection]:
    try:
        with connect(
            address, open_timeout=ANSWER_WITHIN, close_timeout=1, user_agent_header=None
        ) as connection:
            yield connection
    except InvalidStatus as problem:
        status = problem.response.status_code
        found = problem_with_status(status, problem.response.headers)
        raise found or Unreachable(f"There is no message stream (status {status}).") from None
    except (OSError, WebSocketException) as problem:
        # Only the kind of problem, because the whole one can contain the key.
        raise Unreachable(f"The message stream ended ({type(problem).__name__}).") from None


def _subscribe(
    connection: ClientConnection, account: AccountKind, key: ApiKey, at: datetime
) -> None:
    params: dict[str, str | int] = {
        "apiKey": key.key.get_secret_value(),
        "recvWindow": VALID_FOR,
        "timestamp": to_milliseconds(at),
    }
    # In the order of the names, and not written the way an address is.
    text = "&".join(f"{name}={value}" for name, value in sorted(params.items()))
    number = secrets.token_hex(8)
    question = {"id": number, "method": SUBSCRIBE, "params": params | {"signature": key.sign(text)}}
    connection.send(json.dumps(question))
    answer = _read(connection.recv(timeout=ANSWER_WITHIN))
    if answer.get("id") != number:
        raise UnexpectedAnswer("Binance answered something else than what was asked.")
    status = answer.get("status")
    if status != 200:
        error = answer.get("error")
        error = error if isinstance(error, dict) else {}
        status = status if isinstance(status, int) else 400
        raise problem_with_status(status, {}) or problem_with_code(
            account, status, error.get("code"), str(error.get("msg", ""))
        )


def _hear(connection: ClientConnection, seconds: float) -> bool:
    try:
        message = _read(connection.recv(timeout=seconds))
    except TimeoutError:
        return False
    _kind_of(message, "event")
    return True


def _next_price(connection: ClientConnection, seconds: float) -> tuple[str, Decimal] | None:
    try:
        message = _read(connection.recv(timeout=seconds))
    except TimeoutError:
        return None
    if _kind_of(message, "data") != "24hrMiniTicker":
        return None
    try:
        symbol, price = str(message["data"]["s"]), Decimal(message["data"]["c"])
    except (InvalidOperation, KeyError, TypeError, ValueError):
        raise UnexpectedAnswer("A price from Binance cannot be read.") from None
    return (symbol, price) if price.is_finite() and price > 0 else None


def _kind_of(message: Mapping[str, Any], inside: str) -> Any:
    """What a message is about. Binance wraps most of them, but not all."""
    event = message.get(inside)
    kind = event.get("e") if isinstance(event, dict) else message.get("e")
    if kind in LAST_WORDS:
        raise Unreachable("Binance closed the message stream.")
    return kind


def _read(message: str | bytes) -> Mapping[str, Any]:
    try:
        found = json.loads(message)
    except ValueError:
        found = None
    if not isinstance(found, dict):
        raise UnexpectedAnswer("A message from Binance cannot be read.")
    return found
