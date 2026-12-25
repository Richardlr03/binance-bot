"""Shorts, from the signal to the result.

Each one is a real sale of coins that you have, and a real purchase that brings them back.
test_engine.py has the same for longs.
"""

# mypy: disable-error-code="comparison-overlap"
# Otherwise every whole number would have to be written as a Decimal.

from collections import defaultdict
from decimal import Decimal

import httpx2
import pytest

from app.engine import state
from app.execution.tracker import NEEDS_MORE_USDT, NOT_FREE
from app.portfolio.models import LotDisposal
from app.strategies.interface import Signal
from bot import LONG, SHORT, Bot, close
from exchange import BOTH, ORDER
from trouble import answer, lose, once, recover, sent

D = Decimal
NO_COINS = "A short sells coins that you have, and there are none left that no long bought."


@pytest.fixture
def bot(running: Bot) -> Bot:
    """You have 10,000 USDT, and half a BTC that no strategy bought."""
    running.me.spot["BTC"][0] = D("0.5")
    return running


def exact(amount: Decimal) -> Decimal:
    """As many decimals as the database keeps."""
    return round(amount, 18)


# --- One short, from beginning to end ---


def test_a_whole_cycle(bot: Bot) -> None:
    run = bot.run(SHORT)
    signal, decision = bot.signal(run), bot.decision(run)
    assert (signal.kind, signal.reason, run.error) == ("open short", "goes down", None)
    # 10 % of 0.5 BTC, for at least 1 % less than 50,000.
    assert (decision.approved, decision.quantity, decision.limit_price) == (True, D("0.05"), 49500)
    assert decision.limiting_rule == "Allocation per trade"
    assert decision.explanation == (
        "Opens a short: sells 0.05 BTC for at least 2,475.00 USDT before the fee. "
        "The size comes from your allocation per trade."
    )
    assert all(check["ok"] for check in decision.checks)

    [order] = bot.orders("open")
    assert (order.status, order.side) == ("filled", "sell")
    assert (order.executed_quantity, order.executed_usdt) == (D("0.05"), 2500)
    # Everything counts here, also what waits in the stop-loss.
    assert (order.balance_before, order.balance_after) == (10000, D("12497.5"))
    [short] = bot.positions()
    assert (short.side, short.quantity, short.entry_price) == ("short", D("0.05"), 50000)
    # What it brought, without the fee.
    assert (short.entry_usdt, short.fees_usdt) == (D("2497.5"), D("2.5"))
    assert (short.stop_loss, short.take_profit, short.protection) == (55000, 40000, "placed")
    by_kind = {row["type"]: row for row in bot.placed()}
    assert by_kind["STOP_LOSS"]["stopPrice"] == "55000"
    assert by_kind["LIMIT_MAKER"]["price"] == "40000"
    # A little more than it sold, because the fee is taken from the coins that arrive.
    assert {(row["side"], row["origQty"]) for row in by_kind.values()} == {("BUY", "0.05006")}
    assert len({row["orderListId"] for row in by_kind.values()}) == 1

    bot.exchange.move("BTCUSDT", "48000")
    assert short.unrealised(D(48000)) == D("97.5")
    run = bot.run(close(0))
    assert bot.decision(run).explanation.startswith("Buys back 0.05006 BTC of a short for at most")
    assert bot.placed() == []
    [back] = bot.orders("close")
    assert (back.status, back.side, back.position_id) == ("filled", "buy", short.id)
    assert (back.executed_quantity, back.executed_usdt) == (D("0.05006"), D("2402.88"))
    [short], [part] = bot.positions(), bot.closes()
    assert (part.kind, part.quantity, part.entry_usdt, part.exit_usdt) == (
        "signal",
        D("0.05"),
        D("2497.5"),
        2400,
    )
    assert part.fee_usdt == exact(D("2.4") / D("0.999"))
    assert part.realised_pnl == D("2497.5") - 2400 - part.fee_usdt
    assert short.realised_pnl == back.realised_pnl == part.realised_pnl
    assert (short.remaining, short.entry_left, short.closed_at) == (0, 0, part.closed_at)

    # It is exactly what your balance says. The few coins too many are yours, for what they cost.
    more = bot.me.total("BTC") - D("0.5")
    assert more == D("0.00000994")
    paid = D("2402.88") * more / (D("0.05") + more)
    assert bot.me.total("USDT") + paid - 10000 == pytest.approx(short.realised_pnl, abs=D("1e-15"))
    bot.assert_books_agree()


