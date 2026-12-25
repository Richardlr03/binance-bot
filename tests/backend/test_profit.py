"""Cost, profit and daily values, compared with examples that were worked out by hand.

The random histories at the end are compared with a second, much simpler calculation that keeps
every single coin apart.
"""

import random
from collections import defaultdict, deque
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from app.portfolio.models import Role, TransactionType
from app.portfolio.profit import (
    Amount,
    Day,
    Gap,
    Holding,
    LedgerEvent,
    PositionTrade,
    Results,
    end_of,
    grow,
    work_out,
)
from app.portfolio.records import plain

D = Decimal
# So small that it can only come from rounding at the last of 80 digits.
ROUNDING = D("1e-50")
NONE = D(0)


def on(day: int, time: str = "12:00") -> datetime:
    hour, minute = time.split(":")
    return datetime(2026, 3, 1, int(hour), int(minute), tzinfo=UTC) + timedelta(days=day - 1)


def march(day: int) -> date:
    return on(day).date()


def numbers(*values: str | int) -> tuple[Decimal, ...]:
    return tuple(D(value) for value in values)


def numbers_as_list(*values: str | int) -> list[Decimal]:
    return list(numbers(*values))


def entry(role: Role, amount: str | Decimal, asset: str) -> Amount:
    leaves = role in {"given", "fee", "paid out"}
    return Amount(asset, -D(amount) if leaves else D(amount), role)


@dataclass
class Prices:
    """For each coin its price from a moment on. Before the first moment it has none."""

    steps: Mapping[str, Mapping[datetime, str]]

    def __call__(self, asset: str, moment: datetime) -> Decimal | None:
        known = [price for since, price in self.steps.get(asset, {}).items() if since < moment]
        return D(known[-1]) if known else None

    def now(self, moment: datetime) -> dict[str, Decimal | None]:
        return {asset: self(asset, moment) for asset in self.steps}


@dataclass
class History:
    """Builds a history in the order in which it is written down."""

    prices: Mapping[str, Mapping[int, str]] = field(default_factory=dict)
    events: list[LedgerEvent] = field(default_factory=list)

    def add(
        self,
        kind: TransactionType,
        when: datetime,
        *amounts: Amount,
        symbol: str | None = None,
        order: int | None = None,
        positions: tuple[PositionTrade, ...] = (),
    ) -> None:
        number = len(self.events) + 1
        self.events.append(LedgerEvent(kind, when, amounts, number, symbol, order, positions))

    def deposit(self, when: datetime, amount: str, asset: str) -> None:
        self.add("deposit", when, entry("received", amount, asset))

    def buy(
        self,
        when: datetime,
        quantity: str,
        pair: str,
        value: str,
        fee: str = "",
        order: int = 0,
        positions: tuple[PositionTrade, ...] = (),
    ) -> None:
        base, quote = pair.split("/")
        sides = entry("received", quantity, base), entry("given", value, quote)
        self._trade(when, pair, sides, fee, order, positions)

    def sell(
        self,
        when: datetime,
        quantity: str,
        pair: str,
        value: str,
        fee: str = "",
        order: int = 0,
        positions: tuple[PositionTrade, ...] = (),
    ) -> None:
        base, quote = pair.split("/")
        sides = entry("given", quantity, base), entry("received", value, quote)
        self._trade(when, pair, sides, fee, order, positions)

    def _trade(
        self,
        when: datetime,
        pair: str,
        sides: tuple[Amount, Amount],
        fee: str,
        order: int,
        positions: tuple[PositionTrade, ...],
    ) -> None:
        fees = [entry("fee", *fee.split())] if fee else []
        number = order or len(self.events) + 1000
        symbol = pair.replace("/", "")
        self.add("trade", when, *sides, *fees, symbol=symbol, order=number, positions=positions)

    def end(self, when: datetime, position: int, symbol: str = "SOLUSDT") -> None:
        """Of a position of the bot."""
        ended = closes(position, 0)
        event = LedgerEvent("position closed", when, (), symbol=symbol, positions=ended)
        self.events.append(event)

    def differs(self, when: datetime, amount: str, asset: str) -> None:
        amounts = (Amount(asset, D(amount), "received"),)
        self.events.append(LedgerEvent("difference", when, amounts))

    def work_out(self, until: datetime, without: str = "") -> Results:
        """Prices change at midnight, so each day has one price. `without` is a coin that has no
        price at the end."""
        prices = Prices(
            {
                asset: {on(day, "00:00"): price for day, price in steps.items()}
                for asset, steps in self.prices.items()
            }
        )
        price_now = {coin: price for coin, price in prices.now(until).items() if coin != without}
        results = work_out(self.events, prices, price_now, until)
        for day in results.days:
            check_that_it_balances(day)
        check_the_lots(results)
        return results


def check_that_it_balances(day: Day) -> None:
    totals = day.totals
    gained = day.value - (totals.put_in - totals.taken_out)
    explained = (
        totals.realised
        + day.unrealised
        + totals.rewards
        + totals.withdrawn_gains
        - totals.withdrawal_fees
    )
    assert abs(gained - explained) < ROUNDING


def check_the_lots(results: Results) -> None:
    """The coins that are left in the lots are the ones that you hold, at the same cost.

    Those that an open short sold are still there, because it will buy them back.
    """
    left: dict[str, list[Decimal]] = defaultdict(lambda: [D(0), D(0)])
    for lot in results.lots:
        left[lot.asset][0] += lot.remaining
        left[lot.asset][1] += lot.remaining_cost
    held = results.days[-1].holdings if results.days else {}
    for asset in (left.keys() | held.keys()) - {"USDT"}:
        quantity, cost = left[asset]
        coin = held.get(asset, Holding(D(0), None, D(0)))
        assert quantity == coin.quantity + coin.in_shorts, asset
        assert abs(cost - coin.cost - coin.shorts_entry) < ROUNDING, asset


def opens(position: int, quantity: str | int) -> tuple[PositionTrade]:
    return (PositionTrade(position, opened=True, quantity=D(quantity)),)


def closes(position: int, quantity: str | int) -> tuple[PositionTrade]:
    return (PositionTrade(position, opened=False, quantity=D(quantity)),)


def gains(results: Results) -> list[tuple[str, str, str]]:
    return [(item.kind, item.asset, plain(item.gain)) for item in results.disposals]


# --- Trades ---


def test_buying_and_selling_with_fees_in_the_coins_themselves() -> None:
    history = History({"BTC": {1: "50000", 2: "60000"}})
    history.deposit(on(1, "09:00"), "10000", "USDT")
    # Binance takes the fee of a purchase off the bought coins: 0.0999 BTC arrive, for 5000 USDT.
    history.buy(on(1), "0.1", "BTC/USDT", "5000", fee="0.0001 BTC")
    history.sell(on(2), "0.0999", "BTC/USDT", "5994", fee="5.994 USDT")
    first, second = history.work_out(on(2, "20:00")).days

    # 5000 USDT and 0.0999 x 50000 = 4995 in BTC. The fee was worth 0.0001 x 50000 = 5.
    assert first.value == D("9995")
    assert (first.totals.realised, first.unrealised) == numbers(0, "-5")
    assert first.holdings["BTC"].cost == D("5000")
    assert (first.totals.trading_fees, first.totals.trades) == (D("5"), 1)

    # 5994 received, less the fee of 5.994, less the cost of 5000.
    assert (second.totals.realised, second.unrealised) == numbers("988.006", 0)
    assert second.value == D("10988.006")
    assert second.totals.put_in - second.totals.taken_out == D("10000")
    assert (second.totals.trading_fees, second.totals.trades) == (D("10.994"), 2)
    # 9995 / 10000 on the first day, and then 10988.006 / 9995.
    assert first.growth_index == D("0.9995")
    assert abs(second.growth_index - D("1.0988006")) < ROUNDING


