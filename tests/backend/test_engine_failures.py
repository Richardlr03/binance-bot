"""Every row of "When something goes wrong" in section 6 of docs/proposal.md.

Orders without a clear answer, and crashes around them, are in test_engine_answers.py. What can
only happen to a short is in test_engine_shorts.py.
"""

# mypy: disable-error-code="comparison-overlap"
# Otherwise every whole number would have to be written as a Decimal.

from datetime import timedelta
from decimal import Decimal
from itertools import pairwise
from typing import Any

import httpx2
import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from app.engine import state
from app.engine.models import Evaluation, OrderEvent
from app.portfolio import connection
from app.strategies.interface import Signal
from bot import LONG, Bot, close
from exchange import BOTH, ORDER, Crash
from trouble import answer, crash, lose, once, recover, sent, try_run

D = Decimal


# --- Rejections ---


def test_a_rejected_order(running: Bot) -> None:
    """The reason is there, and the next run decides again."""
    bot = running
    no = answer(400, {"code": -2010, "msg": "This symbol is not permitted for this account."})
    once(bot, ORDER, no, carried_out=False)
    bot.run(LONG)
    [order] = bot.orders()
    assert order.status == "rejected"
    assert order.status_reason is not None
    assert "This symbol is not permitted for this account." in order.status_reason
    assert bot.state().trouble is None
    [entry] = bot.log("Order rejected by Binance")
    assert entry.related_ids["order"] == order.id
    bot.rounds(5)
    assert sent(bot, ORDER) == 1
    bot.run(LONG)
    assert [order.status for order in bot.orders("open")] == ["rejected", "filled"]


def test_a_rejected_close_leaves_the_position_protected(running: Bot) -> None:
    """Its stop-loss and take-profit were cancelled for the order, and come back."""
    bot = running
    bot.run(LONG)
    no = answer(400, {"code": -1013, "msg": "Filter failure: SOMETHING_NEW"})
    once(bot, ORDER, no, carried_out=False)
    bot.run(close(0))
    [order], [long] = bot.orders("close"), bot.positions()
    assert order.status == "rejected"
    assert (long.remaining, long.protection) == (long.quantity, "placed")
    assert len(bot.placed("STOP_LOSS")) == len(bot.placed("LIMIT_MAKER")) == 1
    bot.assert_books_agree()
    bot.run(close(0))
    assert bot.positions()[0].closed_at is not None


def test_a_stop_loss_that_binance_does_not_accept_prevents_the_long(running: Bot) -> None:
    bot = running
    no = answer(400, {"code": -1013, "msg": "Filter failure: SOMETHING_NEW"})
    once(bot, f"{ORDER}/test", no, carried_out=False)
    decision = bot.decision(bot.run(LONG))
    assert not decision.approved
    assert "SOMETHING_NEW" in decision.explanation
    assert decision.checks[-1]["rule"] == "Binance accepts its stop-loss"
    assert bot.orders() == []


def test_a_long_that_binance_does_not_let_the_bot_protect_is_sold(running: Bot) -> None:
    bot = running
    refusals = 0

    def refuse(asked: str, _: dict[str, str]) -> httpx2.Response | None:
        nonlocal refusals
        if asked != BOTH:
            return None
        refusals += 1
        return httpx2.Response(400, json={"code": -2010, "msg": "Not today."})

    bot.exchange.interfere = refuse
    bot.run(LONG)
    assert refusals == 3
    [long] = bot.positions()
    assert long.closed_at is not None
    assert long.protection == "refused"
    assert [order.status for order in bot.orders("unprotected")] == ["filled"]
    assert bot.closes()[0].kind == "unprotected"
    assert len(bot.log("A stop-loss or take-profit is not possible")) == 1
    bot.assert_books_agree()


def test_a_price_that_falls_below_the_stop_loss_before_it_is_placed(running: Bot) -> None:
    bot = running

    def fall(asked: str, _: dict[str, str]) -> None:
        if asked == ORDER:
            bot.exchange.interfere_after = lambda *_: None
            bot.exchange.move("BTCUSDT", "44000")

    bot.exchange.interfere_after = fall
    bot.run(LONG)
    [long] = bot.positions()
    assert long.closed_at is not None
    assert long.protection_note is not None
    assert "The price has passed it already." in long.protection_note
    [sale] = bot.orders("unprotected")
    assert (sale.status, sale.executed_usdt) == ("filled", D("0.01976") * 44000)


