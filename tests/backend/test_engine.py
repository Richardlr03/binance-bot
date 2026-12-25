"""The trading engine from the signal to the result, against a test exchange."""

# mypy: disable-error-code="comparison-overlap"
# Otherwise every whole number would have to be written as a Decimal.

from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest

from app.engine import manage
from app.engine.models import Evaluation, StrategyMemory
from app.risk.limits import Limits
from app.strategies.interface import DataNeeded, Signal, Snapshot
from app.strategies.process import StrategyProblem
from bot import HOUR, Bot
from exchange import ORDER

D = Decimal
BUY = Signal.buy("goes up", stop_loss=45000, take_profit=60000)


def sell(*which: int) -> Callable[[Snapshot], Signal]:
    """Closes some of its open buys, by their place in the list."""
    return lambda seen: Signal.sell("enough", buys=[seen.open_buys[place] for place in which])


# --- One buy, from beginning to end ---


def test_a_whole_cycle(running: Bot) -> None:
    bot = running
    run = bot.run(BUY)
    assert (run.signal, run.reason, run.error) == ("buy", "goes up", None)
    assert run.request == {"stop_loss": "45000", "take_profit": "60000"}
    decision = bot.decision(run)
    # 10 % of 10,000 USDT, at most 1 % above 50,000, with a fee of 0.1 %, rounded down.
    assert (decision.approved, decision.quantity, decision.limit_price) == (
        True,
        D("0.01978"),
        50500,
    )
    assert decision.limiting_rule == "Allocation per trade"
    assert "Binance accepts its stop-loss" in {check["rule"] for check in decision.checks}
    assert all(check["ok"] for check in decision.checks)

    [order] = bot.orders("buy")
    assert (order.status, order.executed_quantity, order.executed_usdt) == (
        "filled",
        D("0.01978"),
        989,
    )
    assert (order.balance_before, order.balance_after) == (10000, 9011)
    [buy] = bot.buys()
    # The fee was taken from the coins that arrived.
    assert (buy.quantity, buy.cost_usdt, buy.fees_usdt) == (D("0.01976022"), 989, D("0.989"))
    assert (buy.stop_loss, buy.take_profit, buy.protection) == (45000, 60000, "placed")
    by_kind = {row["type"]: row for row in bot.placed()}
    assert by_kind["STOP_LOSS"]["stopPrice"] == "45000"
    assert by_kind["LIMIT_MAKER"]["price"] == "60000"
    assert {row["origQty"] for row in by_kind.values()} == {"0.01976"}
    assert len({row["orderListId"] for row in by_kind.values()}) == 1

    bot.exchange.move("BTCUSDT", "52000")
    run = bot.run(Signal.sell("high enough", fraction=1))
    assert bot.decision(run).approved
    assert bot.placed() == []
    [sale] = bot.orders("sell")
    assert (sale.status, sale.executed_quantity, sale.executed_usdt) == (
        "filled",
        D("0.01976"),
        D("1027.52"),
    )
    [buy] = bot.buys()
    sold, leftover = bot.closes()
    assert (sold.kind, sold.quantity, sold.proceeds_usdt, sold.fee_usdt) == (
        "signal",
        D("0.01976"),
        D("1027.52"),
        D("1.02752"),
    )
    # What is too small to sell leaves at its cost.
    assert (leftover.kind, leftover.quantity, leftover.realised_pnl) == (
        "leftover",
        D("0.00000022"),
        0,
    )
    assert buy.realised_pnl == sale.realised_pnl == sold.realised_pnl
    assert round(buy.realised_pnl, 4) == round(D("1027.52") - D("1.02752") - D("988.988989"), 4)
    assert (buy.remaining, buy.cost_left, buy.closed_at) == (0, 0, sold.closed_at)
    bot.assert_books_agree()


def test_an_order_is_in_the_results_of_its_strategy_at_once(running: Bot) -> None:
    """Not only after the next complete look at your account, half a minute later."""
    bot = running
    bot.run(BUY)
    [buy], [day] = bot.buys(), bot.strategy_days()
    # Worth 50,000 each, and the fee is a loss already.
    assert (day.opened_buys, day.closed_buys) == (1, 0)
    assert (day.value_held, day.unrealised_pnl) == (D("988.011"), D("-0.989"))
    bot.exchange.move("BTCUSDT", "52000")
    bot.run(Signal.sell("high enough", fraction=1))
    [buy], [day] = bot.buys(), bot.strategy_days()
    assert buy.realised_pnl > 0
    assert (day.opened_buys, day.closed_buys, day.realised_pnl) == (1, 1, buy.realised_pnl)
    assert (day.value_held, day.unrealised_pnl) == (0, 0)