def test_fees_that_are_paid_in_bnb() -> None:
    history = History({"BTC": {1: "50000"}, "BNB": {1: "600", 2: "640", 3: "580"}})
    history.deposit(on(1), "10000", "USDT")
    history.deposit(on(1), "1", "BNB")
    history.buy(on(2), "0.1", "BTC/USDT", "5000", fee="0.00625 BNB")
    history.sell(on(3), "0.1", "BTC/USDT", "6000", fee="0.01 BNB")
    results = history.work_out(on(3, "20:00"))

    # The first fee was worth 0.00625 x 640 = 4, so the BTC cost 5004. That BNB had cost 3.75.
    # The second one was worth 0.01 x 580 = 5.8, and had cost 6. The sale made 6000 - 5.8 - 5004.
    assert gains(results) == [
        ("fee", "BNB", "0.25"),
        ("sale", "BTC", "990.2"),
        ("fee", "BNB", "-0.2"),
    ]
    last = results.days[-1]
    assert last.totals.realised == D("990.25")
    assert last.totals.trading_fees == D("9.8")
    assert last.holdings["BNB"].quantity == D("0.98375")
    assert last.holdings["BNB"].cost == D("590.25")


def test_the_oldest_coins_are_sold_first() -> None:
    history = History({"SOL": {1: "100", 2: "200", 4: "300"}})
    history.deposit(on(1), "1000", "USDT")
    history.buy(on(1), "1", "SOL/USDT", "100")
    history.buy(on(2), "1", "SOL/USDT", "200")
    history.sell(on(4), "1.5", "SOL/USDT", "450", fee="0.3 USDT", order=7)
    results = history.work_out(on(4, "20:00"))

    # One coin from the first purchase, for 300 - 0.2 - 100, and half of the second one, for
    # 150 - 0.1 - 100.
    first, second = results.disposals
    assert (first.quantity, first.proceeds, first.fee, first.cost) == numbers(1, 300, "0.2", 100)
    parts = second.quantity, second.proceeds, second.fee, second.cost
    assert parts == numbers("0.5", 150, "0.1", 100)
    assert (first.gain, second.gain) == (D("199.8"), D("49.9"))
    assert (first.held, second.held) == (timedelta(days=3), timedelta(days=2))
    assert {(item.symbol, item.order_id) for item in results.disposals} == {("SOLUSDT", 7)}
    assert [(lot.remaining, lot.remaining_cost) for lot in results.lots] == [
        numbers(0, 0),
        numbers("0.5", 100),
    ]


def test_an_order_that_is_filled_in_parts_is_one_trade() -> None:
    history = History({"BTC": {1: "50000"}})
    history.deposit(on(1), "10000", "USDT")
    for part in ("0.01", "0.02", "0.03"):
        history.buy(on(1), part, "BTC/USDT", str(D(part) * 50000), order=7)
    history.buy(on(2), "0.01", "BTC/USDT", "500", order=8)
    # Every pair counts its orders by itself.
    history.buy(on(2), "0.01", "BTC/USDC", "500", order=7)
    first, second = history.work_out(on(2)).days
    assert (first.totals.trades, second.totals.trades) == (1, 3)


def test_a_trade_between_two_coins() -> None:
    history = History({"BTC": {1: "50000", 2: "60000"}, "SOL": {1: "150"}})
    history.deposit(on(1), "1", "BTC")
    # 0.1 BTC was worth 6000 and had cost 5000. The fee of 0.02 SOL is taken off the 40 SOL.
    history.buy(on(2), "40", "SOL/BTC", "0.1", fee="0.02 SOL")
    # 0.05 BTC was worth 3000. A quarter of 39.98 SOL had cost 1500.75 (rounded), and the fee was
    # worth 0.0001 x 60000 = 6.
    history.sell(on(2, "13:00"), "9.995", "SOL/BTC", "0.05", fee="0.0001 BTC")
    results = history.work_out(on(2, "20:00"))

    (sold_btc, sold_sol) = results.disposals
    assert (sold_btc.asset, sold_sol.asset) == ("BTC", "SOL")
    assert sold_btc.gain == 1000
    assert (sold_sol.proceeds, sold_sol.fee, sold_sol.cost) == numbers(3000, 6, 1500)
    last = results.days[-1]
    # The fee of 0.02 SOL was worth 0.02 x 6000 / 40 = 3.
    assert last.totals.trading_fees == 9
    # 0.9 BTC at 50000 are left, and 0.0499 BTC came in for 3000 - 6.
    assert last.holdings["BTC"].cost == 45000 + 2994


def test_selling_usdt_for_other_money() -> None:
    history = History({"TRY": {1: "0.025"}})
    history.deposit(on(1), "1000", "USDT")
    # On this pair, USDT is what is sold. The fee is taken off the TRY that come in.
    history.sell(on(1), "100", "USDT/TRY", "4000", fee="4 TRY")
    results = history.work_out(on(1, "20:00"))
    (day,) = results.days
    # The TRY cost 100 USDT, and 3996 of them are worth 99.90.
    assert day.holdings["TRY"].cost == 100
    assert day.holdings["TRY"].value == D("99.9")
    assert (day.totals.realised, day.unrealised) == numbers(0, "-0.1")
    assert day.totals.trading_fees == D("0.1")
    assert results.disposals == []


def test_a_side_that_binance_rounded_to_nothing() -> None:
    history = History({"SHIB": {1: "0.00002"}, "BTC": {1: "50000"}})
    history.deposit(on(1), "100", "SHIB")
    history.add("trade", on(1), entry("given", "1", "SHIB"), symbol="SHIBBTC", order=1)
    history.add("trade", on(1), entry("received", "2", "SHIB"), symbol="SHIBBTC", order=2)
    (day,) = history.work_out(on(1, "20:00")).days
    assert day.holdings["SHIB"].quantity == 101
    # One was sold for nothing, and two came in for nothing.
    assert day.totals.realised == D("-0.00002")
    assert day.unrealised == D("0.00004")
    assert day.complete


# --- Positions of the bot ---