def test_selling_an_unprotected_long_is_tried_until_it_works(running: Bot) -> None:
    bot = running
    tries = 0

    def make_it_hard(asked: str, params: dict[str, str]) -> httpx2.Response | None:
        nonlocal tries
        if asked == BOTH:
            return httpx2.Response(400, json={"code": -2010, "msg": "Not today."})
        if asked == ORDER and params["side"] == "SELL":
            tries += 1
            # At first nobody pays enough, and later only for a part of it.
            offers = {1: "0", 2: "0.01"}
            bot.exchange.offer("BTCUSDT", bids={"50000": offers.get(tries, "1")})
        return None

    bot.exchange.interfere = make_it_hard
    bot.run(LONG)
    for _ in range(20):
        bot.round(seconds=1)
    assert [order.status for order in bot.orders("unprotected")] == [
        "not filled",
        "partly filled",
        "filled",
    ]
    [long] = bot.positions()
    assert long.closed_at is not None
    times = [order.created_at for order in bot.orders("unprotected")]
    assert all(after - before >= timedelta(seconds=5) for before, after in pairwise(times))
    bot.assert_books_agree()


# --- Same signal twice ---


def test_the_database_blocks_a_second_decision(running: Bot) -> None:
    """Even if two programs ran at the same time, which a lock prevents as well."""
    bot = running
    bot.round(minutes=10)
    other = type(bot.program)(bot.settings, bot.engine, bot.exchange, bot.scripted, bot.clock)
    other.do_one_round()
    bot.scripted.next(LONG)
    bot.scripted.next(LONG)
    bot.until(bot.next_run())
    bot.round()
    other.do_one_round()
    assert len(bot.all(Evaluation)) == len(bot.orders("open")) == sent(bot, ORDER) == 1


# --- Too many requests ---


@pytest.mark.parametrize("status", [429, 418])
def test_it_waits_as_long_as_binance_says(running: Bot, status: int) -> None:
    bot = running
    until = bot.next_run() + timedelta(seconds=200)
    asked_too_early = 0

    def slow_down(_: str, __: dict[str, str]) -> httpx2.Response | None:
        nonlocal asked_too_early
        if bot.clock.now >= until:
            return None
        asked_too_early += 1
        left = str(int((until - bot.clock.now).total_seconds()))
        return httpx2.Response(status, json={"code": -1003}, headers={"retry-after": left})

    bot.scripted.next(LONG)
    bot.until(bot.next_run())
    bot.exchange.interfere = slow_down
    bot.round()
    assert asked_too_early == 1
    trouble = bot.state().trouble
    assert trouble is not None
    assert "send nothing for 3 minutes" in trouble
    while bot.clock.now < until:
        bot.round(seconds=5)
    assert asked_too_early <= 2
    recover(bot)
    # That run is over, and the next one works.
    assert bot.orders() == []
    assert bot.decision(bot.run(LONG)).approved


def test_an_order_that_comes_too_fast_was_not_placed(running: Bot) -> None:
    bot = running
    once(bot, ORDER, answer(429, {"code": -1015}, **{"retry-after": "10"}), carried_out=False)
    bot.run(LONG)
    [order] = bot.orders()
    assert order.status == "rejected"
    recover(bot)
    assert sent(bot, ORDER) == 1
    bot.run(LONG)
    assert bot.orders("open")[-1].status == "filled"


# --- The key ---


def test_a_key_that_stops_working(running: Bot) -> None:
    """No new orders, and a clear warning. The bot goes on when it works again."""
    bot = running
    bot.run(LONG)
    bot.me.permissions["enableReading"] = False
    try_run(bot, LONG)
    trouble = bot.state().trouble
    assert trouble is not None
    assert "Demo Trading does not accept the key" in trouble
    bot.rounds(60)
    assert sent(bot, ORDER) == 1
    assert len(bot.log("The engine has a problem")) == 1
    bot.me.permissions["enableReading"] = True
    recover(bot)
    assert len(bot.log("The engine works again")) == 1
    assert bot.decision(bot.run(LONG)).approved


def test_a_key_that_may_not_trade_any_more(running: Bot) -> None:
    bot = running
    bot.me.permissions["enableSpotAndMarginTrading"] = False
    run = bot.run(LONG)
    assert run.error is not None
    assert "does not accept the key" in run.error
    assert bot.orders() == []


def test_a_key_that_may_not_trade_cannot_start_the_bot(bot: Bot) -> None:
    bot.me.permissions["enableSpotAndMarginTrading"] = False
    bot.set_limits()
    bot.press_start()
    bot.round()
    found = bot.state()
    assert found.status == "stopped"
    assert found.reason is not None
    assert found.reason.startswith("Your key may not trade")
    assert bot.sent() == []