def test_a_stop_loss_and_a_take_profit_that_are_carried_out(running: Bot) -> None:
    bot = running
    bot.run(BUY)
    bot.exchange.move("BTCUSDT", "44000")
    bot.round(seconds=30)
    [lost] = bot.buys()
    assert (lost.closed_at is not None, bot.closes()[0].kind) == (True, "stop-loss")
    # At the market price, which was below the stop-loss already.
    assert round(lost.realised_pnl, 2) == round(D("0.01976") * 44000 * D("0.999") - 989, 2) + D(
        "0.01"
    )
    stop, take = bot.orders("stop-loss")[0], bot.orders("take-profit")[0]
    assert (stop.status, stop.ended_by) == ("filled", None)
    assert (take.status, take.ended_by, take.status_reason) == (
        "cancelled",
        "Binance",
        "The other one of the two was carried out.",
    )

    bot.run(Signal.buy("again", stop_loss=40000, take_profit=46000))
    bot.exchange.move("BTCUSDT", "47000")
    bot.round(seconds=30)
    won = bot.buys()[1]
    assert bot.closes()[2].kind == "take-profit"
    assert won.realised_pnl > 0
    assert (
        bot.orders("take-profit")[1].executed_usdt
        == won.quantity // D("0.00001") * D("0.00001") * 46000
    )
    assert bot.placed() == []
    bot.assert_books_agree()


def test_one_buy_can_be_closed_without_touching_the_others(running: Bot) -> None:
    bot = running
    for price in ("50000", "51000", "52000"):
        bot.exchange.move("BTCUSDT", price)
        bot.run(BUY)
    first, second, third = bot.buys()
    before = {row["orderId"] for row in bot.placed()}
    assert len(before) == 6

    run = bot.run(sell(1))
    assert run.request == {"buys": [second.id]}
    kept = {row["orderId"] for row in bot.placed()}
    assert kept < before
    assert len(kept) == 4
    now = {buy.id: buy for buy in bot.buys()}
    assert now[second.id].closed_at is not None
    for buy in (first, third):
        assert now[buy.id].remaining == buy.quantity
        assert now[buy.id].protection == "placed"
        assert not [close for close in bot.closes() if close.buy_id == buy.id]

    # The stop-loss of one of them does not touch the last one either.
    bot.run(Signal.buy("a tighter one", stop_loss=51000))
    bot.exchange.move("BTCUSDT", "50500")
    bot.round(seconds=30)
    now = {buy.id: buy for buy in bot.buys()}
    assert [buy.closed_at is None for buy in now.values()] == [True, False, True, False]
    bot.assert_books_agree()


def test_five_buys_can_be_protected_at_once_and_not_a_sixth(running: Bot) -> None:
    """Binance allows five stop orders for a pair."""
    bot = running
    for _ in range(5):
        assert bot.decision(bot.run(BUY)).approved
    decision = bot.decision(bot.run(BUY))
    assert not decision.approved
    assert decision.explanation == "Binance allows no more stop-losses for this pair."
    assert len(bot.placed("STOP_LOSS")) == len(bot.buys(still_open=True)) == 5


@pytest.mark.parametrize(
    ("signal", "limits", "waiting"),
    [
        (Signal.buy("x"), {}, set()),
        (Signal.buy("x", stop_loss=49000), {}, {("STOP_LOSS", "49000")}),
        (Signal.buy("x", take_profit=51000), {}, {("LIMIT_MAKER", "51000")}),
        (
            Signal.buy("x"),
            {"default_stop_loss": D("0.05"), "default_take_profit": D("0.1")},
            {("STOP_LOSS", "47500"), ("LIMIT_MAKER", "55000")},
        ),
        # The signal's own price counts more than your default.
        (
            Signal.buy("x", stop_loss=49000),
            {"default_stop_loss": D("0.05")},
            {("STOP_LOSS", "49000")},
        ),
    ],
)
def test_which_orders_protect_a_buy(
    running: Bot, signal: Signal, limits: dict[str, Decimal], waiting: set[tuple[str, str]]
) -> None:
    running.set_limits(**limits)
    running.run(signal)
    assert {
        (row["type"], row["stopPrice"] if row["type"] == "STOP_LOSS" else row["price"])
        for row in running.placed()
    } == waiting
    [buy] = running.buys()
    assert buy.protection == ("placed" if waiting else "none")


