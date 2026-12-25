"""Requests without a clear answer, and crashes just before and just after one.

The rule behind all of them: an order is never sent twice and never lost, and every open buy ends
up with its stop-loss again. test_engine_failures.py has everything else that can go wrong.
"""

# mypy: disable-error-code="comparison-overlap"
# Otherwise every whole number would have to be written as a Decimal.

from decimal import Decimal

import pytest

from app.engine.models import RiskDecision
from app.strategies.interface import Signal
from bot import Bot
from exchange import BOTH, CANCEL_BOTH, ORDER
from trouble import UNCLEAR, lose, once, recover, sent, try_run

D = Decimal
BUY = Signal.buy("goes up", stop_loss=45000, take_profit=60000)
SELL = Signal.sell("enough", fraction=1)


# --- No answer after sending an order, and crashes just before and just after ---


@pytest.mark.parametrize("what", UNCLEAR)
def test_a_buy_without_a_clear_answer(running: Bot, what: str) -> None:
    bot, (trouble, carried_out) = running, UNCLEAR[what]
    once(bot, ORDER, trouble, carried_out=carried_out)
    try_run(bot, BUY)
    if "crash" not in what:
        [order] = bot.orders("buy")
        assert order.status in {"unknown", "filled"}
        assert bot.state().trouble is not None
    recover(bot)

    [order] = bot.orders("buy")
    assert sent(bot, ORDER) == 1
    assert len(bot.me.orders["BTCUSDT"]) == (3 if carried_out else 0)
    if carried_out:
        assert (order.status, order.executed_quantity) == ("filled", D("0.01978"))
        [buy] = bot.buys()
        assert (buy.quantity, buy.protection) == (D("0.01976022"), "placed")
        assert len(bot.placed()) == 2
    else:
        assert (order.status, order.executed_quantity) == ("never placed", 0)
        assert bot.buys() == []
        assert order.status_reason == "It never arrived at Binance."
    bot.assert_books_agree()
    # The next signal is carried out as usual.
    assert bot.decision(bot.run(BUY)).approved
    assert len(bot.buys()) == (2 if carried_out else 1)


@pytest.mark.parametrize("what", UNCLEAR)
def test_a_sale_without_a_clear_answer(running: Bot, what: str) -> None:
    bot, (trouble, carried_out) = running, UNCLEAR[what]
    bot.run(BUY)
    once(bot, ORDER, trouble, carried_out=carried_out)
    try_run(bot, SELL)
    recover(bot)

    [sale] = bot.orders("sell")
    [buy] = bot.buys()
    # The buy and one sale.
    assert sent(bot, ORDER) == 2
    if carried_out:
        assert (sale.status, sale.executed_quantity) == ("filled", D("0.01976"))
        assert (buy.remaining, bot.placed()) == (0, [])
    else:
        assert sale.status == "never placed"
        # Its stop-loss was cancelled for the sale, and is back.
        assert (buy.remaining, buy.protection) == (buy.quantity, "placed")
        assert len(bot.placed()) == 2
    bot.assert_books_agree()


@pytest.mark.parametrize("what", UNCLEAR)
@pytest.mark.parametrize("take_profit", [60000, None], ids=["both", "only a stop-loss"])
def test_a_stop_loss_without_a_clear_answer(
    running: Bot, what: str, take_profit: int | None
) -> None:
    bot, (trouble, carried_out) = running, UNCLEAR[what]
    if take_profit is None:
        # The first order is the buy.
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
    else:
        once(bot, BOTH, trouble, carried_out=carried_out)
    try_run(bot, Signal.buy("x", stop_loss=45000, take_profit=take_profit))
    recover(bot)

    [buy] = bot.buys()
    assert (buy.remaining, buy.protection) == (buy.quantity, "placed")
    # Never two, although it was placed anew if the first one never arrived.
    assert len(bot.placed("STOP_LOSS")) == 1
    assert len(bot.placed("LIMIT_MAKER")) == (1 if take_profit else 0)
    assert sent(bot, ORDER) + sent(bot, BOTH) == (2 if carried_out else 3)
    bot.assert_books_agree()


@pytest.mark.parametrize("what", UNCLEAR)
def test_cancelling_without_a_clear_answer(running: Bot, what: str) -> None:
    bot, (trouble, carried_out) = running, UNCLEAR[what]
    bot.run(BUY)
    once(bot, CANCEL_BOTH, trouble, carried_out=carried_out)
    try_run(bot, SELL)
    recover(bot)

    [buy] = bot.buys()
    if buy.closed_at is None:
        assert buy.protection == "placed"
        assert (len(bot.placed("STOP_LOSS")), len(bot.placed("LIMIT_MAKER"))) == (1, 1)
    else:
        assert bot.placed() == []
    assert sent(bot, ORDER) == (1 if buy.closed_at is None else 2)
    bot.assert_books_agree()
    # Nothing keeps the next sale from working.
    if buy.closed_at is None:
        bot.run(SELL)
        assert bot.buys()[0].closed_at is not None


def test_a_coin_is_blocked_until_its_order_is_settled(running: Bot) -> None:
    """Another strategy cannot buy it in the meantime either."""
    bot = running
    bot.add_strategy("B")
    bot.add_strategy("C", pairs=["ETHUSDT"])
    once(bot, ORDER, lose, carried_out=False)
    for name, symbol in (("A", "BTCUSDT"), ("B", "BTCUSDT"), ("C", "ETHUSDT")):
        bot.scripted.next(Signal.buy("all at once"), symbol, name)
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
