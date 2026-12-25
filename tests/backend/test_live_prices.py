"""The prices of now: the connection for them, and how messages and questions work together."""

import json
import logging
import threading
from collections.abc import Callable, Collection, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from datetime import datetime, timedelta
from decimal import Decimal
from itertools import pairwise
from typing import Any

import httpx2
import pytest
from sqlalchemy.exc import OperationalError
from websockets.datastructures import Headers
from websockets.http11 import Response
from websockets.sync.server import ServerConnection

from app.binance import stream
from app.binance.errors import BinanceProblem, SlowDown, UnexpectedAnswer, Unreachable
from app.binance.limits import Pacer
from app.binance.stream import NextPrice, prices_of
from app.core.settings import AccountKind
from app.portfolio import live_prices
from app.portfolio.live_prices import LivePrices
from app.portfolio.prices import load_current
from conftest import Only
from owner import Clock, Owner
from sockets import open_server
from stand_in import Customer, StandIn

D = Decimal


# --- The connection ---


@contextmanager
def binance(
    monkeypatch: pytest.MonkeyPatch, *messages: Any, refuse: Response | None = None
) -> Iterator[list[str | bytes]]:
    """Sends these messages. Returns which address was asked for, and everything the app sent."""
    asked: list[str | bytes] = []

    def talk(connection: ServerConnection) -> None:
        assert connection.request is not None
        asked.append(connection.request.path)
        for message in messages:
            connection.send(message if isinstance(message, str) else json.dumps(message))
        asked.extend(connection)

    with open_server(talk, refuse) as address:
        monkeypatch.setitem(stream.PRICES, "demo", f"{address}/stream")
        yield asked


def message(symbol: str, last: str) -> dict[str, Any]:
    """With the fields that Binance's documentation lists."""
    day = {"o": "0.0010", "h": "0.0025", "l": "0.0010", "v": "10000", "q": "18"}
    data = {"e": "24hrMiniTicker", "E": 1672515782136, "s": symbol, "c": last, **day}
    return {"stream": f"{symbol.lower()}@miniTicker", "data": data}


def test_prices_as_binance_sends_them(monkeypatch: pytest.MonkeyPatch) -> None:
    messages = (
        message("BTCUSDT", "97000.12000000"),
        # Something else, and a pair that was never traded.
        {"result": None, "id": 1},
        message("NEWUSDT", "0.00000000"),
        message("ETHUSDT", "4000"),
    )
    with (
        binance(monkeypatch, *messages) as asked,
        # Demo Trading has a pair with such a name.
        prices_of("demo", ["BTCUSDT", "币USDT"]) as next_price,
    ):
        found = [next_price(5) for _ in messages]
        assert next_price(0.05) is None
    assert found == [("BTCUSDT", D("97000.12")), None, None, ("ETHUSDT", D(4000))]
    # Everything is in the address. The app never sends anything.
    assert asked == ["/stream?streams=btcusdt@miniTicker/%E5%B8%81usdt@miniTicker"]


@pytest.mark.parametrize(
    ("last", "expected"),
    [
        ({"stream": "btcusdt@miniTicker", "data": {"e": "serverShutdown"}}, Unreachable),
        ({"e": "serverShutdown", "E": 1}, Unreachable),
        ("not json", UnexpectedAnswer),
        (message("BTCUSDT", "much"), UnexpectedAnswer),
        ({"data": {"e": "24hrMiniTicker", "s": "BTCUSDT"}}, UnexpectedAnswer),
    ],
)
def test_a_message_that_ends_the_connection(
    monkeypatch: pytest.MonkeyPatch, last: Any, expected: type[BinanceProblem]
) -> None:
    with (
        binance(monkeypatch, last),
        pytest.raises(expected),
        prices_of("demo", ["BTCUSDT"]) as next_price,
    ):
        next_price(5)


def test_a_connection_that_breaks(monkeypatch: pytest.MonkeyPatch) -> None:
    with open_server(lambda _: None) as address:
        monkeypatch.setitem(stream.PRICES, "demo", address)
        with (
            pytest.raises(Unreachable, match="The message stream ended"),
            prices_of("demo", ["BTCUSDT"]) as next_price,
        ):
            next_price(5)


@pytest.mark.parametrize(
    ("status", "expected"),
    [(414, Unreachable), (429, SlowDown), (503, Unreachable)],
)
def test_binance_opens_no_connection(
    monkeypatch: pytest.MonkeyPatch, status: int, expected: type[BinanceProblem]
) -> None:
    refuse = Response(status, "No", Headers({"Retry-After": "120"}), b"")
    with (
        binance(monkeypatch, refuse=refuse),
        pytest.raises(expected),
        prices_of("demo", ["BTCUSDT"]),
    ):
        pass


# --- What the sync program does with it ---

