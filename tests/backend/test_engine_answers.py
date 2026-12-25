"""Requests without a clear answer, and crashes just before and just after one.

The rule behind all of them: an order is never sent twice and never lost, and every open position
ends up with its stop-loss again. test_engine_failures.py has everything else that can go wrong.
"""

# mypy: disable-error-code="comparison-overlap"
# Otherwise every whole number would have to be written as a Decimal.

from dataclasses import dataclass
from decimal import Decimal

import pytest

from app.engine.models import RiskDecision
from app.strategies.interface import Signal
from bot import LONG, SHORT, Bot, close
from exchange import BOTH, CANCEL_BOTH, ORDER
from trouble import UNCLEAR, lose, once, recover, sent, try_run

D = Decimal


@dataclass(frozen=True)
class Side:
    """What a long and a short look like when nothing goes wrong. You have 0.2 BTC before."""

    opens: Signal
    # How many coins the first order trades, how many the position has, and how many close it.
    traded: Decimal
    quantity: Decimal
    closing: Decimal
    # What is left of your BTC and the bot's when both orders are done.
    left: Decimal


SIDES = {
    # The fee is taken from the coins that arrive. What is too small to sell is yours then.
    "long": Side(LONG, D("0.01978"), D("0.01976022"), D("0.01976"), D("0.20000022")),
    # So a few more are bought back than were sold, and a few of those are left over.
    "short": Side(SHORT, D("0.02"), D("0.02"), D("0.02003"), D("0.20000997")),
}
each_side = pytest.mark.parametrize("side", SIDES.values(), ids=SIDES.keys())
each_trouble = pytest.mark.parametrize("what", UNCLEAR)


@pytest.fixture
def bot(running: Bot) -> Bot:
    running.me.spot["BTC"][0] = D("0.2")
    return running


# --- No answer after sending an order, and crashes just before and just after ---


@each_side
@each_trouble
def test_opening_without_a_clear_answer(bot: Bot, what: str, side: Side) -> None:
    trouble, carried_out = UNCLEAR[what]
    once(bot, ORDER, trouble, carried_out=carried_out)
    try_run(bot, side.opens)
    if "crash" not in what:
        [order] = bot.orders("open")
        assert order.status in {"unknown", "filled"}
        assert bot.state().trouble is not None
    recover(bot)

    [order] = bot.orders("open")
    assert sent(bot, ORDER) == 1
    assert len(bot.me.orders["BTCUSDT"]) == (3 if carried_out else 0)
    if carried_out:
        assert (order.status, order.executed_quantity) == ("filled", side.traded)
        [position] = bot.positions()
        assert (position.quantity, position.protection) == (side.quantity, "placed")
        assert len(bot.placed()) == 2
    else:
        assert (order.status, order.executed_quantity) == ("never placed", 0)
        assert bot.positions() == []
        assert order.status_reason == "It never arrived at Binance."
    bot.assert_books_agree()
    # The next signal is carried out as usual.
    assert bot.decision(bot.run(side.opens)).approved
    assert len(bot.positions()) == (2 if carried_out else 1)


@each_side
@each_trouble
def test_closing_without_a_clear_answer(bot: Bot, what: str, side: Side) -> None:
    trouble, carried_out = UNCLEAR[what]
    bot.run(side.opens)
    once(bot, ORDER, trouble, carried_out=carried_out)
    try_run(bot, close(0))
    recover(bot)

    [order] = bot.orders("close")
    [position] = bot.positions()
    # One to open it, and one to close it.
    assert sent(bot, ORDER) == 2
    if carried_out:
        assert (order.status, order.executed_quantity) == ("filled", side.closing)
        assert (position.remaining, bot.placed()) == (0, [])
        assert bot.me.total("BTC") == side.left
    else:
        assert order.status == "never placed"
        # Its stop-loss was cancelled for the order, and is back.
        assert (position.remaining, position.protection) == (position.quantity, "placed")
        assert len(bot.placed()) == 2
    bot.assert_books_agree()


