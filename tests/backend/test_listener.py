"""The messages from Binance: the connection itself, and what the sync program does with them."""

import hmac
import json
import logging
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy import select
from websockets.datastructures import Headers
from websockets.http11 import Request, Response
from websockets.sync.server import ServerConnection, serve

from app.binance import stream
from app.binance.errors import (
    BinanceProblem,
    KeyRefused,
    RequestRefused,
    SlowDown,
    UnexpectedAnswer,
    Unreachable,
)
from app.binance.limits import Pacer
from app.binance.signing import ApiKey, hmac_key
from app.binance.stream import Hear, listening
from app.core.models import Program
from app.core.settings import AccountKind, WorkerSettings
from app.portfolio.connection import disconnect
from app.portfolio.listener import Listener
from app.portfolio.models import ExchangeAccount, SyncRun
from conftest import Only
from owner import Clock, Owner
from stand_in import Customer

NOW = datetime(2026, 3, 2, 9, tzinfo=UTC)
KEY, SECRET = "k" * 64, "s" * 64

type Say = Callable[[ServerConnection, dict[str, Any]], None]


# --- The connection ---


@contextmanager
def binance(
    monkeypatch: pytest.MonkeyPatch, say: Say, refuse: Response | None = None
) -> Iterator[list[dict[str, Any]]]:
    """A server on this computer that talks like Binance. Returns what it was asked."""
    asked: list[dict[str, Any]] = []

    def handle(connection: ServerConnection) -> None:
        question = json.loads(connection.recv())
        asked.append(question)
        say(connection, question)

    def first(_: ServerConnection, __: Request) -> Response | None:
        return refuse

    with serve(handle, "127.0.0.1", 0, process_request=first) as server:
        port = server.socket.getsockname()[1]
        monkeypatch.setitem(stream.ADDRESSES, "demo", f"ws://127.0.0.1:{port}")
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            yield asked
        finally:
            server.shutdown()
            thread.join()


def a_key() -> ApiKey:
    return hmac_key(SecretStr(KEY), SecretStr(SECRET))


def yes(connection: ServerConnection, question: dict[str, Any]) -> None:
    result = {"subscriptionId": 0}
    connection.send(json.dumps({"id": question["id"], "status": 200, "result": result}))


def event(kind: str) -> str:
    return json.dumps({"subscriptionId": 0, "event": {"e": kind, "E": 1}})


def test_messages_of_your_account(monkeypatch: pytest.MonkeyPatch) -> None:
    def say(connection: ServerConnection, question: dict[str, Any]) -> None:
        yes(connection, question)
        connection.send(event("executionReport"))
        connection.send(event("outboundAccountPosition"))
        connection.recv()

    with binance(monkeypatch, say) as asked, listening("demo", a_key(), NOW) as hear:
        assert [hear(5), hear(5), hear(0.05)] == [True, True, False]
    [question] = asked
    assert question["method"] == "userDataStream.subscribe.signature"
    params = question["params"]
    assert (params["apiKey"], params["timestamp"]) == (KEY, int(NOW.timestamp() * 1000))
    # As Binance's documentation says: in the order of the names, without the signature.
    text = f"apiKey={KEY}&recvWindow=10000&timestamp={params['timestamp']}"
    assert params["signature"] == hmac.new(SECRET.encode(), text.encode(), sha256).hexdigest()


@pytest.mark.parametrize("last", ["eventStreamTerminated", "serverShutdown"])
def test_binance_ends_the_stream(monkeypatch: pytest.MonkeyPatch, last: str) -> None:
    def say(connection: ServerConnection, question: dict[str, Any]) -> None:
        yes(connection, question)
        connection.send(event(last))
        connection.recv()

    with (
        binance(monkeypatch, say),
        pytest.raises(Unreachable, match="Binance closed the message stream"),
        listening("demo", a_key(), NOW) as hear,
    ):
        hear(5)


def test_a_connection_that_breaks(monkeypatch: pytest.MonkeyPatch) -> None:
    with (
        binance(monkeypatch, yes),
        pytest.raises(Unreachable, match="The message stream ended"),
        listening("demo", a_key(), NOW) as hear,
    ):
        hear(5)