def test_a_long_does_not_sell_your_older_coins() -> None:
    history = History({"SOL": {1: "100", 2: "200", 3: "300"}})
    history.deposit(on(1), "1000", "USDT")
    history.buy(on(1), "1", "SOL/USDT", "100")
    history.buy(on(2), "2", "SOL/USDT", "400", fee="0.4 USDT", positions=opens(1, 2))
    history.sell(on(3), "2", "SOL/USDT", "600", fee="0.6 USDT", positions=closes(1, 2))
    history.end(on(3), 1)
    results = history.work_out(on(3, "20:00"))
    # 600 - 0.6 - 400.4, and not 600 - 0.6 for one of 100 and one of 200.2.
    assert gains(results) == [("sale", "SOL", "199")]
    [sold] = results.disposals
    assert (sold.quantity, sold.held) == (D(2), timedelta(days=1))
    last = results.days[-1]
    # Yours is still there, for what it had cost.
    assert (last.holdings["SOL"].quantity, last.holdings["SOL"].cost) == numbers(1, 100)
    assert (last.totals.realised, last.unrealised) == numbers(199, 200)


def test_a_long_that_was_filled_in_many_trades_has_one_average_cost() -> None:
    history = History({"SOL": {1: "100"}})
    history.deposit(on(1), "1000", "USDT")
    history.buy(on(1), "1", "SOL/USDT", "100", order=7, positions=opens(1, 1))
    history.buy(on(1), "3", "SOL/USDT", "340", order=7, positions=opens(1, 3))
    history.sell(on(2), "1", "SOL/USDT", "130", order=8, positions=closes(1, 1))
    results = history.work_out(on(2, "20:00"))
    # Four coins for 440, so one of them cost 110.
    assert gains(results) == [("sale", "SOL", "20")]
    [lot] = results.lots
    assert (lot.quantity, lot.cost, lot.remaining, lot.remaining_cost) == numbers(4, 440, 3, 330)


def test_a_short_counts_when_it_is_bought_back() -> None:
    history = History({"BTC": {1: "40000", 2: "50000", 3: "48000"}})
    history.deposit(on(1), "1", "BTC")
    history.sell(on(2), "0.1", "BTC/USDT", "5000", fee="5 USDT", positions=opens(1, "0.1"))
    history.buy(
        on(3), "0.1002", "BTC/USDT", "4809.6", fee="0.0001002 BTC", positions=closes(1, "0.1")
    )
    history.end(on(3), 1, "BTCUSDT")
    results = history.work_out(on(3, "20:00"))
    _, second, third = results.days

    # Nothing is realised yet. What it got is taken off the cost of your coins.
    assert second.totals.realised == 0
    btc = second.holdings["BTC"]
    assert (btc.quantity, btc.cost) == numbers("0.9", 35005)
    assert (btc.in_shorts, btc.shorts_entry) == numbers("0.1", 4995)
    # Your coin won 10,000 since the first day, and opening the short cost its fee.
    assert second.unrealised == 9995
    assert second.totals.trading_fees == 5

    # 0.1000998 BTC came in for 4809.60, and 0.1 of them were needed.
    [closed] = results.disposals
    paid = D("4809.6") * D("0.1") / D("0.1000998")
    assert (closed.kind, closed.asset, closed.lot) == ("short", "BTC", None)
    assert (closed.quantity, closed.proceeds, closed.cost) == (D("0.1"), D(4995), paid)
    assert closed.held == timedelta(days=1)
    assert third.totals.realised == closed.gain == 4995 - paid
    btc = third.holdings["BTC"]
    assert (btc.quantity, btc.in_shorts, btc.shorts_entry) == numbers("1.0000998", 0, 0)
    # Yours cost what they always did, and the few that were too many what was paid for them.
    assert abs(btc.cost - (40000 + D("4809.6") - paid)) < ROUNDING
    assert [lot.remaining for lot in results.lots] == numbers_as_list(1, "0.0000998")


def test_a_long_and_a_short_at_the_same_time() -> None:
    """The example from the discussion of how this should work."""
    history = History({"BTC": {1: "50000", 2: "49000", 3: "47000", 4: "51000"}})
    history.deposit(on(1), "10000", "USDT")
    history.deposit(on(1), "0.2", "BTC")
    history.buy(on(1), "0.1", "BTC/USDT", "5000", positions=opens(1, "0.1"))
    history.sell(on(2), "0.1", "BTC/USDT", "4900", positions=opens(2, "0.1"))
    history.buy(on(3), "0.1", "BTC/USDT", "4700", positions=closes(2, "0.1"))
    history.end(on(3), 2, "BTCUSDT")
    history.sell(on(4), "0.1", "BTC/USDT", "5100", positions=closes(1, "0.1"))
    history.end(on(4), 1, "BTCUSDT")
    results = history.work_out(on(4, "20:00"))
    assert [day.totals.realised for day in results.days] == numbers_as_list(0, 0, 200, 300)
    assert gains(results) == [("short", "BTC", "200"), ("sale", "BTC", "100")]
    last = results.days[-1]
    assert last.holdings["USDT"].quantity == 10300
    assert (last.holdings["BTC"].quantity, last.holdings["BTC"].cost) == numbers("0.2", 10000)


def test_all_of_your_coins_are_sold_short() -> None:
    """You have none of them then, but what the short may win or lose still counts."""
    history = History({"SOL": {1: "50", 2: "100", 3: "90"}})
    history.deposit(on(1), "2", "SOL")
    history.sell(on(2), "2", "SOL/USDT", "200", positions=opens(1, 2))
    results = history.work_out(on(3))
    last = results.days[-1]
    sol = last.holdings["SOL"]
    assert (sol.quantity, sol.value, sol.cost) == numbers(0, 0, -100)
    assert (sol.in_shorts, sol.shorts_entry) == numbers(2, 200)
    assert (last.totals.realised, last.unrealised) == numbers(0, 100)

    # Nothing is missing, although nobody has the price of a coin that you do not have.
    assert history.work_out(on(3), without="SOL").gaps == []

    # Without any left, there is no line for it any more. Buying it back brings it again.
    history.buy(on(3), "2", "SOL/USDT", "180", positions=closes(1, 2))
    history.end(on(3), 1)
    last = history.work_out(on(3, "20:00")).days[-1]
    assert (last.holdings["SOL"].quantity, last.holdings["SOL"].cost) == numbers(2, 100)
    assert last.totals.realised == 20
    history.sell(on(3, "15:00"), "2", "SOL/USDT", "180")
    last = history.work_out(on(3, "20:00")).days[-1]
    assert last.holdings.keys() == {"USDT"}
    assert last.totals.realised == 100


def test_what_you_trade_by_hand_leaves_the_coins_of_the_bot_alone() -> None:
    history = History({"SOL": {1: "100"}})
    history.deposit(on(1), "1000", "USDT")
    history.buy(on(1), "2", "SOL/USDT", "160", positions=opens(1, 2))
    history.buy(on(1), "2", "SOL/USDT", "180", positions=opens(2, 2))
    history.buy(on(2), "1", "SOL/USDT", "100")
    history.buy(on(2), "1", "SOL/USDT", "120")
    # Two of yours, although those of the bot are older.
    history.sell(on(3), "2", "SOL/USDT", "240")
    results = history.work_out(on(3, "20:00"))
    assert gains(results) == [("sale", "SOL", "20"), ("sale", "SOL", "0")]
    # Then you have no others, and it is known which ones you sold.
    sold = PositionTrade(2, opened=False, quantity=D(2)), PositionTrade(1, False, D(1))
    history.sell(on(4), "3", "SOL/USDT", "300", positions=sold)
    history.end(on(4), 2)
    results = history.work_out(on(4, "20:00"))
    assert gains(results)[2:] == [("sale", "SOL", "20"), ("sale", "SOL", "20")]
    assert [lot.remaining for lot in results.lots] == numbers_as_list(1, 0, 0, 0)
    # A withdrawal takes them too, when nothing else is left.
    history.add("withdrawal", on(5), entry("given", "1", "SOL"))
    results = history.work_out(on(5, "20:00"))
    assert gains(results)[4:] == [("withdrawal", "SOL", "20")]
    assert results.gaps == []