# A price, or something else that happens at that moment.
type Message = tuple[str, str] | BinanceProblem | Callable[[], object]


class Passing(threading.Event):
    """Moves the clock instead of waiting, and is set after some seconds."""

    def __init__(self, clock: Clock, seconds: float, each: Callable[[], object] = bool) -> None:
        super().__init__()
        self.clock = clock
        self.began = clock.now
        self.ends_at = clock.now + timedelta(seconds=seconds)
        self.each = each

    def wait(self, timeout: float | None = None) -> bool:
        self.move(self.clock.now + timedelta(seconds=timeout or 0))
        self.each()
        return self.is_set()

    def move(self, to: datetime) -> None:
        self.clock.now = to
        if to >= self.ends_at:
            self.set()


class Feed(Passing):
    """Says what Binance sends in which second. Nobody hears it without a connection."""

    def __init__(
        self,
        clock: Clock,
        seconds: float,
        messages: Mapping[float, Message],
        refusals: Collection[BinanceProblem],
    ) -> None:
        super().__init__(clock, seconds)
        self.messages = [
            (self.began + timedelta(seconds=second), what)
            for second, what in sorted(messages.items())
        ]
        self.refusals = list(refusals)
        # The second in which each connection was asked for, and the pairs.
        self.opened: list[tuple[int, tuple[str, ...]]] = []

    @contextmanager
    def listen(self, _: AccountKind, pairs: Collection[str]) -> Iterator[NextPrice]:
        self.opened.append((int((self.clock.now - self.began).total_seconds()), tuple(pairs)))
        if self.refusals:
            raise self.refusals.pop(0)
        while self.messages and self.messages[0][0] < self.clock.now:
            self.messages.pop(0)
        yield self.next_price

    def next_price(self, seconds: float) -> tuple[str, Decimal] | None:
        until = self.clock.now + timedelta(seconds=seconds)
        if not self.messages or self.messages[0][0] > until:
            self.move(until)
            return None
        at, what = self.messages.pop(0)
        self.move(max(at, self.clock.now))
        if isinstance(what, BinanceProblem):
            raise what
        if isinstance(what, tuple):
            return what[0], Decimal(what[1])
        what()
        return None


class Program:
    """The part of the sync program that this is about, with messages from a script."""

    def __init__(self, owner: Owner) -> None:
        self.owner = owner
        self.clock = clock = owner.clock

        def wait(seconds: float) -> None:
            clock.advance(seconds=max(seconds, 0))

        self.prices = owner.worker.prices = LivePrices(
            owner.kind,
            owner.database,
            owner.stand_in.http,
            Pacer(lambda: clock.now.timestamp(), wait),
            lambda: clock.now,
            self.listen,
        )
        self.feed = Feed(clock, 0, {}, ())

    def listen(
        self, kind: AccountKind, pairs: Collection[str]
    ) -> AbstractContextManager[NextPrice]:
        return self.feed.listen(kind, pairs)

    def hear(
        self,
        seconds: float,
        messages: Mapping[float, Message],
        refusals: Collection[BinanceProblem] = (),
    ) -> Feed:
        self.feed = Feed(self.clock, seconds, messages, refusals)
        self.prices.keep_listening(self.feed)
        return self.feed

    def ask_if_it_is_time(self) -> None:
        self.prices.keep_asking(Passing(self.clock, 0.1))

    def saved(self) -> dict[str, Decimal | None]:
        with self.owner.database() as db:
            return {coin: row.usdt for coin, row in load_current(db, self.owner.kind).items()}

    def saved_at(self) -> dict[str, float]:
        """How many seconds ago."""
        with self.owner.database() as db:
            rows = load_current(db, self.owner.kind)
        return {coin: (self.clock.now - row.at).total_seconds() for coin, row in rows.items()}

    def questions(self) -> int:
        return self.owner.stand_in.paths().count("/api/v3/ticker/price")


@pytest.fixture
def me(owner: Owner, stand_in: StandIn, clock: Clock, only: Only) -> Customer:
    """NEW has no pair with USDT, only one with Bitcoin. For TRY it is the other way round."""
    only("deposits")
    since = clock.now - timedelta(days=9)
    for pair, price in (
        (("BTC", "USDT"), "64000"),
        (("NEW", "BTC"), "0.001"),
        (("USDT", "TRY"), "40"),
        (("SOL", "USDT"), "200"),
    ):
        stand_in.set_prices(stand_in.add_pair(*pair), {since: price})
    me = owner.open_account(1)
    me.set_funds(USDT="1000", BTC="1", NEW="5", TRY="4000")
    return me


@pytest.fixture
def program(owner: Owner, me: Customer) -> Program:
    program = Program(owner)
    owner.connect(me)
    program.prices.ask()
    assert program.saved() == {"BTC": 64000, "NEW": 64, "TRY": D("0.025")}
    return program