def test_nobody_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    with binance(monkeypatch, yes):
        pass
    with pytest.raises(Unreachable), listening("demo", a_key(), NOW):
        pass


@pytest.mark.parametrize(
    ("status", "error", "expected"),
    [
        (401, {"code": -2015, "msg": "Invalid API-key, IP, or permissions."}, KeyRefused),
        (400, {"code": -1022, "msg": "Signature is not valid."}, KeyRefused),
        (400, {"code": -1100, "msg": "Illegal characters."}, RequestRefused),
        (429, {"code": -1003, "msg": "Too much request weight used."}, SlowDown),
        (500, None, Unreachable),
    ],
)
def test_binance_says_no(
    monkeypatch: pytest.MonkeyPatch,
    status: int,
    error: Any,
    expected: type[BinanceProblem],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)

    def say(connection: ServerConnection, question: dict[str, Any]) -> None:
        connection.send(json.dumps({"id": question["id"], "status": status, "error": error}))

    with (
        binance(monkeypatch, say),
        pytest.raises(expected) as problem,
        listening("demo", a_key(), NOW),
    ):
        pass
    said = [str(problem.value), *(r.getMessage() for r in caplog.records if "client" in r.name)]
    assert KEY not in "".join(said)


@pytest.mark.parametrize("answer", ["not json", "[]", '{"id": "another", "status": 200}'])
def test_an_answer_that_cannot_be_read(monkeypatch: pytest.MonkeyPatch, answer: str) -> None:
    with (
        binance(monkeypatch, lambda connection, _: connection.send(answer)),
        pytest.raises(UnexpectedAnswer),
        listening("demo", a_key(), NOW),
    ):
        pass


def test_too_many_connections(monkeypatch: pytest.MonkeyPatch) -> None:
    refuse = Response(429, "Too Many Requests", Headers({"Retry-After": "120"}), b"")
    with (
        binance(monkeypatch, yes, refuse),
        pytest.raises(SlowDown) as problem,
        listening("demo", a_key(), NOW),
    ):
        pass
    assert problem.value.seconds == 120


# --- What the sync program does with it ---

type Message = bool | BinanceProblem | Callable[[], bool]


class Script(threading.Event):
    """Says what Binance sends, second by second, and ends the listener after the last one."""

    def __init__(self, clock: Clock, *messages: Message) -> None:
        super().__init__()
        self.clock = clock
        self.messages = list(messages)
        self.opened: list[datetime] = []

    @contextmanager
    def listen(self, _: AccountKind, __: ApiKey, ___: datetime) -> Iterator[Hear]:
        if self.messages and isinstance(self.messages[0], BinanceProblem):
            raise self._next()
        self.opened.append(self.clock.now)
        yield self.hear

    def _next(self) -> Any:
        found = self.messages.pop(0)
        if not self.messages:
            self.set()
        return found

    def hear(self, seconds: float) -> bool:
        self.clock.advance(seconds=seconds)
        found = self._next()
        if isinstance(found, BinanceProblem):
            raise found
        return found if isinstance(found, bool) else found()

    def wait(self, timeout: float | None = None) -> bool:
        """Between two tries. The listener does not wait while it has a connection."""
        self.clock.advance(seconds=timeout or 0)
        return self.is_set()


@pytest.fixture
def me(owner: Owner, only: Only) -> Customer:
    only("orders", "trades")
    me = owner.open_account(1)
    me.set_funds(USDT="1000")
    owner.connect(me)
    return me


@pytest.fixture
def listen(owner: Owner, worker_settings: WorkerSettings) -> Callable[[Script], None]:
    def listen(script: Script) -> None:
        clock = owner.clock

        def wait(seconds: float) -> None:
            clock.advance(seconds=max(seconds, 0))

        listener = Listener(
            owner.kind,
            owner.database,
            worker_settings.sealing_private_key,
            owner.stand_in.http,
            Pacer(lambda: clock.now.timestamp(), wait),
            lambda: clock.now,
            script.listen,
        )
        listener.run(script)

    return listen