def test_a_rest_that_is_too_small_to_trade() -> None:
    history = History({"SOL": {1: "100", 3: "150"}})
    history.deposit(on(1), "10000", "USDT")
    history.buy(on(1), "1.001", "SOL/USDT", "100.1", positions=opens(1, "1.001"))
    history.buy(on(2), "2", "SOL/USDT", "240")
    history.sell(on(3), "1", "SOL/USDT", "150", positions=closes(1, 1))
    history.end(on(3), 1)
    # From now on it is one of your coins, and the oldest one.
    history.sell(on(4), "0.501", "SOL/USDT", "75.15")
    results = history.work_out(on(4, "20:00"))
    assert [(item.quantity, item.gain) for item in results.disposals] == [
        numbers(1, 50),
        numbers("0.001", "0.05"),
        numbers("0.5", 15),
    ]

    # A short that is not bought back completely sold a few of your coins for good.
    history.sell(on(5), "1", "SOL/USDT", "150", positions=opens(2, 1))
    history.buy(on(6), "0.9", "SOL/USDT", "108", positions=closes(2, "0.9"))
    history.end(on(6), 2)
    results = history.work_out(on(6, "20:00"))
    bought_back, gone = results.disposals[3:]
    assert (bought_back.kind, bought_back.gain) == ("short", D(135 - 108))
    # A tenth of what it got, for a coin that had cost 120.
    assert (gone.kind, gone.quantity, gone.gain) == ("sale", D("0.1"), D(15 - 12))
    assert (gone.transaction_id, gone.symbol) == (None, "SOLUSDT")
    assert results.days[-1].holdings["SOL"].in_shorts == 0


def test_a_short_with_coins_that_no_record_explains() -> None:
    history = History({"SOL": {1: "100"}})
    history.deposit(on(1), "1", "SOL")
    history.sell(on(2), "3", "SOL/USDT", "300", positions=opens(1, 3))
    history.buy(on(3), "3", "SOL/USDT", "270", positions=closes(1, 3))
    history.end(on(3), 1)
    results = history.work_out(on(3, "20:00"))
    assert results.gaps == [Gap("missing coins", "SOL", march(2), quantity=D(2))]
    last = results.days[-1]
    # They count as put in when the short sold them, so only the short itself made something.
    assert (last.totals.put_in, last.totals.realised, last.unrealised) == numbers(300, 30, 0)
    # The record of a deposit that comes a day later explains them.
    history = History({"SOL": {1: "100"}})
    history.sell(on(2), "3", "SOL/USDT", "300", positions=opens(1, 3))
    history.deposit(on(3), "3", "SOL")
    results = history.work_out(on(3, "20:00"))
    assert results.gaps == []
    assert results.days[-1].totals.put_in == 300


def test_a_position_that_began_before_this_history() -> None:
    """You started again in the meantime. So these are trades like any others."""
    history = History({"SOL": {1: "100"}})
    history.deposit(on(1), "1000", "USDT")
    history.deposit(on(1), "5", "SOL")
    history.sell(on(1), "1", "SOL/USDT", "110", positions=closes(1, 1))
    history.buy(on(1), "1", "SOL/USDT", "90", positions=closes(2, 1))
    history.end(on(1), 1)
    history.end(on(1), 2)
    results = history.work_out(on(1, "20:00"))
    assert gains(results) == [("sale", "SOL", "10")]
    assert results.days[-1].holdings["SOL"].quantity == 5


# --- Other ways to swap ---


def test_a_convert_is_a_sale_and_a_purchase() -> None:
    history = History({"BTC": {1: "50000", 2: "60000"}, "ETH": {1: "3100"}})
    history.deposit(on(1), "0.5", "BTC")
    history.add("convert", on(2), entry("given", "0.1", "BTC"), entry("received", "1.9", "ETH"))
    results = history.work_out(on(2, "20:00"))
    # The price of BTC decides, because it is the more certain one: 0.1 x 60000 = 6000.
    assert gains(results) == [("sale", "BTC", "1000")]
    last = results.days[-1]
    assert last.holdings["ETH"].cost == 6000
    assert last.unrealised == D("0.4") * 10000 + D("1.9") * 3100 - 6000
    assert last.totals.trades == 1
    assert last.totals.trading_fees == 0


def test_small_balances_that_became_bnb() -> None:
    history = History({"BNB": {1: "600"}, "ADA": {1: "0.5"}, "DOT": {1: "5"}})
    history.deposit(on(1), "4", "ADA")
    history.deposit(on(1), "0.2", "DOT")
    history.add(
        "dust",
        on(1),
        entry("given", "4", "ADA"),
        entry("received", "0.003", "BNB"),
        entry("fee", "0.00006", "BNB"),
        entry("given", "0.2", "DOT"),
        entry("received", "0.002", "BNB"),
        entry("fee", "0.00004", "BNB"),
    )
    results = history.work_out(on(1, "20:00"))
    # 0.003 x 600 = 1.80 less a fee of 0.036, for ADA of 2.00. And 1.20 less 0.024, for DOT of 1.
    assert gains(results) == [("sale", "ADA", "-0.236"), ("sale", "DOT", "0.176")]
    (day,) = results.days
    assert day.holdings["BNB"].quantity == D("0.0049")
    assert day.holdings["BNB"].cost == D("2.94")
    assert day.totals.trading_fees == D("0.06")
    assert day.totals.trades == 0


def test_a_card_payment_never_touches_the_balance() -> None:
    history = History({"BTC": {1: "50000"}, "EUR": {1: "1.1"}})
    # 100 EUR, of which 2 are the fee.
    history.add(
        "card purchase",
        on(1),
        entry("received", "0.002", "BTC"),
        entry("given", "98", "EUR"),
        entry("fee", "2", "EUR"),
        entry("paid in", "100", "EUR"),
    )
    results = history.work_out(on(1, "20:00"))
    (day,) = results.days
    assert day.holdings.keys() == {"BTC"}
    assert day.holdings["BTC"].cost == 110
    assert (day.totals.put_in, day.totals.trading_fees) == numbers(110, "2.2")
    assert day.unrealised == -10
    assert results.disposals == []