def test_a_long_and_a_short_are_two_positions(bot: Bot) -> None:
    """Neither of them closes the other one, and each has its own result."""
    bot.run(LONG)
    bot.exchange.move("BTCUSDT", "49000")
    bot.run(SHORT)
    long, short = bot.positions(still_open=True)
    assert (long.side, long.entry_price, long.remaining) == ("long", 50000, long.quantity)
    assert (short.side, short.entry_price, short.remaining) == ("short", 49000, short.quantity)
    assert bot.closes() == []
    # One loses and the other one wins when the price falls to 47,000.
    assert long.unrealised(D(47000)) == long.quantity * 47000 - long.entry_usdt < 0
    assert short.unrealised(D(47000)) == short.entry_usdt - short.quantity * 47000 > 0
    assert len(bot.placed("STOP_LOSS")) == len(bot.placed("LIMIT_MAKER")) == 2
    _, seen = bot.scripted.seen[-1]
    assert [each.id for each in seen.longs] == [long.id]

    bot.exchange.move("BTCUSDT", "47000")
    bot.run(close(1))
    long, short = bot.positions()
    assert (long.closed_at, long.remaining, long.protection) == (None, long.quantity, "placed")
    assert short.closed_at is not None
    assert short.realised_pnl > 0
    bot.exchange.move("BTCUSDT", "51000")
    bot.run(close(0))
    long, short = bot.positions()
    assert long.realised_pnl > 0
    days = {day.side: day for day in bot.strategy_days()}
    assert (days["long"].opened, days["long"].realised_pnl) == (1, long.realised_pnl)
    assert (days["short"].opened, days["short"].realised_pnl) == (1, short.realised_pnl)
    bot.assert_books_agree()


def test_closing_a_long_and_opening_a_short_in_one_run(bot: Bot) -> None:
    bot.run(LONG)
    [long] = bot.positions()
    run = bot.run([Signal.close("it turns", long.id), SHORT])
    assert [decision.approved for decision in bot.decisions(run)] == [True, True]
    long, short = bot.positions()
    assert (long.closed_at is None, short.closed_at is None) == (False, True)
    assert [order.side for order in bot.orders() if order.decision_id] == ["buy", "sell", "sell"]


def test_a_stop_loss_and_a_take_profit_that_are_carried_out(bot: Bot) -> None:
    bot.run(SHORT)
    bot.exchange.move("BTCUSDT", "56000")
    bot.round(seconds=30)
    [lost], [part] = bot.positions(), bot.closes()
    assert part.kind == "stop-loss"
    # At the market price, which was above the stop-loss already.
    assert part.exit_usdt == D("0.05") * 56000
    assert lost.realised_pnl == D("2497.5") - part.exit_usdt - part.fee_usdt < -300
    [stop], [take] = bot.orders("stop-loss"), bot.orders("take-profit")
    assert (stop.status, stop.side, stop.ended_by) == ("filled", "buy", None)
    assert (take.status, take.ended_by) == ("cancelled", "Binance")

    bot.run(Signal.open_short("again", stop_loss=60000, take_profit=54000))
    bot.exchange.move("BTCUSDT", "53000")
    bot.round(seconds=30)
    _, won = bot.positions()
    assert bot.closes()[1].kind == "take-profit"
    # Exactly at its price.
    assert bot.closes()[1].exit_usdt == won.quantity * 54000
    assert won.realised_pnl > 0
    assert bot.placed() == []
    # Nothing of the money that waited with these orders is still locked.
    assert bot.me.spot["USDT"][1] == 0
    bot.assert_books_agree()


# --- Which coins a short may sell ---


def test_without_coins_there_is_no_short(bot: Bot) -> None:
    bot.me.set_funds(USDT="10000")
    decision = bot.decision(bot.run(SHORT))
    assert (decision.approved, decision.explanation) == (False, NO_COINS)
    assert bot.scripted.seen[-1][1].coins_available == 0
    # Those of a long belong to it, also when another strategy opened it.
    bot.run(LONG)
    bot.add_strategy("B")
    decision = bot.decision(bot.run(SHORT, name="B"))
    assert (decision.approved, decision.explanation) == (False, NO_COINS)
    assert len(bot.positions()) == 1
    [entry, _] = bot.log("Signal rejected")
    assert (entry.details["signal"], entry.details["reason"]) == ("open short", NO_COINS)