# --- How much is filled ---


def test_only_what_filled_is_recorded_and_protected(running: Bot) -> None:
    bot = running
    bot.exchange.offer("BTCUSDT", asks={"50000": "0.005", "50100": "0.002", "50600": "1"})
    bot.run(BUY)
    [order] = bot.orders("buy")
    assert (order.status, order.executed_quantity) == ("partly filled", D("0.007"))
    [buy] = bot.buys()
    assert (buy.quantity, buy.cost_usdt) == (D("0.006993"), D("350.2"))
    assert {row["origQty"] for row in bot.placed()} == {"0.00699"}
    bot.assert_books_agree()


def test_nothing_fills_beyond_your_worst_price(running: Bot) -> None:
    bot = running

    def jump(path: str, _: object) -> None:
        """The price rises just before the order arrives. One percent is the most you accept."""
        if path == ORDER:
            bot.exchange.offer("BTCUSDT", asks={"50500.01": "1"})

    bot.exchange.interfere = jump
    run = bot.run(BUY)
    assert bot.decision(run).approved
    [order] = bot.orders()
    assert (order.status, order.executed_quantity) == ("not filled", 0)
    assert bot.buys() == []


def test_a_sale_that_fills_in_part_puts_the_protection_back(running: Bot) -> None:
    bot = running
    bot.run(BUY)
    bot.exchange.offer("BTCUSDT", bids={"50000": "0.01"})
    bot.run(sell(0))
    [buy] = bot.buys()
    assert (bot.orders("sell")[0].status, buy.remaining) == ("partly filled", D("0.00976022"))
    assert {row["origQty"] for row in bot.placed()} == {"0.00976"}
    assert buy.protection == "placed"
    bot.assert_books_agree()


def test_a_take_profit_that_fills_in_part_leaves_the_rest_protected(running: Bot) -> None:
    """Binance ends the stop-loss as soon as the take-profit begins to fill."""
    bot = running
    bot.run(BUY)
    [take_profit] = bot.placed("LIMIT_MAKER")
    bot.exchange.fill_part(bot.me, take_profit, "0.01")
    assert bot.placed("STOP_LOSS") == []
    bot.round(seconds=30)
    [buy] = bot.buys()
    assert (buy.remaining, buy.protection) == (D("0.00976022"), "placed")
    assert {(row["type"], row["origQty"]) for row in bot.placed()} == {
        ("STOP_LOSS", "0.00976"),
        ("LIMIT_MAKER", "0.00976"),
    }
    assert [close.kind for close in bot.closes()] == ["take-profit"]
    bot.assert_books_agree()


def test_fees_paid_with_bnb(running: Bot) -> None:
    bot = running
    bot.me.spot["BNB"][0] = D(1)
    bot.exchange.pay_in_bnb.add(bot.me.uid)
    bot.run(BUY)
    [buy] = bot.buys()
    # A quarter less, and no coins are missing from what arrived.
    assert (buy.quantity, buy.fees_usdt) == (D("0.01978"), D("0.989") * D("0.75"))
    assert buy.cost_usdt == 989 + buy.fees_usdt
    bot.run(sell(0))
    [buy] = bot.buys()
    assert buy.realised_pnl == -2 * D("0.989") * D("0.75")


# --- Selling ---


