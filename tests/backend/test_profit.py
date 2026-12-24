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
from app.portfolio.profit import Amount, Day, Gap, LedgerEvent, Results, end_of, grow, work_out
from app.portfolio.records import plain

D = Decimal
# So small that it can only come from rounding at the last of 80 digits.
ROUNDING = D("1e-50")


def on(day: int, time: str = "12:00") -> datetime:
    hour, minute = time.split(":")
    return datetime(2026, 3, 1, int(hour), int(minute), tzinfo=UTC) + timedelta(days=day - 1)


def march(day: int) -> date:
    return on(day).date()


def numbers(*values: str | int) -> tuple[Decimal, ...]:
    return tuple(D(value) for value in values)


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
    ) -> None:
        number = len(self.events) + 1
        self.events.append(LedgerEvent(kind, when, amounts, number, symbol, order))

    def deposit(self, when: datetime, amount: str, asset: str) -> None:
        self.add("deposit", when, entry("received", amount, asset))

    def buy(
        self, when: datetime, quantity: str, pair: str, value: str, fee: str = "", order: int = 0
    ) -> None:
        base, quote = pair.split("/")
        sides = entry("received", quantity, base), entry("given", value, quote)
        self._trade(when, pair, sides, fee, order)

    def sell(
        self, when: datetime, quantity: str, pair: str, value: str, fee: str = "", order: int = 0
    ) -> None:
        base, quote = pair.split("/")
        sides = entry("given", quantity, base), entry("received", value, quote)
        self._trade(when, pair, sides, fee, order)

    def _trade(
        self, when: datetime, pair: str, sides: tuple[Amount, Amount], fee: str, order: int
    ) -> None:
        fees = [entry("fee", *fee.split())] if fee else []
        number = order or len(self.events) + 1000
        self.add("trade", when, *sides, *fees, symbol=pair.replace("/", ""), order=number)

    def differs(self, when: datetime, amount: str, asset: str) -> None:
        amounts = (Amount(asset, D(amount), "received"),)
        self.events.append(LedgerEvent("difference", when, amounts))

    def work_out(self, until: datetime) -> Results:
        """Prices change at midnight, so each day has one price."""
        prices = Prices(
            {
                asset: {on(day, "00:00"): price for day, price in steps.items()}
                for asset, steps in self.prices.items()
            }
        )
        results = work_out(self.events, prices, prices.now(until), until)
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
    """The coins that are left in the lots are the ones that you hold, at the same cost."""
    left: dict[str, list[Decimal]] = defaultdict(lambda: [D(0), D(0)])
    for lot in results.lots:
        left[lot.asset][0] += lot.remaining
        left[lot.asset][1] += lot.remaining_cost
    held = results.days[-1].positions if results.days else {}
    for asset in (left.keys() | held.keys()) - {"USDT"}:
        quantity, cost = left[asset]
        assert quantity == (held[asset].quantity if asset in held else 0), asset
        assert abs(cost - (held[asset].cost if asset in held else 0)) < ROUNDING, asset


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
    assert first.positions["BTC"].cost == D("5000")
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
    assert last.positions["BNB"].quantity == D("0.98375")
    assert last.positions["BNB"].cost == D("590.25")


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
    assert last.positions["BTC"].cost == 45000 + 2994


def test_selling_usdt_for_other_money() -> None:
    history = History({"TRY": {1: "0.025"}})
    history.deposit(on(1), "1000", "USDT")
    # On this pair, USDT is what is sold. The fee is taken off the TRY that come in.
    history.sell(on(1), "100", "USDT/TRY", "4000", fee="4 TRY")
    results = history.work_out(on(1, "20:00"))
    (day,) = results.days
    # The TRY cost 100 USDT, and 3996 of them are worth 99.90.
    assert day.positions["TRY"].cost == 100
    assert day.positions["TRY"].value == D("99.9")
    assert (day.totals.realised, day.unrealised) == numbers(0, "-0.1")
    assert day.totals.trading_fees == D("0.1")
    assert results.disposals == []


def test_a_side_that_binance_rounded_to_nothing() -> None:
    history = History({"SHIB": {1: "0.00002"}, "BTC": {1: "50000"}})
    history.deposit(on(1), "100", "SHIB")
    history.add("trade", on(1), entry("given", "1", "SHIB"), symbol="SHIBBTC", order=1)
    history.add("trade", on(1), entry("received", "2", "SHIB"), symbol="SHIBBTC", order=2)
    (day,) = history.work_out(on(1, "20:00")).days
    assert day.positions["SHIB"].quantity == 101
    # One was sold for nothing, and two came in for nothing.
    assert day.totals.realised == D("-0.00002")
    assert day.unrealised == D("0.00004")
    assert day.complete


# --- Other ways to swap ---