def test_what_you_protect_or_sell_yourself_is_not_there_for_a_short(bot: Bot) -> None:
    bot.set_limits(protected={"BTC": D("0.2")})
    row = bot.me.order("BTCUSDT", "SELL", "0.1", "70000", bot.exchange.now())
    bot.me.spot["BTC"] = [D("0.4"), D("0.1")]
    decision = bot.decision(bot.run(SHORT))
    assert bot.scripted.seen[-1][1].coins_available == D("0.2")
    assert (decision.quantity, decision.limiting_rule) == (D("0.02"), "Allocation per trade")
    # A second one takes its part of what is left.
    assert bot.decision(bot.run(SHORT)).quantity == D("0.018")
    assert bot.scripted.seen[-1][1].coins_available == D("0.18")
    assert row["status"] == "NEW"


def test_a_long_that_opened_before_keeps_its_coins(bot: Bot) -> None:
    """All of yours can be sold short, and the long can still be sold."""
    bot.set_limits(allocation_per_trade=D(1))
    bot.run(Signal.open_long("one", stop_loss=45000))
    # Everything that was there is in the long now, so there has to be new money for shorts.
    bot.me.spot["USDT"][0] += 10000
    for _ in range(4):
        bot.run(Signal.open_short("as much as possible", stop_loss=55000))
    [long, *shorts] = bot.positions()
    sold = sum(short.quantity for short in shorts)
    assert D("0.49") < sold <= D("0.5")
    assert bot.me.total("BTC") >= long.remaining
    bot.run(close(0))
    [long, *shorts] = bot.positions()
    assert long.closed_at is not None
    assert all(short.closed_at is None for short in shorts)
    bot.assert_books_agree()


# --- A short needs a stop-loss, and the USDT for it ---


def test_a_short_needs_a_stop_loss(bot: Bot) -> None:
    decision = bot.decision(bot.run(Signal.open_short("no stop-loss")))
    assert not decision.approved
    assert decision.explanation.startswith("A short needs a stop-loss")
    assert bot.orders() == []
    decision = bot.decision(bot.run(Signal.open_short("below", stop_loss=49000)))
    assert decision.explanation == "The stop-loss is not possible at this price."
    # Yours from the Risk management page counts, above the price.
    bot.set_limits(default_stop_loss=D("0.05"), default_take_profit=D("0.1"))
    bot.run(Signal.open_short("with your default"))
    [short] = bot.positions()
    assert (short.stop_loss, short.take_profit, short.protection) == (52500, 45000, "placed")


def test_what_a_short_brought_is_kept_for_buying_back(bot: Bot) -> None:
    """Otherwise a long could spend it, and nobody could close the short any more."""
    bot.me.set_funds(USDT="100", BTC="0.5")
    decision = bot.decision(bot.run(SHORT))
    # Not ten percent of the coins, because 100 USDT are not enough for the loss of that much.
    assert (decision.approved, decision.limiting_rule) == (True, "USDT to buy it back")
    [short] = bot.positions()
    account = bot.account()
    back = D("0.01617")
    assert short.quantity == D("0.01615")
    # At the stop-loss, and one percent worse than that.
    assert account.for_shorts == back * 55000 * D("1.01")
    assert account.usdt == 100 + short.entry_usdt
    assert account.free == account.usdt - account.for_shorts < 10
    decision = bot.decision(bot.run(LONG))
    assert not decision.approved
    assert decision.explanation.startswith("Too small for Binance: worth")
    bot.run(close(0))
    account = bot.account()
    assert (account.for_shorts, account.free) == (0, account.usdt)


