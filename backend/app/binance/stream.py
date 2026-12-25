"""Messages from Binance that something happened in your account, such as a trade.

They come over a connection that stays open. All they say to this app is that something happened.
What it was is read in the usual way, so a message that gets lost cannot make the records wrong.
"""

import json
import logging
import secrets
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime
from typing import Any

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


@contextmanager
def listening(account: AccountKind, key: ApiKey, at: datetime) -> Iterator[Hear]:
    """`at` is the time on Binance's clock. Raises a `BinanceProblem` as soon as it is over."""
    try:
        with connect(
            ADDRESSES[account], open_timeout=ANSWER_WITHIN, close_timeout=1, user_agent_header=None
        ) as connection:
            _subscribe(connection, account, key, at)
            yield lambda seconds: _hear(connection, seconds)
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
    event = message.get("event")
    kind = event.get("e") if isinstance(event, dict) else message.get("e")
    if kind in LAST_WORDS:
        raise Unreachable("Binance closed the message stream.")
    return True


def _read(message: str | bytes) -> Mapping[str, Any]:
    try:
        found = json.loads(message)
    except ValueError:
        found = None
    if not isinstance(found, dict):
        raise UnexpectedAnswer("A message from Binance cannot be read.")
    return found