# --- Not enough balance, and prices that are too old ---


def test_too_little_balance_is_rejected_before_anything_is_sent(running: Bot) -> None:
    bot = running
    bot.me.set_funds(USDT="20")
    decision = bot.decision(bot.run(LONG))
    assert not decision.approved
    assert decision.explanation.startswith("Too small for Binance: worth")
    assert bot.sent() == []


def test_your_own_order_takes_the_balance_at_the_last_moment(running: Bot) -> None:
    """Then Binance rejects the order, and nothing else happens."""
    bot = running

    def spend(asked: str, _: dict[str, str]) -> None:
        if asked == ORDER:
            bot.me.spot["USDT"][0] = D(1)

    bot.exchange.interfere = spend
    bot.run(LONG)
    [order] = bot.orders()
    assert order.status == "rejected"
    assert order.status_reason is not None
    assert "insufficient balance" in order.status_reason


def test_old_prices(running: Bot) -> None:
    bot = running
    asked = 0

    def dawdle(path: str, _: dict[str, str]) -> None:
        nonlocal asked
        if path == "/api/v3/ticker/bookTicker":
            asked += 1
            # The last question before the order is sized.
            if asked == 4:
                bot.clock.advance(seconds=6)

    bot.scripted.next(LONG)
    bot.until(bot.next_run())
    bot.exchange.interfere = dawdle
    bot.round()
    decision = bot.decision()
    assert (decision.approved, decision.explanation) == (False, "The price is too old.")
    [check] = [check for check in decision.checks if not check["ok"]]
    assert (check["rule"], check["limit"]) == ("Age of the price", "5")
    assert bot.orders() == []


# --- Binance, the network or the database is down ---


def test_binance_is_down_for_ten_minutes(running: Bot) -> None:
    bot = running
    bot.run(LONG)
    bot.scripted.next(LONG)
    bot.until(bot.next_run())
    bot.exchange.interfere = lambda *_: lose()
    asked = len(bot.exchange.asked)
    for _ in range(600):
        bot.round(seconds=1)
    # It asks less and less often.
    assert len(bot.exchange.asked) - asked < 30
    assert bot.state().status == "running"
    assert bot.state().trouble is not None
    # That run is over. Meanwhile, the stop-loss works without the bot.
    bot.scripted.steps.clear()
    bot.exchange.interfere = lambda *_: None
    bot.exchange.move("BTCUSDT", "44000")
    recover(bot)
    [long] = bot.positions()
    assert long.closed_at is not None
    assert bot.closes()[0].kind == "stop-loss"
    assert len(bot.orders("open")) == 1
    decision = bot.decision(bot.run(Signal.open_long("works again")))
    assert decision.approved, decision.explanation


def test_no_order_without_the_database(running: Bot, monkeypatch: pytest.MonkeyPatch) -> None:
    """An order has to be saved before it is sent. So nothing is sent when that is not possible."""
    bot = running
    bot.change(lambda db: db.execute(text("ALTER TABLE orders RENAME TO away")))
    bot.scripted.next(LONG)
    bot.until(bot.next_run())
    bot.round()
    assert bot.sent() == []
    assert (
        bot.state().trouble == "This app made a mistake. The details are in the log of the engine."
    )
    bot.change(lambda db: db.execute(text("ALTER TABLE away RENAME TO orders")))
    bot.clock.advance(minutes=1)
    recover(bot)
    assert bot.decision(bot.run(LONG)).approved


def test_the_database_goes_away_right_after_an_order(running: Bot) -> None:
    bot = running

    def cut(asked: str, _: dict[str, str]) -> None:
        if asked == ORDER:
            bot.exchange.interfere_after = lambda *_: None
            raise OperationalError("the connection was closed", None, Exception())

    bot.exchange.interfere_after = cut
    bot.scripted.next(LONG)
    bot.until(bot.next_run())
    with pytest.raises(OperationalError):
        bot.round()
    # The program itself starts over then, which this does as well.
    bot.restart()
    recover(bot)
    [order] = bot.orders("open")
    assert (order.status, sent(bot, ORDER)) == ("filled", 1)
    assert bot.positions()[0].protection == "placed"


# --- Restarts ---