@pytest.mark.parametrize("locked", ["0", "1", "1.2"])
@pytest.mark.parametrize("ends", ["stop-loss", "take-profit", "signal"])
def test_it_does_not_matter_what_binance_locks(bot: Bot, locked: str, ends: str) -> None:
    """Its documentation does not say how much waits with the stop-loss of a short."""
    bot.exchange.locks = D(locked)
    bot.run(SHORT)
    [short] = bot.positions()
    assert short.protection == "placed"
    waits = D("0.05006") * 55000 * D(locked)
    assert bot.me.spot["USDT"] == [D("12497.5") - waits, waits]
    account = bot.account()
    assert account.usdt == D("12497.5")
    assert account.free == D("12497.5") - max(waits, account.for_shorts)
    if ends == "signal":
        bot.run(close(0))
    else:
        bot.exchange.move("BTCUSDT", "55000" if ends == "stop-loss" else "40000")
        bot.round(seconds=30)
    [short], [part] = bot.positions(), bot.closes()
    assert (short.closed_at is not None, part.kind) == (True, ends)
    assert bot.me.spot["USDT"][1] == 0
    bot.assert_books_agree()


def test_binance_wants_more_usdt_than_there_is(bot: Bot) -> None:
    """Then a short cannot have a stop-loss, so the bot buys it back and opens no more of them."""
    bot.me.set_funds(USDT="100", BTC="0.5")
    bot.exchange.locks = D("1.2")
    bot.run(SHORT)
    [short] = bot.positions()
    assert (short.closed_at is not None, bot.closes()[0].kind) == (True, "unprotected")
    assert sent(bot, BOTH) == 3
    assert bot.placed() == []
    [entry] = bot.log("A stop-loss or take-profit is not possible")
    assert entry.details["position"] == f"short #{short.id}"
    [pair] = bot.pairs()
    assert (pair.enabled, pair.reason) == (False, NEEDS_MORE_USDT)
    runs = len(bot.signals())
    bot.until(bot.next_run())
    bot.round()
    assert len(bot.signals()) == runs
    assert len(bot.orders("open")) == 1


def test_the_price_passes_the_stop_loss_before_it_is_placed(bot: Bot) -> None:
    def rise(asked: str, _: dict[str, str]) -> None:
        if asked == ORDER:
            bot.exchange.interfere_after = lambda *_: None
            bot.exchange.move("BTCUSDT", "56000")

    bot.exchange.interfere_after = rise
    bot.run(SHORT)
    [short] = bot.positions()
    assert short.closed_at is not None
    assert short.protection_note is not None
    assert "The price has passed it already." in short.protection_note
    [back] = bot.orders("unprotected")
    assert (back.status, back.side, back.executed_usdt) == ("filled", "buy", D("0.05006") * 56000)


def test_your_order_takes_the_usdt_for_a_stop_loss(bot: Bot) -> None:
    """The bot says so, and places it as soon as that is possible."""

    def take_it(asked: str, _: dict[str, str]) -> None:
        if asked == ORDER:
            bot.exchange.interfere_after = lambda *_: None
            free = bot.me.spot["USDT"][0]
            bot.me.spot["USDT"] = [D(10), free - 10]

    bot.exchange.interfere_after = take_it
    bot.run(SHORT)
    [short] = bot.positions()
    assert (short.protection, short.protection_note) == ("needed", NOT_FREE["short"])
    bot.rounds(60)
    assert len(bot.log("A stop-loss or take-profit cannot be placed")) == 1
    assert bot.positions()[0].closed_at is None
    bot.me.spot["USDT"] = [bot.me.total("USDT"), D(0)]
    bot.round(seconds=30)
    [short] = bot.positions()
    assert (short.protection, short.protection_note) == ("placed", None)


def test_you_spend_the_usdt_of_a_short(bot: Bot) -> None:
    """Binance then cannot buy it back at its stop-loss. The bot warns, and tries what it can."""
    bot.exchange.locks = D(0)
    bot.run(SHORT)
    bot.me.spot["USDT"][0] = D(1000)
    bot.rounds(60)
    [entry] = bot.log("Too little USDT for the open shorts")
    assert entry.details == {
        "needed at their stop-losses": "2780.83 USDT",
        "there": "1000.00 USDT",
    }
    assert bot.account().free < 0
    # Nothing else can be opened meanwhile.
    assert not bot.decision(bot.run(LONG)).approved
    # 1,000 USDT are enough for a part of it.
    bot.exchange.move("BTCUSDT", "56000")
    bot.rounds(60)
    [short] = bot.positions()
    assert short.closed_at is None
    assert D("0.03") < short.remaining < D("0.035")
    assert short.protection == "refused"
    assert short.protection_note is not None
    assert NOT_FREE["short"] in short.protection_note
    # And for the rest as soon as there is more.
    bot.me.spot["USDT"][0] += 5000
    bot.rounds(10)
    [short] = bot.positions()
    assert short.closed_at is not None
    assert {part.kind for part in bot.closes()} == {"stop-loss", "unprotected"}
    bot.assert_books_agree()