def test_prices_come_by_message(program: Program) -> None:
    seen: list[dict[str, Decimal | None]] = []
    ages: list[dict[str, float]] = []

    def look() -> None:
        seen.append(program.saved())
        ages.append(program.saved_at())

    asked = program.questions()
    feed = program.hear(
        5,
        {
            1: ("BTCUSDT", "65000"),
            1.1: ("USDTTRY", "50"),
            2: look,
            3: ("NEWBTC", "0.002"),
            4: look,
        },
    )
    assert feed.opened == [(0, ("BTCUSDT", "NEWBTC", "USDTTRY"))]
    assert seen == [
        # What leads over Bitcoin moves with it.
        {"BTC": 65000, "NEW": 65, "TRY": D("0.02")},
        {"BTC": 65000, "NEW": 130, "TRY": D("0.02")},
    ]
    # The first two came together, so they were saved together, and soon.
    assert ages[0]["BTC"] == ages[0]["TRY"] >= 0.6
    assert ages[1]["NEW"] >= 0.6
    assert program.questions() == asked


def test_the_newest_price_of_every_pair_counts(program: Program, stand_in: StandIn) -> None:
    def while_the_question_is_on_its_way(*_: object) -> None:
        program.hear(1, {0: ("BTCUSDT", "66000")})

    stand_in.interfere = while_the_question_is_on_its_way
    program.prices.ask()
    assert program.saved() == {"BTC": 66000, "NEW": 66, "TRY": D("0.025")}
    # The next answer is newer than that message.
    stand_in.interfere = lambda *_: None
    program.prices.ask()
    assert program.saved() == {"BTC": 64000, "NEW": 64, "TRY": D("0.025")}
    # When a message got lost, an answer puts it right, also for what comes after it.
    program.hear(1, {0: ("NEWBTC", "0.002")})
    stand_in.set_prices(("NEW", "BTC"), {program.clock.now - timedelta(days=1): "0.003"})
    program.prices.ask()
    program.hear(1, {0: ("BTCUSDT", "65000")})
    assert program.saved() == {"BTC": 65000, "NEW": 195, "TRY": D("0.025")}