def runs(owner: Owner) -> list[SyncRun]:
    with owner.database() as db:
        return list(db.scalars(select(SyncRun).order_by(SyncRun.id)))


def shown(owner: Owner) -> Program:
    with owner.database() as db:
        return db.get_one(Program, "listener")


def event_at(owner: Owner) -> datetime | None:
    with owner.database() as db:
        return db.scalars(select(ExchangeAccount)).one().event_at


def test_a_message_starts_a_sync(
    owner: Owner, me: Customer, listen: Callable[[Script], None]
) -> None:
    began = owner.clock.now
    script = Script(owner.clock, False, False, False)
    listen(script)
    # The first one, because nobody listened before.
    assert [run.trigger for run in runs(owner)] == ["first", "event"]
    owner.work()
    when = owner.clock.now + timedelta(seconds=2)
    listen(Script(owner.clock, False, False, True, True, True, False))
    found = runs(owner)
    assert [run.trigger for run in found] == ["first", "event", "event"]
    at = event_at(owner)
    assert at is not None
    assert at > when > began
    assert shown(owner).problem is None


def test_a_message_during_a_sync_starts_another_one(
    owner: Owner, me: Customer, listen: Callable[[Script], None]
) -> None:
    listen(Script(owner.clock, False, False, False))

    def running() -> bool:
        with owner.database.begin() as db:
            db.scalars(
                select(SyncRun).order_by(SyncRun.id.desc()).limit(1)
            ).one().status = "running"
        return True

    def finished() -> bool:
        assert len(runs(owner)) == 2
        owner.work()
        return False

    listen(Script(owner.clock, running, False, False, False, finished, False, False))
    assert [run.status for run in runs(owner)] == ["finished", "finished", "waiting"]


def test_without_messages_the_balances_are_compared(
    owner: Owner, me: Customer, listen: Callable[[Script], None]
) -> None:
    no = KeyRefused("Binance sends no messages for this key.")

    class Quiet(Script):
        """Nothing is heard, so only the clock ends it."""

        trade_at = owner.clock.now + timedelta(minutes=1)
        end = owner.clock.now + timedelta(minutes=2)

        def wait(self, timeout: float | None = None) -> bool:
            now = self.clock.advance(seconds=timeout or 0)
            if now >= self.trade_at and not me.trades:
                me.trade(("BTC", "USDT"), "BUY", "0.001", "50000", now, fee=("0", "USDT"))
            if runs(owner)[-1].status == "waiting":
                owner.work()
            if now >= self.end:
                self.set()
            return self.is_set()

    asked = len(owner.stand_in.asked)
    listen(Quiet(owner.clock, no, False))
    # Once at the beginning, because nobody looked before, and once after the trade.
    assert [run.trigger for run in runs(owner)] == ["first", "event", "event"]
    assert shown(owner).problem == "Binance sends no messages for this key."
    looks = [path for path, _ in owner.stand_in.asked[asked:]].count("/api/v3/account")
    # Every ten seconds. Every sync looks as well.
    assert 10 <= looks <= 20


def test_it_connects_again_after_growing_pauses(
    owner: Owner, me: Customer, listen: Callable[[Script], None]
) -> None:
    gone = [Unreachable("The message stream ended.") for _ in range(4)]
    script = Script(owner.clock, *gone, False, True, gone[0], False, False)
    listen(script)
    first, second = script.opened
    assert (second - first).total_seconds() < 6
    assert owner.count(SyncRun) == 2
    assert shown(owner).problem is None


def test_it_ends_when_you_disconnect(
    owner: Owner, me: Customer, listen: Callable[[Script], None]
) -> None:
    def leave() -> bool:
        with owner.database.begin() as db:
            disconnect(db, owner.kind, owner.clock.now, actor="tester")
        return True

    script = Script(owner.clock, False, leave, False)

    class Ends(Script):
        def wait(self, timeout: float | None = None) -> bool:
            self.set()
            return True

    ending = Ends(owner.clock, *script.messages)
    listen(ending)
    # The last message was not waited for any more.
    assert len(ending.messages) == 1