# --- How much is filled ---


def test_only_what_was_sold_is_recorded_and_protected(bot: Bot) -> None:
    bot.exchange.offer("BTCUSDT", bids={"50000": "0.02", "49900": "0.01", "49400": "1"})
    bot.run(SHORT)
    [order], [short] = bot.orders("open"), bot.positions()
    assert (order.status, order.executed_quantity) == ("partly filled", D("0.03"))
    assert (short.quantity, short.entry_usdt) == (D("0.03"), D(1499) * D("0.999"))
    # The average of the two prices.
    assert round(short.entry_price, 2) == D("49966.67")
    assert {row["origQty"] for row in bot.placed()} == {"0.03004"}
    bot.assert_books_agree()


def test_a_close_that_fills_in_part_puts_the_protection_back(bot: Bot) -> None:
    bot.run(SHORT)
    bot.exchange.offer("BTCUSDT", asks={"50000": "0.02"})
    bot.run(close(0))
    [order], [short] = bot.orders("close"), bot.positions()
    # The fee was taken from the 0.02 that arrived.
    assert (order.status, short.remaining) == ("partly filled", D("0.03002"))
    assert short.protection == "placed"
    assert {row["origQty"] for row in bot.placed()} == {"0.03006"}
    bot.assert_books_agree()


def test_a_part_of_a_short_can_be_closed(bot: Bot) -> None:
    bot.run(SHORT)
    run = bot.run(close(0, fraction=0.5))
    assert bot.signal(run).request == {"position": 1, "fraction": "0.5"}
    [short] = bot.positions()
    assert bot.orders("close")[0].executed_quantity == D("0.02503")
    # A round number of coins was bought, so it is a little more than half.
    assert short.remaining == D("0.05") - D("0.02503") * D("0.999")
    assert (short.closed_at, short.protection) == (None, "placed")
    assert round(short.entry_left / short.entry_usdt, 9) == round(short.remaining / D("0.05"), 9)
    bot.run(close(0))
    assert bot.positions()[0].closed_at is not None
    bot.assert_books_agree()


def test_a_take_profit_that_fills_in_part_leaves_the_rest_protected(bot: Bot) -> None:
    bot.run(SHORT)
    [take_profit] = bot.placed("LIMIT_MAKER")
    bot.exchange.fill_part(bot.me, take_profit, "0.02")
    assert bot.placed("STOP_LOSS") == []
    bot.round(seconds=30)
    [short] = bot.positions()
    assert (short.remaining, short.protection) == (D("0.03002"), "placed")
    assert {(row["type"], row["origQty"]) for row in bot.placed()} == {
        ("STOP_LOSS", "0.03006"),
        ("LIMIT_MAKER", "0.03006"),
    }
    assert [part.kind for part in bot.closes()] == ["take-profit"]
    bot.assert_books_agree()


def test_fees_paid_with_bnb(bot: Bot) -> None:
    bot.me.spot["BNB"][0] = D(1)
    bot.exchange.pay_in_bnb.add(bot.me.uid)
    bot.run(SHORT)
    [short] = bot.positions()
    # A quarter less.
    assert (short.entry_usdt, short.fees_usdt) == (2500 - D("1.875"), D("1.875"))
    bot.run(close(0))
    [short] = bot.positions()
    assert short.realised_pnl == -2 * D("1.875")
    # The coins for a fee that was paid with BNB are yours.
    assert bot.me.total("BTC") == D("0.50006")