def test_the_messages_are_enough_when_nobody_answers(
    program: Program, owner: Owner, stand_in: StandIn, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    # As after a new start, when nothing is known yet.
    program = Program(owner)
    stand_in.interfere = lambda *_: httpx2.Response(503)
    program.prices.keep_asking(Passing(program.clock, 60))
    before = program.saved()
    program.hear(1, {0: ("BTCUSDT", "65000")})
    # The other half of its way is not known yet.
    assert program.saved() == before | {"BTC": 65000}
    program.hear(1, {0: ("NEWBTC", "0.002")})
    assert program.saved() == before | {"BTC": 65000, "NEW": 130}
    stand_in.interfere = lambda *_: None
    program.prices.keep_asking(Passing(program.clock, 60))
    said = [record.getMessage() for record in caplog.records if "live_prices" in record.name]
    assert said == [
        "The current prices could not be read. Binance has a problem on its side (error 503).",
        "The current prices can be read again",
    ]


def test_how_often_it_asks(program: Program, stand_in: StandIn, clock: Clock) -> None:
    began, asked = clock.now, [0.0]
    stand_in.interfere = lambda *_: asked.append((clock.now - began).total_seconds())

    def hear_something() -> None:
        if (clock.now - began).total_seconds() < 60:
            program.hear(0.3, {0: ("BTCUSDT", "64000")})

    program.prices.keep_asking(Passing(clock, 100, each=hear_something))
    gaps = {after: after - before for before, after in pairwise(asked)}
    while_it_hears = [gap for after, gap in gaps.items() if after < 60]
    assert len(while_it_hears) == 5
    assert all(10 <= gap < 10.5 for gap in while_it_hears)
    # Five seconds after the last message, it no longer relies on them.
    first = min(after for after in asked if after > 60)
    assert 60 < first < 65.5
    alone = [gap for after, gap in gaps.items() if after > first]
    assert len(alone) >= 16
    assert all(2 <= gap < 2.2 for gap in alone)
    # When this computer's clock is corrected, it does not wait for the time that is gone.
    clock.advance(hours=-1)
    count = len(asked)
    program.ask_if_it_is_time()
    assert len(asked) == count + 1


def test_it_asks_at_once_when_the_connection_ends(program: Program) -> None:
    asked = program.questions()
    program.hear(5, {4: ("BTCUSDT", "65000")})
    program.ask_if_it_is_time()
    assert program.questions() == asked
    program.hear(2, {1: Unreachable("The message stream ended.")})
    program.ask_if_it_is_time()
    assert program.questions() == asked + 1


def test_it_listens_to_what_you_have_now(
    program: Program, owner: Owner, me: Customer, clock: Clock
) -> None:
    def buy() -> None:
        me.set_funds(USDT="800", BTC="1", NEW="5", SOL="1")
        owner.sync()
        # The last question was a moment ago, but a sync was finished since then.
        program.ask_if_it_is_time()
        assert program.saved() == {"BTC": 64000, "NEW": 64, "SOL": 200}

    def leave() -> None:
        owner.disconnect()
        program.prices.ask()

    feed = program.hear(
        30,
        {
            1: ("BTCUSDT", "65000"),
            3: buy,
            20: ("SOLUSDT", "210"),
            22: leave,
            25: ("BTCUSDT", "1"),
        },
    )
    pairs = [pairs for _, pairs in feed.opened]
    assert pairs == [
        ("BTCUSDT", "NEWBTC", "USDTTRY"),
        ("BTCUSDT", "NEWBTC", "SOLUSDT"),
    ]
    # The last message came when nobody listened any more.
    assert program.saved() == {"BTC": 64000, "NEW": 64, "SOL": 210}
    asked = program.questions()
    clock.advance(minutes=1)
    program.ask_if_it_is_time()
    assert program.questions() == asked


def test_bitcoin_shows_that_the_connection_works(
    program: Program, owner: Owner, me: Customer
) -> None:
    me.set_funds(USDT="1000", TRY="4000")
    owner.sync()
    program.ask_if_it_is_time()
    feed = program.hear(3, {1: ("BTCUSDT", "65000")})
    assert feed.opened == [(0, ("BTCUSDT", "USDTTRY"))]
    # It is not one of your coins, so its price is of no use.
    assert program.saved() == {"TRY": D("0.025")}
    asked = program.questions()
    program.prices.keep_asking(Passing(program.clock, 2))
    assert program.questions() == asked
    # With only USDT, there is nothing to ask for and nothing to listen to.
    me.set_funds(USDT="1000")
    owner.sync()
    asked = program.questions()
    program.ask_if_it_is_time()
    assert program.saved() == {}
    assert program.hear(3, {}).opened == []
    assert program.questions() == asked


def test_more_coins_than_fit_in_one_connection(
    program: Program, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(live_prices, "MOST_PAIRS", 2)
    program.prices.ask()
    assert program.hear(1, {}).opened == [(0, ("BTCUSDT", "NEWBTC"))]
    # The answers bring the others as well.
    assert program.saved().keys() == {"BTC", "NEW", "TRY"}


def test_it_connects_again_after_growing_pauses(
    program: Program, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    gone = Unreachable("The message stream ended.")
    prices: dict[float, Message] = {
        second: ("BTCUSDT", "65000") for second in range(20, 180, 10) if second != 100
    }
    feed = program.hear(180, prices | {100: gone}, [gone] * 4)
    # It worked for more than a minute, so after that it is quick again.
    assert [second for second, _ in feed.opened] == [0, 1, 3, 7, 15, 101]
    said = [record.getMessage() for record in caplog.records if "live_prices" in record.name]
    assert (
        said
        == [
            "Binance sends no prices, so the app asks more often. The message stream ended.",
            "Binance sends prices again",
        ]
        * 2
    )


def test_it_waits_as_long_as_binance_asks_for(program: Program) -> None:
    feed = program.hear(250, {}, [SlowDown(5), SlowDown(120)])
    assert [second for second, _ in feed.opened][:3] == [0, 60, 180]


def test_a_connection_without_any_price_is_replaced(program: Program) -> None:
    feed = program.hear(60, {5: ("BTCUSDT", "65000"), 50: ("BTCUSDT", "66000")})
    assert [second for second, _ in feed.opened] == [0, 36]
    assert program.saved()["BTC"] == 66000


@pytest.mark.parametrize(
    ("problem", "said"),
    [
        (OperationalError("", {}, Exception()), "The database cannot be reached."),
        (RuntimeError("a mistake"), "failed"),
    ],
)
def test_a_problem_does_not_end_it(
    program: Program,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    problem: Exception,
    said: str,
) -> None:
    problems: list[Exception] = []

    def once(real: Callable[..., Any]) -> Callable[..., Any]:
        def call(*args: Any) -> Any:
            if problems:
                raise problems.pop()
            return real(*args)

        return call

    for name in ("current_credential", "update_current"):
        monkeypatch.setattr(live_prices, name, once(getattr(live_prices, name)))
    problems.append(problem)
    program.clock.advance(minutes=1)
    asked = program.questions()
    program.prices.keep_asking(Passing(program.clock, 90))
    assert problems == []
    assert program.questions() > asked
    problems.append(problem)
    program.hear(90, {5: ("BTCUSDT", "65000"), 80: ("BTCUSDT", "66000")})
    assert problems == []
    assert program.saved()["BTC"] == 66000
    assert caplog.text.count(said) == 2