def test_a_card_purchase_with_money_from_the_balance() -> None:
    history = History({"BTC": {1: "50000"}, "EUR": {1: "1.1", 2: "1.2"}})
    history.deposit(on(1), "150", "EUR")
    history.add(
        "card purchase",
        on(2),
        entry("received", "0.002", "BTC"),
        entry("given", "98", "EUR"),
        entry("fee", "2", "EUR"),
    )
    history.add(
        "card sale",
        on(2, "13:00"),
        entry("given", "0.002", "BTC"),
        entry("received", "100", "EUR"),
        entry("fee", "1", "EUR"),
    )
    results = history.work_out(on(2, "20:00"))
    # 98 EUR were worth 117.60 and had cost 107.80, and the 2 EUR of the fee 2.40 and 2.20. The BTC
    # cost 120. They were sold for 120, less a fee of 1.20.
    assert gains(results) == [
        ("sale", "EUR", "9.8"),
        ("fee", "EUR", "0.2"),
        ("sale", "BTC", "-1.2"),
    ]
    assert results.days[-1].holdings["EUR"].quantity == 149
    assert results.days[-1].totals.trading_fees == D("3.6")


def test_p2p_with_money_that_binance_does_not_know() -> None:
    history = History({"USDC": {1: "0.999"}})
    # VND has no price, so the price of the coin decides.
    history.add(
        "p2p",
        on(1),
        entry("received", "100", "USDT"),
        entry("fee", "0.1", "USDT"),
        entry("given", "2600000", "VND"),
        entry("paid in", "2600000", "VND"),
    )
    history.deposit(on(1), "50", "USDC")
    history.add(
        "p2p",
        on(2),
        entry("given", "20", "USDC"),
        entry("fee", "1", "USDC"),
        entry("received", "520000", "VND"),
        entry("paid out", "520000", "VND"),
    )
    results = history.work_out(on(2, "20:00"))
    first, second = results.days
    assert first.holdings["USDT"].quantity == D("99.9")
    # 100 were paid, and the fee of 0.10 is lost.
    assert first.totals.put_in == 100 + D("49.95")
    assert first.holdings["USDT"].cost == D("99.9")
    assert first.totals.realised == D("-0.1")
    assert first.totals.trading_fees == D("0.1")
    assert second.totals.taken_out == D("19.98")
    assert second.holdings["USDC"].quantity == 29
    assert second.complete


# --- Coming in and going out ---


def test_a_deposit_is_not_a_profit() -> None:
    history = History({"BTC": {1: "50000", 3: "55000"}})
    history.deposit(on(1), "1", "BTC")
    history.deposit(on(3), "1", "BTC")
    history.deposit(on(3), "500", "USDT")
    first, second, third = history.work_out(on(3)).days
    assert (first.value, first.unrealised, first.growth_index) == numbers(50000, 0, 1)
    assert (second.value, second.unrealised, second.growth_index) == numbers(50000, 0, 1)
    # Only the first BTC gained something: 5000. The growth is (110000 + 500) / (50000 + 55500).
    assert (third.value, third.unrealised) == numbers(110500, 5000)
    assert third.totals.put_in == 105500
    assert abs(third.growth_index * 105500 - 110500) < ROUNDING


def test_a_withdrawal_is_not_a_trading_profit() -> None:
    history = History({"BTC": {1: "50000", 2: "60000"}})
    history.deposit(on(1), "1", "BTC")
    history.add("withdrawal", on(2), entry("given", "0.5", "BTC"), entry("fee", "0.0005", "BTC"))
    results = history.work_out(on(2, "20:00"))
    first, last = results.days
    # 0.5 BTC were worth 30000 and had cost 25000. The fee was worth 30 and had cost 25.
    assert gains(results) == [("withdrawal", "BTC", "5000"), ("withdrawal fee", "BTC", "5")]
    assert last.totals.realised == 0
    assert (last.totals.withdrawn_gains, last.totals.withdrawal_fees) == numbers(5005, 30)
    assert (last.totals.put_in, last.totals.taken_out) == numbers(50000, 30000)
    assert last.totals.trading_fees == 0
    assert last.unrealised == D("0.4995") * 10000
    # What is left and what was taken out, compared with the day before.
    assert last.growth_index == (last.value + 30000) / first.value


def test_taking_everything_out_and_beginning_again() -> None:
    history = History({"BTC": {1: "50000", 2: "60000", 5: "30000", 6: "33000"}})
    history.deposit(on(1), "1", "BTC")
    history.add("withdrawal", on(3), entry("given", "1", "BTC"))
    history.deposit(on(5), "1", "BTC")
    days = history.work_out(on(6)).days
    assert [day.value for day in days] == [50000, 60000, 0, 0, 30000, 33000]
    # 20% on the second day and 10% on the last one. Nothing happens while there is nothing.
    growth = [day.growth_index for day in days]
    assert growth == [1, D("1.2"), D("1.2"), D("1.2"), D("1.2"), D("1.32")]
    assert days[-1].totals.withdrawn_gains == 10000


def test_a_few_cents_are_not_growth() -> None:
    assert grow(D(1), D("0.01"), D(0), D(0), D("0.02")) == 1
    assert grow(D(2), D(100), D(0), D(0), D(110)) == D("2.2")
    assert grow(D(2), D(0), D(0), D(0), D(5)) == 2


def test_rewards_are_apart_from_trading() -> None:
    history = History({"SOL": {1: "150", 2: "200"}})
    history.add("reward", on(1), entry("received", "2", "SOL"))
    history.sell(on(2), "1", "SOL/USDT", "200")
    history.add("earn", on(2), entry("fee", "0.1", "SOL"))
    history.add("reward", on(2), entry("given", "0.2", "SOL"))
    results = history.work_out(on(2, "20:00"))
    first, last = results.days
    assert (first.totals.rewards, first.totals.put_in, first.unrealised) == numbers(300, 0, 0)
    # Taken back at 200 each: 20 and 40. These coins had come in at 150.
    assert last.totals.rewards == 240
    assert gains(results) == [
        ("sale", "SOL", "50"),
        ("reward", "SOL", "5"),
        ("reward", "SOL", "10"),
    ]
    assert last.totals.withdrawal_fees == 0
    assert last.value == D("340")


def test_moving_coins_between_your_wallets_changes_nothing() -> None:
    history = History({"SOL": {1: "150"}})
    history.deposit(on(1), "2", "SOL")
    before = history.work_out(on(1, "20:00"))
    history.add("earn", on(1), Amount("SOL", D(-2), "moved"), Amount("SOL", D(2), "moved"))
    assert history.work_out(on(1, "20:00")) == before


def test_the_money_that_the_history_begins_with() -> None:
    history = History({"USDC": {1: "0.9998"}})
    funds = entry("received", "5000", "USDT"), entry("received", "5000", "USDC")
    history.add("starting funds", on(1), *funds)
    (day,) = history.work_out(on(1)).days
    assert day.value == day.totals.put_in == 9999
    assert (day.unrealised, day.growth_index) == numbers(0, 1)


# --- Missing records ---