def test_a_convert_is_a_sale_and_a_purchase() -> None:
    history = History({"BTC": {1: "50000", 2: "60000"}, "ETH": {1: "3100"}})
    history.deposit(on(1), "0.5", "BTC")
    history.add("convert", on(2), entry("given", "0.1", "BTC"), entry("received", "1.9", "ETH"))
    results = history.work_out(on(2, "20:00"))
    # The price of BTC decides, because it is the more certain one: 0.1 x 60000 = 6000.
    assert gains(results) == [("sale", "BTC", "1000")]
    last = results.days[-1]
    assert last.positions["ETH"].cost == 6000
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
    assert day.positions["BNB"].quantity == D("0.0049")
    assert day.positions["BNB"].cost == D("2.94")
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
    assert day.positions.keys() == {"BTC"}
    assert day.positions["BTC"].cost == 110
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
    assert results.days[-1].positions["EUR"].quantity == 149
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
    assert first.positions["USDT"].quantity == D("99.9")
    # 100 were paid, and the fee of 0.10 is lost.
    assert first.totals.put_in == 100 + D("49.95")
    assert first.positions["USDT"].cost == D("99.9")
    assert first.totals.realised == D("-0.1")
    assert first.totals.trading_fees == D("0.1")
    assert second.totals.taken_out == D("19.98")
    assert second.positions["USDC"].quantity == 29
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
    assert last.positions["BTC"].quantity == D("0.5")
    assert last.unrealised == 5000


def test_a_deposit_that_is_recorded_after_it_was_used() -> None:
    history = History({"BTC": {1: "40000"}})
    history.sell(on(1, "10:00"), "1", "BTC/USDT", "40000")
    history.deposit(on(1, "10:20"), "1.5", "BTC")
    results = history.work_out(on(1, "20:00"))
    (day,) = results.days
    assert results.gaps == []
    assert day.complete
    assert day.positions["BTC"].quantity == D("0.5")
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
    assert last.positions["SOL"].quantity == D("0.001")
    # 0.011 at 110. Of these, 0.01 had counted as put in for 1.00 when they were used.
    assert last.totals.rewards == D("1.21")
    assert last.totals.put_in == 1000 + 1 - D("1.1")


def test_a_late_record_can_only_explain_the_last_days() -> None:
    history = History({"BTC": {1: "40000"}})
    history.sell(on(1), "1", "BTC/USDT", "40000")
    history.deposit(on(4), "1", "BTC")
    results = history.work_out(on(4))
    assert results.gaps == [Gap("missing coins", "BTC", march(1), quantity=D(1))]
    assert results.days[-1].positions["BTC"].quantity == 1


def test_a_balance_that_the_records_do_not_explain() -> None:
    history = History({"BTC": {1: "40000", 2: "50000"}, "SOL": {1: "100", 2: "120"}})
    history.deposit(on(1), "1", "BTC")
    history.deposit(on(1), "5", "SOL")
    history.differs(on(2, "08:00"), "0.5", "BTC")
    history.differs(on(2, "08:00"), "-2", "SOL")
    results = history.work_out(on(2))
    last = results.days[-1]
    assert last.positions["BTC"].quantity == D("1.5")
    assert last.positions["SOL"].quantity == 3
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
    assert history.work_out(on(5)).days[-1].positions["BTC"].quantity == D("1.5")
    # On Binance there is 0.5, just as the records say. So another 1 BTC is gone.
    history.events.pop()
    history.differs(on(4), "0", "BTC")
    last = history.work_out(on(5)).days[-1]
    assert last.positions["BTC"].quantity == D("0.5")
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
    assert results.days[1].positions["JUNK"].price is None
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
    assert (last.positions["OLD"].cost, last.positions["NEW"].cost) == numbers(18, 12)
    assert last.totals.realised == 0
    assert Gap("no value", "NEW", march(2)) in results.gaps
    # Twenty of them were used, but only six are known. The others count at the same cost.
    history.add("convert", on(2), entry("given", "20", "OLD"), entry("received", "5", "NEW"))
    last = history.work_out(on(2, "20:00")).days[-1]
    assert last.positions["NEW"].cost == 12 + 60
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
    assert {coin: int(held.quantity) for coin, held in last.positions.items()} == {
        coin: amount for coin, amount in owned.items() if amount
    }
    assert abs(last.totals.put_in - put_in) < near
    assert abs(last.totals.taken_out - taken_out) < near
    assert abs(last.totals.realised - simple.realised) < near
    assert abs(last.totals.withdrawn_gains - simple.withdrawn) < near
    for coin, held in last.positions.items():
        assert abs(held.cost - sum(simple.costs[coin], D(0))) < near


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
    held = results.days[-1].positions
    assert {coin: int(position.quantity) for coin, position in held.items()} == {
        coin: amount for coin, amount in owned.items() if amount
    }