def test_a_restart_goes_on_where_it_was(running: Bot) -> None:
    bot = running
    bot.run(LONG)
    bot.clock.advance(minutes=30)
    bot.exchange.move("BTCUSDT", "61000")
    bot.restart()
    bot.round()
    # What happened in the meantime is booked first, and the bot is still running.
    assert bot.closes()[0].kind == "take-profit"
    assert bot.state().status == "running"
    assert bot.decision(bot.run(Signal.open_long("again"))).approved


def test_a_restart_does_not_start_a_stopped_bot(running: Bot) -> None:
    bot = running
    bot.run(LONG)
    bot.stop()
    bot.restart()
    bot.rounds(3)
    assert bot.state().status == "stopped"
    # But it still looks after what is open: this take-profit is booked, and nothing new begins.
    bot.exchange.move("BTCUSDT", "61000")
    bot.round(seconds=30)
    assert bot.positions()[0].closed_at is not None
    bot.scripted.next(LONG)
    bot.until(bot.next_run())
    bot.round()
    assert len(bot.all(Evaluation)) == 1


def test_a_crash_while_the_strategy_works(running: Bot) -> None:
    bot = running

    def crash_in_strategy(_: object) -> Signal:
        raise Crash

    try_run(bot, crash_in_strategy)
    bot.rounds(3)
    [run] = bot.all(Evaluation)
    assert run.error == "The engine stopped during this run."
    assert (bot.signals(run), bot.orders()) == ([], [])


def test_a_crash_between_two_signals(running: Bot) -> None:
    """The first one is done, and nobody knows whether the second one still makes sense."""
    bot = running
    once(bot, ORDER, crash, carried_out=True)
    try_run(bot, [LONG, Signal.open_long("and another one")])
    recover(bot)
    [run] = bot.all(Evaluation)
    assert run.error == "The engine stopped during this run."
    assert run.finished_at is not None
    first, second = bot.signals(run)
    [decision] = bot.decisions(run)
    assert (decision.signal_id, decision.approved) == (first.id, True)
    assert second.kind == "open long"
    [long] = bot.positions()
    assert long.protection == "placed"
    bot.rounds(3)
    assert sent(bot, ORDER) == 1


# --- Records that differ from Binance ---


def test_an_order_that_disappeared(running: Bot) -> None:
    """Such as after a reset of Demo Trading. The bot does nothing until you have sorted it out."""
    bot = running
    bot.run(LONG)
    bot.exchange.reset(bot.me, USDT="10000", BTC="1")
    bot.clock.advance(minutes=2)
    bot.rounds(3)
    trouble = bot.state().trouble
    assert trouble is not None
    assert trouble.endswith('stop the bot and choose "Start again" on the Portfolio page.')
    assert len(bot.orders("open")) == 1


def test_coins_that_nothing_explains(running: Bot) -> None:
    bot = running
    bot.run(LONG)
    [stop_loss] = bot.placed("STOP_LOSS")
    bot.until(bot.next_run() - timedelta(minutes=2))
    bot.exchange.cancel_by_hand(bot.me, stop_loss)
    bot.me.spot["BTC"][0] -= D("0.01")
    bot.round()
    # It first looks into your history, and that pair does not trade meanwhile.
    assert bot.positions()[0].remaining == D("0.01976022")
    decision = bot.decision(bot.run(LONG))
    assert (decision.approved, decision.checks[-1]["rule"]) == (
        False,
        "All coins of the bot are there",
    )
    bot.owner.work()
    bot.round(seconds=30)
    [long] = bot.positions()
    assert long.remaining == D("0.00976022")
    assert bot.closes()[0].kind == "missing"
    [entry] = bot.log("Coins of the bot were gone")
    assert (entry.severity, entry.details["quantity"]) == ("error", "0.010000000000000000")
    bot.until(bot.next_run())
    before = len(bot.all(Evaluation))
    bot.round()
    assert len(bot.all(Evaluation)) == before
    bot.assert_books_agree()


def test_another_copy_of_the_bot(running: Bot) -> None:
    bot = running
    bot.run(LONG)
    bot.exchange.interfere = lambda *_: None
    row = bot.me.order("BTCUSDT", "LONG", "0.001", "40000", bot.exchange.now())
    row["clientOrderId"] = "bnbot-of-another-copy"
    bot.round(seconds=30)
    found = bot.state()
    assert found.status == "stopped"
    assert found.reason is not None
    assert "Another copy may be running" in found.reason
    # It cannot be started while that order is there.
    bot.press_start()
    bot.round()
    assert bot.state().status == "stopped"
    row["status"] = "CANCELED"
    bot.start()