def test_a_short_that_became_tiny_can_still_be_closed(bot: Bot) -> None:
    """Worth 2 USDT, which is too little for an order. So the bot buys more, and that is yours."""
    bot.me.set_funds(USDT="1000", BTC="0.002")
    bot.run(Signal.open_short("a small one", stop_loss=55000))
    [short] = bot.positions()
    assert short.quantity == D("0.0002")
    bot.exchange.move("BTCUSDT", "10000")
    assert bot.decision(bot.run(close(0))).approved
    [short] = bot.positions()
    assert (short.closed_at is not None, short.remaining) == (True, 0)
    [back] = bot.orders("close")
    assert back.executed_quantity == D("0.0005")
    assert bot.me.total("BTC") == D("0.0018") + D("0.0005") * D("0.999")
    assert round(short.realised_pnl, 2) == D("7.99")
    bot.assert_books_agree()


# --- Limits ---


def test_shorts_count_like_longs_in_your_limits(bot: Bot) -> None:
    bot.set_limits(max_per_coin=D("0.05"))
    first = bot.decision(bot.run(SHORT))
    # 5 % of 35,000.
    assert (first.limiting_rule, first.quantity) == ("Maximum per coin", D("0.035"))
    second = bot.decision(bot.run(SHORT))
    assert not second.approved
    assert second.explanation == "The open shorts of this coin are worth as much as you allow."
    bot.set_limits(max_per_coin=D(1), max_exposure=D("0.05"))
    third = bot.decision(bot.run(SHORT))
    assert third.explanation == "All open shorts together are worth as much as you allow."
    # What they sold still counts, because they will buy it back.
    account = bot.account()
    assert account.shorts_usdt == D("0.035") * 50000
    assert account.exposure == D("0.5") * 50000


def test_the_budget_of_a_strategy_is_for_both_sides(bot: Bot) -> None:
    bot.add_strategy("B", budget="1500")
    decision = bot.decision(bot.run(SHORT, name="B"))
    assert (decision.approved, decision.limiting_rule) == (True, "Budget of the strategy")
    assert decision.quantity == D("0.03")
    decision = bot.decision(bot.run(LONG, name="B"))
    # Only the fee of the short is left of it.
    assert (decision.approved, decision.limiting_rule) == (False, "Budget of the strategy")
    assert bot.decision(bot.run(SHORT)).approved


def test_the_daily_limit_sees_the_loss_of_a_short(bot: Bot) -> None:
    """Your account does not show it: the coins that you still have win more than it loses."""
    bot.set_limits(max_daily_loss=D("0.01"))
    bot.round(seconds=30)
    bot.run(Signal.open_short("too early", stop_loss=70000))
    bot.exchange.move("BTCUSDT", "58000")
    bot.round(seconds=30)
    today = bot.today()
    assert today.pnl > 3000
    assert today.positions_pnl == D("2497.5") - D("0.05") * 58000 == today.lowest_pnl
    assert today.limit_hit_at is not None
    [entry] = bot.log("Daily loss limit reached")
    assert entry.details == {
        "lost": "402.50 USDT",
        "limit": "350.00 USDT",
        "by": "the bot's positions",
    }
    for signal in (SHORT, LONG):
        decision = bot.decision(bot.run(signal))
        assert decision.explanation == "The most that you want to lose in a day is reached."
    # What is open can still be closed.
    assert bot.decision(bot.run(close(0))).approved


# --- Your account next to the bot ---


def account_says(bot: Bot) -> dict[int | None, Decimal]:
    """The result of every order that closed something, as on the pages about your account."""
    bot.read_account()
    bot.owner.assert_figures_balance(bot.me)
    found: dict[int | None, Decimal] = defaultdict(Decimal)
    for part in bot.all(LotDisposal, asset="BTC"):
        found[part.order_id] += part.realised_pnl
    return found


