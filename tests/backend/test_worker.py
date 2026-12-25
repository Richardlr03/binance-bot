"""The sync program itself: one at a time, visible while it runs, and quick to stop."""

import json
import threading
import time
from collections.abc import Iterator
from datetime import timedelta
from decimal import Decimal

import httpx2
import pytest
from sqlalchemy import Engine, func, select
from sqlalchemy.exc import OperationalError
from websockets.exceptions import ConnectionClosed
from websockets.sync.server import ServerConnection

from app.binance import stream
from app.core import programs
from app.core.db import Database
from app.core.models import Program
from app.core.programs import AlreadyRunning, keep_showing
from app.core.settings import WorkerSettings
from app.portfolio import worker as worker_module
from app.portfolio.checks import KeyChecker
from app.portfolio.connection import request_sync
from app.portfolio.models import (
    CurrentPrice,
    ExchangeAccount,
    PortfolioSnapshot,
    SyncRun,
)
from app.portfolio.report import sync_report
from app.portfolio.sync import MISTAKE
from app.portfolio.worker import LOCK, NAME, Worker
from conftest import Only
from owner import Clock, Owner
from sockets import open_server
from stand_in import QuickWorker, StandIn

HOUR = timedelta(hours=1)


@pytest.fixture
def running(worker: QuickWorker) -> Iterator[threading.Thread]:
    thread = threading.Thread(target=worker.run, daemon=True)
    thread.start()
    yield thread
    worker.stop()
    thread.join(10)
    assert not thread.is_alive()


def wait_for(what: object) -> None:
    assert callable(what)
    end = time.monotonic() + 10
    while not what():
        assert time.monotonic() < end, "it did not happen"
        time.sleep(0.02)


def is_shown_as_running(database: Database, clock: Clock) -> bool:
    with database() as db:
        return sync_report(db, "real", clock.now, HOUR).program_is_running


def test_it_shows_that_it_runs(
    running: threading.Thread, database: Database, clock: Clock, worker: QuickWorker
) -> None:
    wait_for(lambda: is_shown_as_running(database, clock))
    clock.advance(seconds=34)
    assert is_shown_as_running(database, clock)
    # Four signs of life were missed.
    clock.advance(seconds=1)
    assert not is_shown_as_running(database, clock)