def test_another_copy_whose_orders_filled_at_once(running: Bot) -> None:
    """Those never wait on Binance, but they are in the history that the sync program reads."""
    bot = running
    bot.run(LONG)
    row = bot.exchange.sell_by_hand(bot.me, "BTCUSDT", "0")
    [order] = [each for each in bot.me.orders["BTCUSDT"] if each["orderId"] == row["orderId"]]
    order["clientOrderId"] = "bnbot-of-another-copy"
    bot.round(seconds=30)
    assert bot.state().status == "running"
    bot.owner.sync()
    bot.round(seconds=30)
    assert bot.state().status == "stopped"


# --- You trade by hand while the bot runs ---


def test_you_sell_coins_that_a_strategy_bought(running: Bot) -> None:
    """The oldest long is reduced, at the price of your sale."""
    bot = running
    bot.run(Signal.open_long("without a stop-loss"))
    bot.run(Signal.open_long("without a stop-loss"))
    bot.exchange.move("BTCUSDT", "51000")
    bot.exchange.sell_by_hand(bot.me, "BTCUSDT", "0.02")
    bot.round(seconds=30)
    bot.owner.work()
    bot.round(seconds=30)
    first, second = bot.positions()
    assert first.closed_at is not None
    assert second.remaining == first.quantity + second.quantity - D("0.02")
    kinds = {(part.position_id, part.kind) for part in bot.closes()}
    assert kinds == {(first.id, "by hand"), (second.id, "by hand")}
    assert sum(part.exit_usdt for part in bot.closes()) == D("0.02") * 51000
    # The pair goes on trading, because there is an explanation.
    assert bot.decision(bot.run(LONG)).approved
    bot.assert_books_agree()


def test_you_sell_coins_that_no_strategy_bought(running: Bot) -> None:
    bot = running
    bot.me.spot["BTC"][0] = D("0.5")
    bot.run(LONG)
    bot.exchange.sell_by_hand(bot.me, "BTCUSDT", "0.4")
    bot.rounds(40)
    [long] = bot.positions()
    assert (long.remaining, long.protection, bot.closes()) == (long.quantity, "placed", [])


def test_you_cancel_a_stop_loss(running: Bot) -> None:
    """It stays cancelled, because that was your decision. The bot tells you."""
    bot = running
    bot.run(LONG)
    [stop_loss] = bot.placed("STOP_LOSS")
    bot.exchange.cancel_by_hand(bot.me, stop_loss)
    bot.rounds(40)
    [long] = bot.positions()
    assert (long.protection, bot.placed()) == ("removed", [])
    assert len(bot.log("You cancelled a stop-loss or take-profit")) == 1
    # A signal can still close it.
    bot.run(close(0))
    assert bot.positions()[0].closed_at is not None


# --- Closing something that has just been closed ---


def test_a_long_that_has_just_closed(running: Bot) -> None:
    """No other coins are sold in its place."""
    bot = running
    bot.run(LONG)
    bot.run(LONG)

    def close_first(seen: Any) -> Signal:
        # Its stop-loss is carried out while the strategy is still thinking.
        first = seen.open_positions[0]
        for row in bot.me.orders["BTCUSDT"]:
            if row["type"] == "STOP_LOSS" and row["status"] == "NEW":
                row["stopPrice"] = "49900"
                break
        bot.exchange.move("BTCUSDT", "49900")
        return Signal.close("that one", first)

    run = bot.run(close_first)
    decision = bot.decision(run)
    assert not decision.approved
    assert decision.explanation == "What it wanted to close is closed already."
    first, second = bot.positions()
    assert first.closed_at is not None
    assert (second.remaining, second.protection) == (second.quantity, "placed")
    assert bot.orders("close") == []


# --- The emergency stop ---


def test_the_emergency_stop(running: Bot) -> None:
    bot = running
    bot.run(LONG)
    bot.change(lambda db: state.emergency_stop(db, bot.clock.now, "tester"))
    bot.restart()
    bot.scripted.next(LONG)
    bot.until(bot.next_run())
    bot.rounds(40)
    # Nothing is bought or sold, and what protects the long stays.
    assert len(bot.all(Evaluation)) == 1
    assert len(bot.placed()) == 2
    assert bot.positions()[0].closed_at is None
    # Starting needs two steps then.
    with pytest.raises(state.NotNow):
        bot.press_start()
    bot.change(lambda db: state.lift_emergency_stop(db, bot.clock.now, "tester"))
    assert bot.state().status == "stopped"
    bot.start()