@each_side
@each_trouble
@pytest.mark.parametrize("both", [True, False], ids=["both", "only a stop-loss"])
def test_a_stop_loss_without_a_clear_answer(bot: Bot, what: str, both: bool, side: Side) -> None:
    trouble, carried_out = UNCLEAR[what]
    if both:
        once(bot, BOTH, trouble, carried_out=carried_out)
        try_run(bot, side.opens)
    else:
        # The first order opens the position.
        first = True

        def second(asked: str, _: dict[str, str]) -> None:
            nonlocal first
            if asked == ORDER:
                if first:
                    first = False
                else:
                    once(bot, ORDER, trouble, carried_out=carried_out)
                    if not carried_out:
                        trouble_now = bot.exchange.interfere(asked, {})
                        assert trouble_now is None

        bot.exchange.interfere = second
        opens = Signal.open_long if side.opens.kind == "open long" else Signal.open_short
        try_run(bot, opens("x", stop_loss=side.opens.stop_loss))
    recover(bot)

    [position] = bot.positions()
    assert (position.remaining, position.protection) == (position.quantity, "placed")
    # Never two, although it was placed anew if the first one never arrived.
    assert len(bot.placed("STOP_LOSS")) == 1
    assert len(bot.placed("LIMIT_MAKER")) == (1 if both else 0)
    assert sent(bot, ORDER) + sent(bot, BOTH) == (2 if carried_out else 3)
    bot.assert_books_agree()


@each_side
@each_trouble
def test_cancelling_without_a_clear_answer(bot: Bot, what: str, side: Side) -> None:
    trouble, carried_out = UNCLEAR[what]
    bot.run(side.opens)
    once(bot, CANCEL_BOTH, trouble, carried_out=carried_out)
    try_run(bot, close(0))
    recover(bot)

    [position] = bot.positions()
    if position.closed_at is None:
        assert position.protection == "placed"
        assert (len(bot.placed("STOP_LOSS")), len(bot.placed("LIMIT_MAKER"))) == (1, 1)
    else:
        assert bot.placed() == []
    assert sent(bot, ORDER) == (1 if position.closed_at is None else 2)
    bot.assert_books_agree()
    # Nothing keeps the next signal from working.
    if position.closed_at is None:
        bot.run(close(0))
        assert bot.positions()[0].closed_at is not None


def test_a_coin_is_blocked_until_its_order_is_settled(bot: Bot) -> None:
    """Another strategy cannot buy it in the meantime either."""
    bot.add_strategy("B")
    bot.add_strategy("C", pairs=["ETHUSDT"])
    once(bot, ORDER, lose, carried_out=False)
    for name, symbol in (("A", "BTCUSDT"), ("B", "BTCUSDT"), ("C", "ETHUSDT")):
        bot.scripted.next(Signal.open_long("all at once"), symbol, name)
    bot.until(bot.next_run())
    bot.round()
    assert [order.status for order in bot.orders()] == ["unknown"]
    bot.rounds(4)
    decisions: list[RiskDecision] = bot.all(RiskDecision)
    assert decisions[1].explanation == "An earlier order for this coin has no result yet."
    assert decisions[2].approved
    # It counts in every limit as if it had filled at its worst price.
    assert decisions[2].quantity * 4040 < (10000 - 998) / 10 + 1
    recover(bot)
    assert [order.status for order in bot.orders()] == ["never placed", "filled"]


def test_a_short_without_a_result_counts_as_open(bot: Bot) -> None:
    """Nobody else may sell the same coins, or spend the USDT that buying them back would take."""
    bot.add_strategy("B")
    bot.add_strategy("C", pairs=["ETHUSDT"])
    once(bot, ORDER, lose, carried_out=False)
    for name, symbol, signal in (
        ("A", "BTCUSDT", SHORT),
        ("B", "BTCUSDT", SHORT),
        ("C", "ETHUSDT", Signal.open_long("at the same time")),
    ):
        bot.scripted.next(signal, symbol, name)
    bot.until(bot.next_run())
    bot.round()
    assert [order.status for order in bot.orders()] == ["unknown"]
    bot.rounds(4)
    decisions: list[RiskDecision] = bot.all(RiskDecision)
    assert decisions[1].explanation == "An earlier order for this coin has no result yet."
    seen = bot.scripted.seen[1][1]
    assert seen.coins_available == D("0.18")
    # 0.02003 BTC at the stop-loss of 55,000, and one percent worse than that.
    needed = D("0.02003") * 55000 * D("1.01")
    assert seen.cash_available == 10000 - needed
    # Ten percent of what is left.
    assert decisions[2].approved
    assert decisions[2].quantity * 4040 < (10000 - needed) / 10
    recover(bot)
    assert [order.status for order in bot.orders()] == ["never placed", "filled"]
    assert bot.account().for_shorts == 0