def test_it_keeps_showing_that_it_runs(
    database: Database, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(programs, "SEEN_EVERY", 0.02)
    done = threading.Event()
    heart = threading.Thread(
        target=keep_showing,
        args=(database, NAME, clock.now, lambda: clock.now, done),
        daemon=True,
    )
    heart.start()
    wait_for(lambda: is_shown_as_running(database, clock))
    clock.advance(minutes=5)
    wait_for(lambda: is_shown_as_running(database, clock))
    done.set()
    heart.join(5)
    with database() as db:
        assert db.scalar(select(func.count()).select_from(Program)) == 1


def test_a_second_program_refuses_to_start(
    running: threading.Thread,
    worker_settings: WorkerSettings,
    database: Database,
    engine: Engine,
    clock: Clock,
    worker: QuickWorker,
) -> None:
    wait_for(lambda: is_shown_as_running(database, clock))
    second = Worker(worker_settings, engine)
    # If it starts after all, this test fails instead of waiting forever.
    giving_up = threading.Timer(5, second.stop)
    giving_up.start()
    with pytest.raises(AlreadyRunning, match="already running"):
        second.run()
    giving_up.cancel()
    # And one that has stopped makes room for the next.
    worker.stop()
    running.join(10)
    with engine.connect() as connection:
        assert connection.scalar(select(func.pg_try_advisory_lock(LOCK)))
        connection.scalar(select(func.pg_advisory_unlock(LOCK)))


def test_it_does_everything_by_itself(
    running: threading.Thread, owner: Owner, stand_in: StandIn, clock: Clock, only: Only
) -> None:
    only("deposits")
    btc = stand_in.add_pair("BTC", "USDT")
    stand_in.set_prices(btc, {clock.now - timedelta(days=9): "50000"})
    me = owner.open_account(1)
    me.deposit("BTC", "1", clock.now - timedelta(days=1))
    owner.enter_key(me)

    def value() -> Decimal | None:
        with owner.database() as db:
            newest = select(PortfolioSnapshot.value).order_by(PortfolioSnapshot.day.desc())
            return db.scalar(newest.limit(1))

    def price() -> Decimal | None:
        with owner.database() as db:
            return db.scalar(select(CurrentPrice.usdt).where(CurrentPrice.asset == "BTC"))

    # It checks the key, reads the history and works out the figures.
    wait_for(lambda: value() == 50000)
    owner.assert_adds_up(me)
    # Meanwhile, another thread keeps the prices of now fresh.
    wait_for(lambda: price() == 50000)
    stand_in.set_prices(btc, {clock.now - timedelta(days=9): "51000"})
    clock.advance(seconds=2)
    wait_for(lambda: price() == 51000)
    assert value() == 50000


def test_prices_arrive_within_a_moment(
    owner: Owner,
    stand_in: StandIn,
    clock: Clock,
    only: Only,
    worker_settings: WorkerSettings,
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With a real connection and a clock that moves. What the messages say is in the database."""

    class Hearing(QuickWorker):
        _hear_prices = Worker._hear_prices

    sent: list[int] = []

    def talk(connection: ServerConnection) -> None:
        for price in range(50001, 60000):
            data = {"e": "24hrMiniTicker", "s": "BTCUSDT", "c": str(price)}
            try:
                connection.send(json.dumps({"stream": "btcusdt@miniTicker", "data": data}))
            except ConnectionClosed:
                return
            sent.append(price)
            time.sleep(0.3)

    def price() -> Decimal:
        with owner.database() as db:
            found = db.scalar(select(CurrentPrice.usdt).where(CurrentPrice.asset == "BTC"))
            return found or Decimal(0)

    only("deposits")
    btc = stand_in.add_pair("BTC", "USDT")
    stand_in.set_prices(btc, {clock.now - timedelta(days=9): "50000"})
    me = owner.open_account(1)
    me.set_funds(BTC="1")
    owner.connect(me)
    before = stand_in.paths().count("/api/v3/ticker/price")
    began, started = clock.now, time.monotonic()
    with open_server(talk) as address:
        monkeypatch.setitem(stream.PRICES, "real", address)
        worker = Hearing(
            worker_settings,
            engine,
            http=stand_in.http,
            now=lambda: began + timedelta(seconds=time.monotonic() - started),
        )
        thread = threading.Thread(target=worker.run, daemon=True)
        thread.start()
        wait_for(lambda: len(sent) >= 8)
        # The one that was sent last can still be on its way.
        wait_for(lambda: price() >= sent[-1] - 1)
        worker.stop()
        thread.join(3)
        assert not thread.is_alive()
    # Once at the beginning, and once for the figures.
    assert stand_in.paths().count("/api/v3/ticker/price") - before <= 2


def test_a_long_wait_ends_when_you_disconnect_or_the_program_stops(
    owner: Owner,
    stand_in: StandIn,
    clock: Clock,
    worker_settings: WorkerSettings,
    engine: Engine,
    only: Only,
) -> None:
    only("deposits")
    # The real one, with its pauses. Binance is away, so it waits for a minute and a half.
    worker = Worker(worker_settings, engine, http=stand_in.http, now=lambda: clock.now)
    me = owner.open_account(1)
    owner.enter_key(me)
    worker.do_what_is_due()

    def away(path: str, _: dict[str, str]) -> None:
        if path.endswith("hisrec"):
            raise httpx2.ConnectError("away")

    stand_in.interfere = away
    thread = threading.Thread(target=worker.do_what_is_due, daemon=True)
    begin = time.monotonic()
    thread.start()
    wait_for(lambda: any(path.endswith("hisrec") for path in stand_in.paths()))
    owner.disconnect()
    thread.join(10)
    assert not thread.is_alive()
    assert time.monotonic() - begin < 8


def test_the_schedule(owner: Owner, clock: Clock, only: Only) -> None:
    only("deposits")
    me = owner.open_account(1)
    first = owner.connect(me)
    with owner.database() as db:
        assert sync_report(db, "real", clock.now, HOUR).next_at == clock.now + HOUR
    clock.advance(minutes=59, seconds=59)
    assert owner.work().id == first.id
    clock.advance(seconds=1)
    assert owner.work().status == "waiting"
    second = owner.work()
    assert (second.trigger, second.status) == ("scheduled", "finished")


def test_there_is_never_a_second_sync(owner: Owner, clock: Clock, only: Only) -> None:
    only("deposits")
    owner.connect(owner.open_account(1))
    with owner.database.begin() as db:
        account_id = db.scalars(select(ExchangeAccount.id)).one()
        assert request_sync(db, clock.now, account_id, "manual")
        assert not request_sync(db, clock.now, account_id, "manual")
    assert owner.count(SyncRun) == 2


def test_a_database_that_is_away_for_a_moment(
    worker: QuickWorker, database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    looks = []

    def look() -> None:
        looks.append(1)
        if len(looks) < 3:
            raise OperationalError("SELECT 1", {}, Exception("the server closed the connection"))
        worker.stop()

    monkeypatch.setattr(worker, "do_what_is_due", look)
    monkeypatch.setattr(worker._stopping, "wait", lambda _: None)
    worker.run()
    assert len(looks) == 3


def test_a_mistake_in_the_program_does_not_end_it(
    owner: Owner, clock: Clock, only: Only, monkeypatch: pytest.MonkeyPatch
) -> None:
    only("deposits")
    me = owner.open_account(1)
    owner.enter_key(me)

    def broken(*_: object) -> None:
        raise RuntimeError("the program has a mistake")

    with monkeypatch.context() as patch:
        patch.setattr(KeyChecker, "_accept", broken)
        owner.worker.do_what_is_due()
        credential = owner.credential()
        assert credential is not None
        assert credential.status == "checking"
        assert credential.status_reason is not None
        assert credential.status_reason.startswith(MISTAKE)
    clock.advance(seconds=30)
    owner.worker.do_what_is_due()
    with monkeypatch.context() as patch:
        patch.setattr(worker_module, "carry_out", broken)
        run = owner.work()
        assert (run.status, run.error) == ("failed", MISTAKE)
    clock.advance(minutes=10)
    owner.work()
    assert owner.work().status == "finished"