def test_a_fraction_sells_its_own_buys_first_and_never_what_you_protect(bot: Bot) -> None:
    bot.me.spot["BTC"][0] = D("0.1")
    bot.set_limits(protected={"BTC": D("0.04")})
    bot.add_strategy()
    bot.start()
    bot.run(Signal.buy("without a stop-loss"))
    [buy] = bot.buys()
    assert bot.scripted.seen[-1][1].holding.already_held == D("0.06")

    # Half of its own 0.0197 and the 0.06 that you do not protect.
    run = bot.run(Signal.sell("half", fraction=0.5))
    [sale] = bot.orders("sell")
    may_sell = buy.quantity + D("0.06")
    assert sale.executed_quantity == may_sell / 2 // D("0.00001") * D("0.00001")
    [buy] = bot.buys()
    assert buy.closed_at is not None
    # The result of coins that you had before belongs to your account.
    assert sale.realised_pnl == buy.realised_pnl
    assert bot.decision(run).approved

    bot.run(Signal.sell("everything", fraction=1))
    assert bot.me.total("BTC") == D("0.04") + bot.me.total("BTC") % D("0.00001")
    decision = bot.decision(bot.run(Signal.sell("more", fraction=1)))
    assert (decision.approved, bot.me.total("BTC") >= D("0.04")) == (False, True)


def test_a_strategy_does_not_sell_the_buys_of_another_one(running: Bot) -> None:
    bot = running
    bot.add_strategy("B")
    bot.run(BUY)
    decision = bot.decision(bot.run(Signal.sell("all of it", fraction=1), name="B"))
    assert not decision.approved
    assert decision.explanation == "There is nothing that it may sell."
    [buy] = bot.buys()
    wants = bot.run(Signal.sell("that one", buys=[buy.id]), name="B")
    assert bot.decision(wants).explanation == "What it wanted to sell is closed already."
    assert (buy.remaining, len(bot.placed())) == (buy.quantity, 2)


# --- Limits ---


def test_a_rejection_says_which_limit(running: Bot) -> None:
    bot = running
    bot.set_limits(max_per_coin=D("0.05"))
    first = bot.decision(bot.run(BUY))
    assert (first.approved, first.limiting_rule) == (True, "Maximum per coin")
    bot.exchange.move("BTCUSDT", "52000")
    decision = bot.decision(bot.run(BUY))
    assert not decision.approved
    assert decision.explanation == "You own as much of this coin as you allow."
    [failed] = [c for c in decision.checks if not c["ok"] and c["rule"] == "Maximum per coin"]
    # What it has is worth more than 5 % by now, so nothing is left for this one.
    assert D(failed["limit"]) < 0
    assert decision.quantity == 0
    assert len(bot.orders("buy")) == 1
    [entry] = bot.log("Signal rejected")
    assert entry.details["reason"] == decision.explanation


def test_the_budget_of_a_strategy(running: Bot) -> None:
    bot = running
    bot.add_strategy("B", budget="1500")
    spent = []
    for _ in range(3):
        decision = bot.decision(bot.run(BUY, name="B"))
        spent.append((decision.approved, decision.limiting_rule))
    assert spent == [
        (True, "Allocation per trade"),
        (True, "Budget of the strategy"),
        (False, "Budget of the strategy"),
    ]
    costs = [buy.cost_left for buy in bot.buys(still_open=True)]
    assert 1480 < sum(costs) <= 1500
    # A budget is a cap for one strategy, so another one can still buy.
    assert bot.decision(bot.run(BUY)).approved
    # What a sale frees can be used again, whatever the result was.
    bot.exchange.move("BTCUSDT", "49000")
    bot.run(sell(0), name="B")
    assert bot.decision(bot.run(BUY, name="B")).approved
    mine = [b for b in bot.buys(still_open=True) if b.strategy_id == bot.strategies["B"]]
    assert 1000 < sum(buy.cost_left for buy in mine) <= 1500


def test_a_strategy_can_only_tighten_your_limits(running: Bot) -> None:
    bot = running
    bot.add_strategy("tight", risk_limits={"allocation_per_trade": "2"})
    bot.add_strategy("loose", risk_limits={"allocation_per_trade": "90"})
    tight, loose = (bot.decision(bot.run(BUY, name=name)) for name in ("tight", "loose"))
    assert 190 < tight.quantity * 50500 < 200
    assert 900 < loose.quantity * 50500 < 1000