def test_selling_more_than_the_records_say_you_had() -> None:
    history = History({"BTC": {1: "30000", 2: "40000", 3: "50000"}})
    history.deposit(on(1), "0.4", "BTC")
    history.sell(on(2), "1", "BTC/USDT", "40000", fee="40 USDT")
    # Bought afterwards, so these are not the missing ones.
    history.buy(on(2, "13:00"), "0.5", "BTC/USDT", "20000")
    results = history.work_out(on(3))

    known, unknown = results.disposals
    # 0.4 BTC for 16000 less a fee of 16, which had cost 12000.
    assert known.gain == 3984
    assert known.held == timedelta(days=1)
    # Nothing says what the other 0.6 had cost, so only their part of the fee is a loss.
    assert (unknown.lot, unknown.held) == (None, None)
    assert (unknown.proceeds, unknown.cost, unknown.gain) == numbers(24000, 24000, -24)
    assert results.gaps == [Gap("missing coins", "BTC", march(2), quantity=D("0.6"))]
    assert [day.complete for day in results.days] == [True, False, False]
    last = results.days[-1]
    assert last.totals.put_in == 12000 + 24000
    assert last.holdings["BTC"].quantity == D("0.5")
    assert last.unrealised == 5000


def test_a_deposit_that_is_recorded_after_it_was_used() -> None:
    history = History({"BTC": {1: "40000"}})
    history.sell(on(1, "10:00"), "1", "BTC/USDT", "40000")
    history.deposit(on(1, "10:20"), "1.5", "BTC")
    results = history.work_out(on(1, "20:00"))
    (day,) = results.days
    assert results.gaps == []
    assert day.complete
    assert day.holdings["BTC"].quantity == D("0.5")
    assert (day.totals.put_in, day.totals.realised) == numbers(60000, 0)


def test_interest_that_is_recorded_after_it_was_used() -> None:
    history = History({"SOL": {1: "100", 2: "110"}})
    history.deposit(on(1), "10", "SOL")
    history.sell(on(1, "20:00"), "10.01", "SOL/USDT", "1001")
    history.add("reward", on(2, "01:00"), entry("received", "0.004", "SOL"))
    history.add("reward", on(2, "02:00"), entry("received", "0.007", "SOL"))
    results = history.work_out(on(2))
    assert results.gaps == []
    last = results.days[-1]
    assert last.holdings["SOL"].quantity == D("0.001")
    # 0.011 at 110. Of these, 0.01 had counted as put in for 1.00 when they were used.
    assert last.totals.rewards == D("1.21")
    assert last.totals.put_in == 1000 + 1 - D("1.1")


def test_a_late_record_can_only_explain_the_last_days() -> None:
    history = History({"BTC": {1: "40000"}})
    history.sell(on(1), "1", "BTC/USDT", "40000")
    history.deposit(on(4), "1", "BTC")
    results = history.work_out(on(4))
    assert results.gaps == [Gap("missing coins", "BTC", march(1), quantity=D(1))]
    assert results.days[-1].holdings["BTC"].quantity == 1


def test_a_balance_that_the_records_do_not_explain() -> None:
    history = History({"BTC": {1: "40000", 2: "50000"}, "SOL": {1: "100", 2: "120"}})
    history.deposit(on(1), "1", "BTC")
    history.deposit(on(1), "5", "SOL")
    history.differs(on(2, "08:00"), "0.5", "BTC")
    history.differs(on(2, "08:00"), "-2", "SOL")
    results = history.work_out(on(2))
    last = results.days[-1]
    assert last.holdings["BTC"].quantity == D("1.5")
    assert last.holdings["SOL"].quantity == 3
    # Neither of them is a trading profit. The two SOL had gained 40 when they were gone.
    assert last.totals.put_in == 40500 + 25000
    assert last.totals.taken_out == 240
    assert (last.totals.realised, last.totals.withdrawn_gains) == numbers(0, 40)
    assert results.gaps == []


def test_a_difference_and_missing_coins_are_not_counted_twice() -> None:
    history = History({"BTC": {1: "40000"}})
    # The records add up to -1, and then to 0.5, but on Binance there are 1.5.
    history.sell(on(1), "1", "BTC/USDT", "40000")
    history.buy(on(3), "1.5", "BTC/USDT", "60000")
    history.differs(on(4), "1", "BTC")
    assert history.work_out(on(5)).days[-1].holdings["BTC"].quantity == D("1.5")
    # On Binance there is 0.5, just as the records say. So another 1 BTC is gone.
    history.events.pop()
    history.differs(on(4), "0", "BTC")
    last = history.work_out(on(5)).days[-1]
    assert last.holdings["BTC"].quantity == D("0.5")
    assert last.totals.taken_out == 40000


def test_a_coin_that_never_had_a_price() -> None:
    history = History({"BTC": {1: "40000"}})
    history.deposit(on(1), "1", "BTC")
    history.add("reward", on(2), entry("received", "1000", "JUNK"))
    history.add("reward", on(3), entry("received", "1000", "JUNK"))
    history.sell(on(5), "2000", "JUNK/USDT", "10")
    results = history.work_out(on(6))
    assert results.gaps == [
        Gap("no value", "JUNK", march(2)),
        Gap("no price", "JUNK", march(2), march(4)),
    ]
    assert [day.complete for day in results.days] == [True] + 5 * [False]
    assert results.days[1].holdings["JUNK"].price is None
    assert results.days[1].value == 40000
    # It came in for nothing, as far as anybody knows.
    assert results.days[-1].totals.realised == 10


def test_a_coin_without_a_price_only_on_some_days() -> None:
    history = History({"NEW": {3: "2"}})
    history.deposit(on(1), "100", "USDT")
    history.buy(on(1), "10", "NEW/USDT", "15")
    results = history.work_out(on(4))
    assert results.gaps == [Gap("no price", "NEW", march(1), march(2))]
    assert [day.complete for day in results.days] == [False, False, True, True]
    assert [day.value for day in results.days] == [85, 85, 105, 105]


def test_a_swap_of_two_coins_without_a_price() -> None:
    history = History()
    history.deposit(on(1), "100", "USDT")
    history.buy(on(1), "10", "OLD/USDT", "30")
    # Four of them had cost 12. Nothing says that they were worth more or less than that.
    history.add("convert", on(2), entry("given", "4", "OLD"), entry("received", "1", "NEW"))
    results = history.work_out(on(2))
    last = results.days[-1]
    assert (last.holdings["OLD"].cost, last.holdings["NEW"].cost) == numbers(18, 12)
    assert last.totals.realised == 0
    assert Gap("no value", "NEW", march(2)) in results.gaps
    # Twenty of them were used, but only six are known. The others count at the same cost.
    history.add("convert", on(2), entry("given", "20", "OLD"), entry("received", "5", "NEW"))
    last = history.work_out(on(2, "20:00")).days[-1]
    assert last.holdings["NEW"].cost == 12 + 60
    assert (last.totals.put_in, last.totals.realised) == numbers(100 + 42, 0)


# --- Days ---


def test_a_history_without_anything() -> None:
    results = work_out([], Prices({}), {}, on(1))
    assert results == Results({}, [], [], [], [])


def test_a_day_ends_at_midnight_utc() -> None:
    history = History({"BTC": {1: "40000", 2: "50000", 3: "60000"}})
    history.deposit(on(1, "23:59"), "1", "BTC")
    history.deposit(on(2, "00:00"), "1", "USDT")
    days = history.work_out(on(3, "00:00")).days
    assert [day.day for day in days] == [march(1), march(2), march(3)]
    # What happens at midnight belongs to the new day. And at the very beginning of a day, the last
    # price is still that of the day before.
    assert [day.value for day in days] == [40000, 50001, 50001]
    assert end_of(march(1)) == on(2, "00:00")


