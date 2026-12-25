"""The engine as a whole program, also with a real strategy file."""

# mypy: disable-error-code="comparison-overlap"
# Otherwise every whole number would have to be written as a Decimal.

import threading
import time
from collections.abc import Callable, Iterator
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.core.programs import AlreadyRunning, is_running
from app.core.settings import REPO_ROOT
from app.engine import manage
from app.engine.models import CandleRecord
from app.strategies.interface import DataNeeded, Signal
from app.strategies.process import StrategyProcess
from bot import Bot, QuickEngine


def wait_until(ready: Callable[[], bool]) -> None:
    """For what another thread does."""
    for _ in range(200):
        if ready():
            return
        time.sleep(0.05)
    pytest.fail("It never happened.")


@pytest.fixture
def your_files() -> Iterator[StrategyProcess]:
    """The real folder, in the process that runs strategies."""
    process = StrategyProcess(REPO_ROOT / "strategies", time_limit=20, stopping=threading.Event())
    yield process
    process.close()


def test_the_order_check_goes_through_a_whole_cycle(bot: Bot, your_files: StrategyProcess) -> None:
    """A long and a short on the same coin, each with its own stop-loss and take-profit."""
    bot.me.spot["BTC"][0] = Decimal("0.2")
    bot.set_limits()
    bot.restart(your_files)
    bot.round()
    entered = manage.Entered(
        name="Check",
        parameters={"opens": "both", "times": "1", "distance": "4"},
        run_every="1h",
        pairs=["BTCUSDT"],
        code_hash=your_files.sources().code_hash("order_check"),
    )

    def add(db: Session) -> None:
        now = bot.clock.now
        strategy = manage.create(db, now, "tester", "order_check", entered)
        manage.activate(db, now, "tester", strategy.id)
        bot.strategies["Check"] = strategy.id

    bot.change(add)
    bot.start()

    def next_signals() -> list[tuple[str, str]]:
        bot.until(bot.next_run())
        bot.round()
        run = bot.last_run(name="Check")
        assert run.error is None
        return [(signal.kind, signal.reason) for signal in bot.signals(run)]

    first, second = "The first half of the check", "The second half of the check"
    assert next_signals() == [("open long", first), ("open short", first)]
    long, short = bot.positions()
    assert (long.side, long.stop_loss, long.take_profit) == ("long", 48000, 52000)
    assert (short.side, short.stop_loss, short.take_profit) == ("short", 52000, 48000)
    assert {long.protection, short.protection} == {"placed"}
    assert len(bot.placed()) == 4
    assert next_signals() == [("close", second), ("close", second)]
    assert bot.positions(still_open=True) == []
    assert bot.placed() == []
    [(kind, reason)] = next_signals()
    assert (kind, reason.startswith("The check is complete.")) == ("hold", True)
    assert len(bot.orders("open")) == len(bot.orders("close")) == 2
    bot.assert_books_agree()


def test_only_one_works_and_it_ends_when_told(bot: Bot) -> None:
    bot.set_limits()
    bot.add_strategy()
    bot.start()

    def it_runs() -> bool:
        with bot.database() as db:
            return is_running(db, "engine", bot.clock.now)

    assert not it_runs()
    thread = threading.Thread(target=bot.program.run)
    thread.start()
    try:
        wait_until(it_runs)
        second = QuickEngine(bot.settings, bot.engine, bot.exchange, bot.scripted, bot.clock)
        with pytest.raises(AlreadyRunning, match="already running"):
            second.run()
    finally:
        bot.program.stop()
        thread.join(10)
    assert not thread.is_alive()
    # Stopping the program is not stopping the bot. It goes on when the program is back.
    assert bot.state().status == "running"
    bot.restart()
    assert bot.run(Signal.open_long("goes on")).error is None
    assert len(bot.orders("open")) == 1


def test_a_start_does_not_take_effect_later_by_surprise(bot: Bot) -> None:
    bot.set_limits()
    bot.press_start()
    bot.round(minutes=2)
    found = bot.state()
    assert (found.status, found.reason) == (
        "stopped",
        "The engine was not running when you pressed Start.",
    )


def test_candles_that_nobody_can_ask_for_any_more_are_deleted(bot: Bot) -> None:
    bot.scripted.needed = DataNeeded(candles="1h", count=20)
    bot.set_limits()
    bot.add_strategy()
    bot.start()
    bot.run(Signal.hold("wait"))
    first = bot.all(CandleRecord)[0].open_time
    bot.round(days=41)
    bot.round(seconds=1)
    assert bot.all(CandleRecord)[0].open_time == first
    bot.round(days=1)
    bot.round(days=1)
    kept = [row.open_time for row in bot.all(CandleRecord)]
    assert first not in kept
    assert all(bot.clock.now - moment < timedelta(days=43) for moment in kept)