def test_the_daily_loss_stops_new_buys_until_tomorrow(running: Bot) -> None:
    bot = running
    bot.set_limits(max_daily_loss=D("0.01"))
    bot.run(BUY)
    bot.exchange.move("BTCUSDT", "44000")
    bot.round(seconds=30)
    today = bot.today()
    assert today.pnl == today.equity - today.opening_equity
    assert round(today.pnl) == -120
    assert today.limit_hit_at is not None
    assert len(bot.log("Daily loss limit reached")) == 1
    decision = bot.decision(bot.run(Signal.buy("again")))
    assert not decision.approved
    assert decision.explanation == "The most that you want to lose in a day is reached."
    # Winning it back does not lift it. The next day does.
    bot.exchange.move("BTCUSDT", "90000")
    assert not bot.decision(bot.run(Signal.buy("again"))).approved
    bot.until(bot.clock.now.replace(hour=23, minute=59))
    assert bot.decision(bot.run(Signal.buy("again"))).approved


def test_deposits_and_your_own_trades_are_not_a_result(running: Bot) -> None:
    bot = running
    bot.run(BUY)
    before = bot.today().pnl
    bot.me.spot["USDT"][0] += 5000
    bot.round(seconds=30)
    today = bot.today()
    assert (today.transfers, today.pnl) == (5000, before)
    bot.me.spot["BTC"][0] += D("0.01")
    bot.round(seconds=30)
    today = bot.today()
    assert (today.transfers, today.pnl) == (5500, before)


def test_the_daily_limit_follows_what_you_move(running: Bot) -> None:
    """Otherwise it would be a share of money that is not there any more."""
    bot = running
    bot.set_limits(max_daily_loss=D("0.1"))
    bot.round(seconds=30)
    began_with = bot.today().opening_equity
    bot.me.spot["USDT"][0] -= 6000
    decision = bot.decision(bot.run(BUY))
    [check] = [c for c in decision.checks if c["rule"] == "Maximum daily loss"]
    assert D(check["limit"]) == (began_with - 6000) / 10
    # What was lost before counts against the smaller limit at once.
    bot.exchange.move("BTCUSDT", "40000")
    bot.round(seconds=30)
    lost = -bot.today().pnl
    assert (lost > 0, bot.today().limit_hit_at) == (True, None)
    bot.me.spot["USDT"][0] = D(10)
    bot.round(seconds=30)
    assert -bot.today().pnl == lost
    assert bot.today().limit_hit_at is not None


# --- When a strategy runs ---


def test_every_moment_leads_to_one_run(running: Bot) -> None:
    bot = running
    bot.run(BUY)
    for _ in range(30):
        bot.round(seconds=1)
    assert len(bot.all(Evaluation)) == 1
    bot.restart()
    bot.rounds(3)
    assert len(bot.all(Evaluation)) == 1
    assert len(bot.orders("buy")) == 1


def test_missed_runs_are_skipped(running: Bot) -> None:
    bot = running
    bot.run(Signal.hold("first"))
    # Three hours without the program, and then twenty minutes past the hour.
    bot.clock.advance(hours=3, minutes=20)
    bot.restart()
    bot.rounds(5)
    assert len(bot.all(Evaluation)) == 1
    bot.run(Signal.hold("second"))
    first, second = bot.all(Evaluation)
    assert second.scheduled_at - first.scheduled_at == 4 * HOUR


def test_a_run_that_is_a_little_late_still_counts(running: Bot) -> None:
    bot = running
    bot.until(bot.next_run() + timedelta(seconds=100))
    bot.round()
    assert len(bot.all(Evaluation)) == 1
    bot.until(bot.next_run() + timedelta(seconds=125))
    bot.round()
    assert len(bot.all(Evaluation)) == 1


def test_nothing_runs_while_the_bot_or_the_strategy_or_the_pair_is_off(running: Bot) -> None:
    bot = running

    def switch(enabled: bool) -> None:
        bot.change(
            lambda db: manage.switch_pair(
                db, bot.clock.now, "tester", bot.strategies["A"], "BTCUSDT", enabled=enabled
            )
        )

    def runs_at_the_next_hour() -> bool:
        before = len(bot.all(Evaluation))
        bot.until(bot.next_run())
        bot.round()
        return len(bot.all(Evaluation)) > before

    assert runs_at_the_next_hour()
    switch(enabled=False)
    assert not runs_at_the_next_hour()
    switch(enabled=True)
    assert runs_at_the_next_hour()
    bot.change(lambda db: manage.pause(db, bot.clock.now, "tester", bot.strategies["A"]))
    assert not runs_at_the_next_hour()
    bot.change(lambda db: manage.activate(db, bot.clock.now, "tester", bot.strategies["A"]))
    assert runs_at_the_next_hour()
    bot.stop()
    assert not runs_at_the_next_hour()
    bot.start()
    assert runs_at_the_next_hour()