def test_the_last_day_uses_the_price_of_now() -> None:
    prices = Prices({"BTC": {on(1, "00:00"): "40000"}})
    events = [LedgerEvent("deposit", on(1), (entry("received", "1", "BTC"),))]
    first, last = work_out(events, prices, {"BTC": D("41000")}, on(2)).days
    assert (first.value, last.value) == numbers(40000, 41000)


def test_what_each_entry_was_worth() -> None:
    history = History({"BTC": {1: "50000"}, "BNB": {1: "600"}})
    history.events = [
        LedgerEvent("deposit", on(1), (Amount("USDT", D(10000), "received", 1),)),
        LedgerEvent("deposit", on(1), (Amount("BNB", D(1), "received", 2),)),
        LedgerEvent(
            "trade",
            on(1),
            (
                Amount("BTC", D("0.1"), "received", 3),
                Amount("USDT", D(-5100), "given", 4),
                Amount("BNB", D("-0.01"), "fee", 5),
            ),
        ),
        LedgerEvent("reward", on(1), (Amount("JUNK", D(5), "received", 6),)),
        LedgerEvent("earn", on(1), (Amount("BTC", D("-0.1"), "moved", 7),)),
    ]
    assert history.work_out(on(1, "20:00")).values == {
        1: (D(10000), "usdt"),
        2: (D(600), "price"),
        3: (D(5100), "trade"),
        4: (D(-5100), "usdt"),
        5: (D(-6), "price"),
    }


# --- Random histories ---


class SingleCoins:
    """The second calculation. It knows for every single coin what it cost."""

    def __init__(self) -> None:
        self.costs: dict[str, deque[Decimal]] = defaultdict(deque)
        self.realised = self.withdrawn = D(0)

    def receive(self, asset: str, quantity: int, cost: Decimal) -> None:
        self.costs[asset].extend([cost / quantity] * quantity)

    def give(self, asset: str, quantity: int) -> Decimal:
        return sum((self.costs[asset].popleft() for _ in range(quantity)), D(0))