def test_your_account_counts_the_same_as_the_bot(bot: Bot) -> None:
    """A sale that opens a short does not close the long, and the history says so too."""
    bot.run(LONG)
    bot.exchange.move("BTCUSDT", "49000")
    bot.run(SHORT)
    assert account_says(bot) == {}
    btc = bot.owner.assets()["BTC"]
    long, short = bot.positions()
    assert btc.quantity == D("0.5") + long.quantity - short.quantity
    assert (btc.in_shorts, btc.shorts_entry) == (short.quantity, short.entry_usdt)
    # No record says where yours came from, so they cost what they were worth when that was noticed.
    assert btc.cost == D("0.5") * 49000 + long.entry_usdt - short.entry_usdt

    bot.exchange.move("BTCUSDT", "47000")
    bot.run(close(1))
    bot.exchange.move("BTCUSDT", "51000")
    bot.run(close(0))
    [first, second] = bot.orders("close")
    results = account_says(bot)
    assert results.keys() == {first.binance_order_id, second.binance_order_id}
    assert results[first.binance_order_id] == pytest.approx(bot.positions()[1].realised_pnl)
    assert results[second.binance_order_id] == pytest.approx(bot.positions()[0].realised_pnl)
    kinds = [(part.kind, part.held_seconds) for part in bot.all(LotDisposal, asset="BTC")]
    assert kinds == [("short", 3600), ("sale", 3 * 3600)]


def test_the_history_can_know_a_trade_before_the_bot_does(bot: Bot) -> None:
    """The bot asks again when an answer gets lost. Until then the coins look like yours."""
    once(bot, ORDER, lose, carried_out=True)
    bot.run(SHORT)
    assert bot.positions() == []
    [sold] = account_says(bot).values()
    assert sold == pytest.approx(D("-2.5"))
    bot.rounds(5)
    assert len(bot.positions()) == 1
    assert account_says(bot) == {}


# --- You, and the emergency stop ---


def test_you_sell_your_coins_while_a_short_is_open(bot: Bot) -> None:
    """It only needs USDT, so it stays as it is."""
    bot.run(SHORT)
    bot.exchange.sell_by_hand(bot.me, "BTCUSDT", "0.45")
    bot.round(seconds=30)
    bot.owner.work()
    bot.round(seconds=30)
    [short] = bot.positions()
    assert (short.remaining, short.protection, bot.closes()) == (D("0.05"), "placed", [])
    assert bot.log("Coins of the bot were gone") == []
    bot.run(close(0))
    assert bot.positions()[0].closed_at is not None
    assert bot.me.total("BTC") == D("0.05000994")


def test_you_cancel_the_stop_loss_of_a_short(bot: Bot) -> None:
    bot.run(SHORT)
    [stop_loss] = bot.placed("STOP_LOSS")
    bot.exchange.cancel_by_hand(bot.me, stop_loss)
    bot.rounds(40)
    [short] = bot.positions()
    assert (short.protection, bot.placed()) == ("removed", [])
    # Even above it, because that was your decision.
    bot.exchange.move("BTCUSDT", "57000")
    bot.rounds(40)
    assert bot.positions()[0].closed_at is None
    bot.run(close(0))
    assert bot.positions()[0].closed_at is not None


def test_a_rejected_close_leaves_the_short_protected(bot: Bot) -> None:
    bot.run(SHORT)
    no = answer(400, {"code": -1013, "msg": "Filter failure: SOMETHING_NEW"})
    once(bot, ORDER, no, carried_out=False)
    bot.run(close(0))
    [order], [short] = bot.orders("close"), bot.positions()
    assert order.status == "rejected"
    assert (short.remaining, short.protection) == (D("0.05"), "placed")
    bot.run(close(0))
    assert bot.positions()[0].closed_at is not None


def test_an_emergency_stop_buys_nothing_back(bot: Bot) -> None:
    def trouble(asked: str, _: dict[str, str]) -> httpx2.Response | None:
        if asked == BOTH:
            bot.change(lambda db: state.emergency_stop(db, bot.clock.now, "tester"))
            return httpx2.Response(400, json={"code": -2010, "msg": "Not today."})
        return None

    bot.exchange.interfere = trouble
    bot.run(SHORT)
    bot.rounds(20)
    [short] = bot.positions()
    assert (short.protection, short.closed_at, bot.orders("unprotected")) == ("refused", None, [])
    bot.change(lambda db: state.lift_emergency_stop(db, bot.clock.now, "tester"))
    bot.rounds(10)
    assert bot.positions()[0].closed_at is not None


def test_a_restart_goes_on_where_it_was(bot: Bot) -> None:
    bot.run(SHORT)
    bot.clock.advance(minutes=30)
    bot.exchange.move("BTCUSDT", "39000")
    bot.restart()
    recover(bot)
    assert bot.closes()[0].kind == "take-profit"
    assert bot.decision(bot.run(Signal.open_short("again", stop_loss=45000))).approved