def test_an_emergency_stop_between_the_decision_and_the_order(running: Bot) -> None:
    bot = running

    def press(asked: str, _: dict[str, str]) -> None:
        if asked.endswith("/test"):
            bot.exchange.interfere = lambda *_: None
            bot.change(lambda db: state.emergency_stop(db, bot.clock.now, "tester"))

    bot.exchange.interfere = press
    decision = bot.decision(bot.run(LONG))
    assert (decision.approved, decision.explanation) == (False, "You pressed the emergency stop.")
    assert bot.sent() == []


def test_a_long_that_opens_during_an_emergency_stop_still_gets_its_stop_loss(running: Bot) -> None:
    bot = running

    def press(asked: str, _: dict[str, str]) -> None:
        if asked == ORDER:
            bot.exchange.interfere_after = lambda *_: None
            bot.change(lambda db: state.emergency_stop(db, bot.clock.now, "tester"))

    bot.exchange.interfere_after = press
    bot.run(LONG)
    [long] = bot.positions()
    assert (long.protection, len(bot.placed())) == ("placed", 2)


def test_an_emergency_stop_sells_nothing(running: Bot) -> None:
    """Not even a long that cannot be protected. The page shows it, and it is sold afterwards."""
    bot = running

    def trouble(asked: str, _: dict[str, str]) -> httpx2.Response | None:
        if asked == BOTH:
            bot.change(lambda db: state.emergency_stop(db, bot.clock.now, "tester"))
            return httpx2.Response(400, json={"code": -2010, "msg": "Not today."})
        return None

    bot.exchange.interfere = trouble
    bot.run(LONG)
    bot.rounds(20)
    [long] = bot.positions()
    assert (long.protection, long.closed_at, bot.orders("unprotected")) == ("refused", None, [])
    bot.change(lambda db: state.lift_emergency_stop(db, bot.clock.now, "tester"))
    bot.rounds(10)
    assert bot.positions()[0].closed_at is not None


# --- Starting ---


def test_it_does_not_start_without_your_limits(bot: Bot) -> None:
    bot.press_start()
    bot.round()
    found = bot.state()
    assert (found.status, found.reason) == (
        "stopped",
        "Set your limits on the Risk management page first.",
    )


def test_a_start_that_nobody_noticed_does_not_take_effect_later(bot: Bot) -> None:
    bot.set_limits()
    bot.press_start()
    bot.round(seconds=61)
    found = bot.state()
    assert (found.status, found.reason) == (
        "stopped",
        "The engine was not running when you pressed Start.",
    )


def test_a_problem_while_starting_stops_it(bot: Bot) -> None:
    bot.set_limits()
    bot.round(seconds=30)
    bot.press_start()
    bot.exchange.interfere = lambda *_: lose()
    bot.round()
    found = bot.state()
    assert (found.status, found.reason) == ("stopped", "Binance did not answer (Lost).")


def test_disconnecting_stops_the_bot(running: Bot) -> None:
    bot = running
    bot.change(lambda db: connection.disconnect(db, "demo", bot.clock.now, actor="tester"))
    bot.round()
    found = bot.state()
    assert (found.status, found.reason) == ("stopped", "Binance is not connected.")


def test_an_order_without_a_result_only_blocks_its_own_account(running: Bot) -> None:
    """Nobody can ask what became of it while its account is not connected."""
    bot = running
    once(bot, ORDER, lose, carried_out=False)
    try_run(bot, LONG)
    assert [order.status for order in bot.orders()] == ["unknown"]
    bot.owner.disconnect()
    bot.round()

    bot.me = bot.owner.open_account(2)
    bot.me.permissions["enableSpotAndMarginTrading"] = True
    bot.me.set_funds(USDT="10000")
    bot.owner.connect(bot.me)
    bot.start()
    assert bot.decision(bot.run(LONG)).approved
    assert [order.status for order in bot.orders("open")] == ["unknown", "filled"]


def test_every_step_of_an_order_is_kept(running: Bot) -> None:
    bot = running
    once(bot, ORDER, lose, carried_out=True)
    try_run(bot, LONG)
    recover(bot)
    [order] = bot.orders("open")
    steps = [event for event in bot.all(OrderEvent) if event.order_id == order.id]
    assert [(step.from_status, step.to_status) for step in steps] == [
        (None, "sending"),
        ("sending", "unknown"),
        ("unknown", "filled"),
    ]
    assert steps[1].note == "Binance did not answer (Lost)."
    assert steps[2].payload["status"] == "FILLED"