@pytest.mark.parametrize("seed", range(40))
def test_random_histories(seed: int) -> None:
    chance = random.Random(seed)  # noqa: S311 (nothing secret)
    coins = ["BTC", "SOL", "BNB", "USDC"]
    history = History(
        {
            coin: {
                day: str(D(chance.randint(80, 125)) / D(chance.choice([1, 7])))
                for day in range(1, 30)
            }
            for coin in coins
        }
    )
    simple = SingleCoins()
    put_in = taken_out = D(0)
    owned = defaultdict[str, int](int)
    for step in range(chance.randint(5, 80)):
        when = on(1 + step // 4, f"{6 * (step % 4)}:30")
        price = {coin: D(history.prices[coin][1 + step // 4]) for coin in coins} | {"USDT": D(1)}
        coin = chance.choice(coins)
        have = [name for name in [*coins, "USDT"] if owned[name] > 0]
        what = chance.choice(["deposit", "buy", "sell", "convert", "withdraw", "bnb fee"])
        if what == "deposit" or not have:
            amount = chance.randint(1, 50)
            history.deposit(when, str(amount), coin)
            simple.receive(coin, amount, amount * price[coin])
            put_in += amount * price[coin]
            owned[coin] += amount
            continue
        given = chance.choice(have)
        amount = chance.randint(1, owned[given])
        if what == "withdraw":
            history.add("withdrawal", when, entry("given", str(amount), given))
            taken_out += amount * price[given]
            simple.withdrawn += amount * price[given] - simple.give(given, amount)
            owned[given] -= amount
            continue
        received = chance.choice([name for name in [*coins, "USDT"] if name != given])
        quantity = chance.randint(1, 40)
        # Only one of the two prices decides what the swap was worth: that of money, or of the
        # coin that comes first here.
        decides = min(given, received, key=["USDT", "USDC", "BTC", "BNB", "SOL"].index)
        value = (amount if decides == given else quantity) * price[decides]
        if received == "USDT":
            quantity = int(amount * price[given]) or 1
            value = D(quantity)
        sides = entry("received", str(quantity), received), entry("given", str(amount), given)
        fee = 0
        if what == "bnb fee" and owned["BNB"] - (amount if given == "BNB" else 0) > 0:
            fee = 1
        fees = [entry("fee", "1", "BNB")] if fee else []
        history.add("trade", when, *sides, *fees, symbol=received + given, order=step)

        fee_value = fee * price["BNB"]
        if fee and "BNB" in {given, received}:
            fee_value = value / (amount if given == "BNB" else quantity)
        sold_for = value - (fee_value if received == "USDT" else 0)
        simple.realised += sold_for - simple.give(given, amount)
        owned[given] -= amount
        cost = value + (fee_value if received != "USDT" else 0)
        if fee and received == "BNB" and quantity > 1:
            quantity, cost, fee = quantity - 1, value, 0
        simple.receive(received, quantity, cost)
        owned[received] += quantity
        if fee:
            simple.realised += fee_value - simple.give("BNB", 1)
            owned["BNB"] -= 1

    results = history.work_out(history.events[-1].occurred_at + timedelta(minutes=1))
    last = results.days[-1]
    near = D("1e-20")
    assert results.gaps == []
    assert {coin: int(held.quantity) for coin, held in last.holdings.items()} == {
        coin: amount for coin, amount in owned.items() if amount
    }
    assert abs(last.totals.put_in - put_in) < near
    assert abs(last.totals.taken_out - taken_out) < near
    assert abs(last.totals.realised - simple.realised) < near
    assert abs(last.totals.withdrawn_gains - simple.withdrawn) < near
    for coin, held in last.holdings.items():
        assert abs(held.cost - sum(simple.costs[coin], D(0))) < near


@dataclass
class SinglePosition:
    """Of the bot. Every coin of a long cost the same, and every coin of a short got the same."""

    number: int
    is_long: bool
    opened_at: int
    quantity: int = 0
    entry: Decimal = NONE

    def close(self, quantity: int, value: Decimal) -> Decimal:
        """`value` is what selling them got or what buying them back cost, with the fee."""
        entry = self.entry * quantity / self.quantity
        self.quantity -= quantity
        self.entry -= entry
        return value - entry if self.is_long else entry - value


@pytest.mark.parametrize("seed", range(60))
def test_random_histories_of_the_bot(seed: int) -> None:
    """Next to your own trades with the same coin. Every order has the result of its position."""
    chance = random.Random(seed)  # noqa: S311 (nothing secret)
    history = History({"SOL": {day: str(chance.randint(80, 125)) for day in range(1, 60)}})
    history.deposit(on(1, "00:00"), "1000000", "USDT")
    # When each of your own coins came, and what it cost.
    own: list[tuple[int, Decimal]] = []
    open_now: dict[int, SinglePosition] = {}
    realised, expected = D(0), dict[int, Decimal]()

    def take(quantity: int) -> Decimal:
        own.sort(key=lambda coin: coin[0])
        costs = [cost for _, cost in own[:quantity]]
        del own[:quantity]
        return sum(costs, D(0))

    for step in range(1, chance.randint(20, 150)):
        when = on(1 + step // 4, f"{6 * (step % 4)}:30")
        price = D(history.prices["SOL"][1 + step // 4])
        shorts = [each for each in open_now.values() if not each.is_long]
        # An open short sold some of your coins. They cannot be sold twice.
        free = len(own) - sum(each.quantity for each in shorts)
        fee = D(chance.randint(0, 3))
        fee_text = f"{fee} USDT" if fee else ""

        def value_of(quantity: int, price: Decimal = price) -> Decimal:
            return quantity * price + chance.randint(-5, 5)

        what = chance.choice(["buy", "sell", "long", "short", "close", "close", "sell a long"])
        if what == "buy":
            quantity = chance.randint(1, 10)
            value = value_of(quantity)
            history.buy(when, f"{quantity}", "SOL/USDT", f"{value}", fee_text, order=step)
            own += [(step, (value + fee) / quantity)] * quantity
        elif what == "sell" and free:
            quantity = chance.randint(1, free)
            value = value_of(quantity)
            history.sell(when, f"{quantity}", "SOL/USDT", f"{value}", fee_text, order=step)
            expected[step] = value - fee - take(quantity)
        elif what == "long" or (what == "short" and free):
            position = open_now[step] = SinglePosition(step, what == "long", step)
            for _ in range(chance.randint(1, 3)):
                if what == "short" and not free:
                    break
                quantity = chance.randint(1, 6 if what == "long" else free)
                free -= quantity
                value = value_of(quantity)
                trade = history.buy if what == "long" else history.sell
                trade(
                    when,
                    f"{quantity}",
                    "SOL/USDT",
                    f"{value}",
                    fee_text,
                    order=step,
                    positions=opens(step, quantity),
                )
                position.quantity += quantity
                position.entry += value + (fee if what == "long" else -fee)
        elif what == "close" and open_now:
            position = chance.choice([*open_now.values()])
            quantity = chance.randint(1, position.quantity)
            if position.is_long:
                value = value_of(quantity)
                history.sell(
                    when,
                    f"{quantity}",
                    "SOL/USDT",
                    f"{value}",
                    fee_text,
                    order=step,
                    positions=closes(position.number, quantity),
                )
                expected[step] = position.close(quantity, value - fee)
            else:
                # Sometimes more than it needs. Those are yours.
                more = chance.choice([0, 0, 1, 2]) if quantity == position.quantity else 0
                value = value_of(quantity + more)
                history.buy(
                    when,
                    f"{quantity + more}",
                    "SOL/USDT",
                    f"{value}",
                    fee_text,
                    order=step,
                    positions=closes(position.number, quantity),
                )
                each = (value + fee) / (quantity + more)
                expected[step] = position.close(quantity, each * quantity)
                own += [(step, each)] * more
            if not position.quantity or chance.random() < 0.2:
                # A rest that is too small to trade is left.
                del open_now[position.number]
                history.end(when, position.number)
                if position.quantity and position.is_long:
                    left = position.entry / position.quantity
                    own += [(position.opened_at, left)] * position.quantity
                elif position.quantity:
                    realised += position.entry - take(position.quantity)
        elif what == "sell a long" and (longs := [p for p in open_now.values() if p.is_long]):
            # By hand, with all of your own coins.
            position = chance.choice(longs)
            quantity = chance.randint(1, position.quantity)
            value = value_of(free + quantity)
            sold = closes(position.number, quantity)
            history.sell(
                when,
                f"{free + quantity}",
                "SOL/USDT",
                f"{value}",
                fee_text,
                order=step,
                positions=sold,
            )
            each = (value - fee) / (free + quantity)
            expected[step] = position.close(quantity, each * quantity) + each * free - take(free)
            if not position.quantity:
                del open_now[position.number]
                history.end(when, position.number)

    results = history.work_out(history.events[-1].occurred_at + timedelta(minutes=1))
    near = D("1e-20")
    assert results.gaps == []
    found = defaultdict[int | None, Decimal](Decimal)
    for item in results.disposals:
        if item.asset == "SOL":
            found[item.order_id] += item.gain
    assert found.keys() - {None} == expected.keys()
    for order, gain in expected.items():
        assert abs(found[order] - gain) < near, order
    last = results.days[-1]
    assert abs(last.totals.realised - realised - sum(expected.values(), D(0))) < near

    longs = [each for each in open_now.values() if each.is_long]
    shorts = [each for each in open_now.values() if not each.is_long]
    entry_of_shorts = sum((each.entry for each in shorts), D(0))
    sol = last.holdings.get("SOL", Holding(D(0), None, D(0)))
    assert sol.in_shorts == sum(each.quantity for each in shorts)
    assert abs(sol.shorts_entry - entry_of_shorts) < near
    assert sol.quantity == len(own) + sum(each.quantity for each in longs) - sol.in_shorts
    cost = sum((cost for _, cost in own), D(0)) + sum((each.entry for each in longs), D(0))
    assert abs(sol.cost - (cost - entry_of_shorts)) < near


@pytest.mark.parametrize("seed", range(40))
def test_random_histories_with_missing_and_late_records(seed: int) -> None:
    """Whatever is missing, the coins at the end are the ones that Binance says you have."""
    chance = random.Random(seed)  # noqa: S311 (nothing secret)
    coins = ["BTC", "SOL", "USDT", "BNB"]
    prices = {coin: {day: str(chance.randint(80, 125)) for day in range(1, 40)} for coin in coins}
    del prices["USDT"]
    owned = defaultdict[str, int](int)
    events = []
    for step in range(chance.randint(5, 80)):
        when = on(1 + step // 4, f"{6 * (step % 4)}:30")
        have = [coin for coin in coins if owned[coin] > 0]
        amounts: list[tuple[str, int, Role]] = []
        if have and chance.random() < 0.7:
            given = chance.choice(have)
            amounts.append((given, -chance.randint(1, owned[given]), "given"))
        kind: TransactionType = "withdrawal"
        if not amounts or chance.random() < 0.7:
            coin = chance.choice([name for name in coins if not amounts or name != amounts[0][0]])
            amounts.append((coin, chance.randint(1, 30), "received"))
            alone: list[TransactionType] = ["deposit", "reward"]
            kind = "convert" if len(amounts) == 2 else chance.choice(alone)
        for coin, amount, _ in amounts:
            owned[coin] += amount
        if chance.random() < 0.15:
            continue  # This record is missing.
        if chance.random() < 0.1:
            when += timedelta(hours=chance.randint(1, 72))
        events.append((when, kind, amounts))

    history = History(prices)
    recorded = defaultdict[str, int](int)
    for when, kind, amounts in sorted(events, key=lambda event: event[0]):
        history.add(kind, when, *(Amount(coin, D(amount), role) for coin, amount, role in amounts))
        for coin, amount, _ in amounts:
            recorded[coin] += amount
    end = max((event.occurred_at for event in history.events), default=on(1))
    for coin in coins:
        history.differs(end, str(owned[coin] - recorded[coin]), coin)

    results = history.work_out(end + timedelta(days=1))
    held = results.days[-1].holdings
    assert {coin: int(position.quantity) for coin, position in held.items()} == {
        coin: amount for coin, amount in owned.items() if amount
    }