def test_several_strategies_and_pairs_take_turns(running: Bot) -> None:
    """Every order sees what the one before it has done."""
    bot = running
    bot.set_limits(max_exposure=D("0.15"))
    bot.add_strategy("B", pairs=["BTCUSDT", "ETHUSDT"])
    for symbol, name in (("BTCUSDT", "A"), ("BTCUSDT", "B"), ("ETHUSDT", "B")):
        bot.scripted.next(Signal.buy("all at once"), symbol, name)
    bot.until(bot.next_run())
    bot.rounds(3)
    first, second, third = (bot.decision(run) for run in bot.all(Evaluation))
    assert (first.approved, first.limiting_rule) == (True, "Allocation per trade")
    assert (second.approved, second.limiting_rule) == (True, "Maximum exposure")
    # They filled at a better price than the worst one, which leaves a little for the last one.
    assert (third.limiting_rule, third.quantity * 4040 < 15) == ("Maximum exposure", True)
    seen = bot.account()
    assert seen.equity * D("0.148") < seen.exposure <= seen.equity * D("0.15")
    bot.assert_books_agree(("BTC", "ETH"))


# --- What a strategy sees, and what is recorded about it ---


def test_what_a_strategy_sees(running: Bot) -> None:
    bot = running
    bot.scripted.needed = DataNeeded("1h", 48)
    bot.exchange.move("BTCUSDT", "50100", ask="50110")
    bot.run(BUY)
    _, seen = bot.scripted.seen[-1]
    assert (seen.symbol, seen.time.minute, seen.time.hour) == ("BTCUSDT", 0, 10)
    # Only complete candles: the last one ended when this run was due.
    assert len(seen.candles) == 48
    assert seen.candles[-1].open_time == seen.time - HOUR
    assert (seen.candles[-1].open, seen.candles[-1].close) == (50000, 50100)
    assert (seen.price.bid, seen.price.ask, seen.price.last) == (50100, 50110, 50100)
    assert (seen.open_buys, seen.holding.bought, seen.cash_available) == ((), 0, 10000)

    run = bot.run(Signal.hold("wait", {"rsi": 31.5}))
    _, seen = bot.scripted.seen[-1]
    [buy] = bot.buys()
    [shown] = seen.open_buys
    assert (shown.id, shown.quantity, shown.stop_loss, shown.take_profit) == (
        buy.id,
        buy.quantity,
        45000,
        60000,
    )
    assert shown.price == buy.cost_usdt / buy.quantity
    assert seen.holding.bought == buy.quantity
    assert (run.signal, run.reason, run.indicators) == ("hold", "wait", {"rsi": 31.5})
    assert run.market is not None
    assert (run.market["bid"], run.market["candles"]) == ("50100", 48)
    [memory] = bot.all(StrategyMemory)
    assert memory.state == {"runs": 2}


def test_a_strategy_that_fails(running: Bot) -> None:
    bot = running
    for _ in range(3):
        run = bot.run(StrategyProblem("It divided by zero."))
        assert (run.signal, run.error) == (None, "It divided by zero.")
        assert run.market is not None
        assert run.market["ask"] == "50000"
        assert run.finished_at is not None
    # It is in the history every time, and once in the log.
    assert len(bot.log("Strategy run failed")) == 1
    # The bot goes on.
    assert bot.state().trouble is None
    assert bot.decision(bot.run(BUY)).approved


def test_the_limits_can_change_between_two_runs(running: Bot) -> None:
    bot = running
    first = bot.decision(bot.run(BUY))
    bot.set_limits(allocation_per_trade=D("0.01"))
    second = bot.decision(bot.run(BUY))
    assert second.risk_version == first.risk_version + 1
    assert second.quantity < first.quantity / 5


def test_wide_limits_are_only_for_tests() -> None:
    """The bot itself has no built-in limits."""
    with pytest.raises(TypeError):
        Limits()  # type: ignore[call-arg]
    assert replace(Limits(D(1), D(1), D(1), D(1), D(0), 1, D(1), D(1))) is not None
