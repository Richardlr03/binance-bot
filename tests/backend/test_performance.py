"""What the pages show about value, profit and trading, through the web API."""

import random
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.db import Database, one_moment
from app.portfolio.models import CurrentPrice
from app.portfolio.performance import beginning, largest_fall
from app.portfolio.prices import save_current
from app.portfolio.results import ClosedTrade, Statistics, statistics
from conftest import Only
from owner import Clock, Owner
from stand_in import Customer, StandIn, live_wildly

D = Decimal
DAY = timedelta(days=1)
# How many digits the API sends. Sums of many rows can be off by a little more.
CLOSE = D("1e-6")


@pytest.fixture
def trader(owner: Owner, stand_in: StandIn, clock: Clock, only: Only) -> Customer:
    """Two trades with a profit and one with a loss, in three weeks. Today is Monday 2 March."""
    only("deposits", "trades", "converts", "rewards", "withdrawals")
    btc, eth = stand_in.add_pair("BTC", "USDT"), stand_in.add_pair("ETH", "USDT")
    now = clock.now
    stand_in.set_prices(
        btc, {now - 30 * DAY: "50000", now - 12 * DAY: "40000", now - 5 * DAY: "60000"}
    )
    stand_in.set_prices(eth, {now - 30 * DAY: "2000"})
    me = owner.open_account(1)
    me.deposit("USDT", "10000", now - 20 * DAY)
    me.trade(btc, "BUY", "0.1", "50000", now - 20 * DAY, fee=("5", "USDT"))
    me.trade(btc, "SELL", "0.04", "40000", now - 10 * DAY, fee=("1.6", "USDT"))
    me.trade(btc, "SELL", "0.02", "60000", now - 3 * DAY, fee=("1.2", "USDT"))
    me.convert(("0.01", "BTC"), ("0.3", "ETH"), now - 2 * DAY)
    me.reward("USDT", "3", now - 2 * DAY)
    me.withdraw("USDT", "500", "1", now - 2 * DAY)
    owner.connect(me)
    owner.figures()
    return me


def amounts(row: dict[str, Any], *names: str) -> list[Decimal]:
    return [D(row[name]) for name in names]


def add_up(rows: list[dict[str, Any]], name: str) -> Decimal:
    return sum((D(row[name]) for row in rows), D(0))


# --- Dashboard ---


def test_the_dashboard(signed_in: TestClient, owner: Owner, trader: Customer) -> None:
    shown = signed_in.get("/api/dashboard").json()
    today = shown["today"]
    # 0.03 BTC at 60000, 0.3 ETH at 2000, and 5000 - 5 + 1598.4 + 1198.8 + 3 - 501 USDT.
    assert D(today["portfolio_value"]) == 1800 + 600 + D("7294.2")
    assert (today["day"], today["trades"], today["complete"]) == ("2026-03-02", 4, True)
    assert amounts(today, "net_invested", "rewards", "withdrawal_fees", "withdrawn_gains") == [
        9500, 3, 1, 0,
    ]  # fmt: skip
    # Each BTC had cost 50050 with its fee. Converting some of it counts as selling it.
    losing, winning = D("1598.4") - 2002, D("1198.8") - 1001
    converted = 600 - D("500.5")
    assert D(today["realised"]) == losing + winning + converted
    assert D(today["unrealised"]) == 1800 - D("1501.5")
    assert D(today["fees_paid"]) == D("7.8")
    profit = D(today["portfolio_value"]) - 9500
    assert abs(D(today["overall_return"]) - profit / 10000) < D("1e-8")

    assert shown["figures"]["up_to_date"]
    assert D(shown["available"]) == D("7294.2")
    assert shown["missing"] == []
    assert [row["asset"] for row in shown["holdings"]] == ["USDT", "BTC", "ETH"]
    assert [D(row["value"]) for row in shown["holdings"]] == [D("7294.2"), 1800, 600]
    assert [D(row["unrealised"]) for row in shown["holdings"]] == [0, D("298.5"), 0]
    assert abs(add_up(shown["holdings"], "share") - 1) < CLOSE

    days = signed_in.get("/api/dashboard/days").json()
    assert len(days) == 21
    assert days[-1] == today


def test_the_dashboard_follows_the_prices(
    signed_in: TestClient, owner: Owner, stand_in: StandIn, clock: Clock, trader: Customer
) -> None:
    before = signed_in.get("/api/dashboard").json()
    stand_in.set_prices(("BTC", "USDT"), {clock.now - DAY: "70000"})
    clock.advance(minutes=1)
    owner.worker.prices.ask()
    after = signed_in.get("/api/dashboard").json()
    assert D(after["today"]["portfolio_value"]) == D(before["today"]["portfolio_value"]) + 300
    assert D(after["today"]["unrealised"]) == D(before["today"]["unrealised"]) + 300
    assert after["today"]["realised"] == before["today"]["realised"]
    assert after["prices_at"] > before["prices_at"]
    # The days before are only worked out again after a sync.
    assert signed_in.get("/api/dashboard/days").json()[-1] == before["today"]

    # After midnight, today is a new day, also when nothing was read in the meantime.
    for _ in range(20):
        clock.advance(hours=1)
        assert signed_in.get("/api/session").status_code == 200
    owner.worker.prices.ask()
    tomorrow = signed_in.get("/api/dashboard").json()["today"]
    assert tomorrow["day"] == "2026-03-03"
    assert tomorrow["portfolio_value"] == after["today"]["portfolio_value"]
    last = signed_in.get("/api/analytics", params={"from": "2026-03-03"}).json()
    assert D(last["change"]["profit"]) == 300
    assert abs(D(last["change"]["growth"]) - 300 / D(before["today"]["portfolio_value"])) < CLOSE


def test_a_page_is_read_from_one_moment(database: Database, clock: Clock) -> None:
    """Half of the figures from before and half from after a trade would add up to nonsense."""
    price = select(CurrentPrice.usdt)

    def save(usdt: int) -> None:
        with database.begin() as db:
            save_current(db, "real", {"BTC": D(usdt)}, clock.now)

    save(1)
    with one_moment(database) as db:
        assert db.scalar(price) == 1
        save(2)
        assert db.scalar(price) == 1
    # It leaves nothing behind for whoever uses that connection next.
    with database() as db:
        assert db.scalar(price) == 2
        save(3)
        assert db.scalar(price) == 3


def test_prices_from_before_the_last_sync_do_not_count(
    signed_in: TestClient, owner: Owner, stand_in: StandIn, clock: Clock, trader: Customer
) -> None:
    owner.worker.prices.ask()
    stand_in.set_prices(("BTC", "USDT"), {clock.now - DAY: "70000"})
    owner.sync(hours=1)
    owner.figures()
    shown = signed_in.get("/api/dashboard").json()
    assert D(shown["holdings"][1]["price"]) == 70000
    assert shown["prices_at"] == shown["figures"]["as_of"]


def test_before_there_are_figures(
    signed_in: TestClient, owner: Owner, clock: Clock, only: Only
) -> None:
    for page in ("dashboard", "dashboard/days", "analytics", "transactions", "orders"):
        response = signed_in.get(f"/api/{page}")
        assert response.status_code == 409, page
        assert response.json() == {"detail": "Binance is not connected."}
    only("deposits")
    me = owner.open_account(1)
    me.deposit("BTC", "1", clock.now - DAY)
    owner.connect(me)
    shown = signed_in.get("/api/dashboard").json()
    assert (shown["today"], shown["holdings"]) == (None, [])
    assert not shown["figures"]["up_to_date"]
    response = signed_in.get("/api/analytics")
    assert response.status_code == 409
    assert response.json() == {"detail": "Your figures were not worked out yet."}
    (coin,) = signed_in.get("/api/portfolio").json()["holdings"]
    assert (coin["asset"], coin["price"], coin["value"], coin["cost"]) == ("BTC", None, None, None)


def test_an_empty_account(signed_in: TestClient, owner: Owner, only: Only) -> None:
    only("deposits")
    owner.connect(owner.open_account(1))
    owner.figures()
    shown = signed_in.get("/api/dashboard").json()
    assert (shown["today"], shown["figures"]["up_to_date"]) == (None, True)


def test_with_only_usdt_no_price_can_be_old(
    signed_in: TestClient, owner: Owner, only: Only, clock: Clock
) -> None:
    """The page says so when the last prices are too long ago. Here there will never be any."""
    only("deposits")
    me = owner.open_account(1)
    me.deposit("USDT", "1000", clock.now - DAY)
    owner.connect(me)
    owner.figures()
    owner.worker.prices.ask()
    shown = signed_in.get("/api/dashboard").json()
    assert D(shown["today"]["portfolio_value"]) == 1000
    assert shown["prices_at"] is None


def test_what_is_missing_is_said(
    signed_in: TestClient, owner: Owner, trader: Customer, clock: Clock
) -> None:
    trader.deposit("JUNK", "5", clock.now - DAY)
    # These came in without any record.
    trader.spot["BTC"][0] += D("0.02")
    trader.trade(("BTC", "USDT"), "SELL", "0.04", "60000", clock.now - DAY)
    trader.trade(("BTC", "USDT"), "SELL", "0.005", "60000", clock.now)
    owner.sync(minutes=30)
    owner.figures()
    shown = signed_in.get("/api/dashboard").json()
    assert not shown["today"]["complete"]
    missing = [
        (row["kind"], row["asset"], row["from_day"], row["to_day"], row["quantity"])
        for row in shown["missing"]
    ]
    assert missing == [
        # On two days, but that is one problem.
        ("missing coins", "BTC", "2026-03-01", None, "0.015"),
        ("no price", "JUNK", "2026-03-01", "2026-03-02", None),
        ("no value", "JUNK", "2026-03-01", None, None),
    ]
    # Nobody knows what those coins had cost. So these sales have no result, and the statistics
    # leave them out.
    shown = signed_in.get("/api/analytics").json()
    assert (shown["trades"]["closed"], shown["trades_left_out"]) == (3, 2)
    sales = signed_in.get("/api/transactions", params={"type": "trade"}).json()["rows"][:3]
    assert [row["profit"] is None for row in sales] == [True, True, False]
    earlier = signed_in.get("/api/analytics", params={"to": "2026-02-28"}).json()
    assert earlier["missing"] == []


def test_a_difference_with_binance_is_said_when_it_matters(
    signed_in: TestClient, owner: Owner, trader: Customer, clock: Clock
) -> None:
    def shown() -> Any:
        owner.sync(hours=1)
        owner.figures()
        return signed_in.get("/api/dashboard").json()

    # Worth 6 USDT of about 9700.
    trader.spot["BTC"][0] += D("0.0001")
    assert shown()["mismatch"] is None
    trader.spot["USDT"][0] -= 100
    # Everything of this coin is gone, so only its price from before is known.
    trader.spot["ETH"][0] = D(0)
    answer = shown()
    assert answer["mismatch"] == {"coins": ["ETH", "USDT", "BTC"], "value": "706"}
    # It counts as taken out, and not as a loss.
    assert D(answer["today"]["overall_return"]) > 0


def test_the_portfolio_with_prices(
    signed_in: TestClient, owner: Owner, trader: Customer, clock: Clock
) -> None:
    trader.deposit("JUNK", "5", clock.now)
    owner.sync(minutes=1)
    rows = {row["asset"]: row for row in signed_in.get("/api/portfolio").json()["holdings"]}
    # The sync is done, and the figures are still those from before the deposit.
    assert rows["JUNK"]["cost"] is None
    owner.figures()
    rows = signed_in.get("/api/portfolio").json()["holdings"]
    assert [row["asset"] for row in rows] == ["USDT", "BTC", "ETH", "JUNK"]
    assert amounts(rows[1], "price", "value", "cost", "unrealised") == [
        60000, 1800, D("1501.5"), D("298.5"),
    ]  # fmt: skip
    assert (rows[3]["price"], rows[3]["value"], rows[3]["unrealised"]) == (None, None, None)


# --- Analytics ---


def test_trading_statistics(signed_in: TestClient, trader: Customer) -> None:
    shown = signed_in.get("/api/analytics").json()
    trades = shown["trades"]
    losing, winning = D("1598.4") - 2002, D("1198.8") - 1001
    converted = 600 - D("500.5")
    assert (trades["closed"], trades["wins"], trades["losses"]) == (3, 2, 1)
    assert abs(D(trades["win_rate"]) - D(2) / 3) < CLOSE
    assert D(trades["average_win"]) == (winning + converted) / 2
    assert D(trades["average_loss"]) == losing
    assert abs(D(trades["profit_factor"]) - (winning + converted) / -losing) < CLOSE
    # Ten, seventeen and eighteen days.
    assert trades["average_holding_seconds"] == 15 * 86400
    assert shown["trades_left_out"] == 0
    assert D(shown["volume"]) == 5000 + 1600 + 1200 + 600
    pairs = {(row["source"], row["symbol"]): row for row in shown["pairs"]}
    assert list(pairs) == [("pair", "BTCUSDT"), ("convert", None)]
    btc = pairs["pair", "BTCUSDT"]
    assert (btc["trades"], btc["closed"], D(btc["win_rate"])) == (3, 2, D("0.5"))
    assert amounts(btc, "volume", "fees", "realised") == [7800, D("7.8"), losing + winning]
    coins = {row["asset"]: row for row in shown["coins"]}
    assert list(coins) == ["USDT", "ETH", "BTC"] or list(coins) == ["BTC", "USDT", "ETH"]
    assert D(coins["BTC"]["profit"]) == losing + winning + converted + D("298.5")
    assert amounts(coins["USDT"], "profit", "rewards", "withdrawal_fees") == [2, 3, 1]


def test_wins_and_losses() -> None:
    def closed(*gains: str) -> Statistics:
        return statistics([ClosedTrade("pair", "BTCUSDT", "BTC", D(gain), DAY) for gain in gains])

    # One that breaks even is a trade, but neither a win nor a loss.
    some = closed("30", "10", "-20", "0")
    assert (some.closed, some.wins, some.losses, some.win_rate) == (4, 2, 1, D("0.5"))
    assert (some.average_win, some.average_loss, some.profit_factor) == (D(20), D(-20), D(2))
    # Without a loss there is nothing to compare the wins with.
    assert (closed("5").profit_factor, closed("-5").profit_factor) == (None, D(0))
    none = closed()
    assert (none.win_rate, none.average_win, none.average_loss, none.average_holding) == (None,) * 4


def test_what_closes_no_trade(
    signed_in: TestClient, owner: Owner, stand_in: StandIn, clock: Clock, only: Only
) -> None:
    """Money for other money, and small balances that became BNB. What they brought still counts."""
    only("deposits", "trades", "dust")
    eur, sol, bnb = (stand_in.add_pair(coin, "USDT") for coin in ("EUR", "SOL", "BNB"))
    for pair, price in ((eur, "1.1"), (sol, "100"), (bnb, "600")):
        stand_in.set_prices(pair, {clock.now - 9 * DAY: price})
    me = owner.open_account(1)
    me.deposit("USDT", "5000", clock.now - 5 * DAY)
    me.trade(eur, "BUY", "1000", "1.1", clock.now - 4 * DAY)
    me.trade(eur, "SELL", "1000", "1.2", clock.now - DAY)
    me.trade(sol, "BUY", "1", "100", clock.now - 4 * DAY)
    me.dust({"SOL": ("0.06", "0.02", "0")}, clock.now - DAY)
    owner.connect(me)
    owner.figures()
    shown = signed_in.get("/api/analytics").json()
    assert (shown["trades"]["closed"], shown["trades"]["win_rate"]) == (0, None)
    found = {
        row["symbol"] or row["source"]: (row["trades"], row["closed"], D(row["realised"]))
        for row in shown["pairs"]
    }
    # 1000 EUR for 0.10 more each, and 6 USDT of SOL that became 12 USDT of BNB.
    assert found == {
        "EURUSDT": (2, 0, D(100)),
        "SOLUSDT": (1, 0, D(0)),
        "other exchange": (0, 0, D(6)),
    }
    # Only trades have a volume.
    assert D(shown["volume"]) == 1100 + 1200 + 100


def test_trades_in_the_middle_of_a_sync(
    signed_in: TestClient, owner: Owner, stand_in: StandIn, clock: Clock, only: Only
) -> None:
    """Your balances were read just before them. So they count from the next sync on, everywhere."""
    only("deposits", "trades")
    btc, eth = stand_in.add_pair("BTC", "USDT"), stand_in.add_pair("ETH", "USDT")
    for pair, price in ((btc, "50000"), (eth, "2000")):
        stand_in.set_prices(pair, {clock.now - 9 * DAY: price})
    me = owner.open_account(1)
    me.deposit("USDT", "10000", clock.now - 5 * DAY)
    me.trade(btc, "BUY", "0.1", "50000", clock.now - 4 * DAY)

    def trade_meanwhile(path: str, _: dict[str, str]) -> None:
        if path.endswith("/openOrders"):
            stand_in.interfere = lambda *_: None
            later = stand_in.now() + timedelta(seconds=5)
            me.trade(btc, "BUY", "0.01", "50000", later)
            me.trade(eth, "BUY", "0.1", "2000", later)

    def trades() -> tuple[int, dict[str, int]]:
        owner.figures()
        shown = signed_in.get("/api/analytics").json()
        return shown["change"]["trades"], {row["symbol"]: row["trades"] for row in shown["pairs"]}

    owner.enter_key(me)
    owner.work()
    stand_in.interfere = trade_meanwhile
    owner.work()
    assert trades() == (1, {"BTCUSDT": 1})
    # The list has them already. What they were worth comes with the figures.
    *newest, _, _ = signed_in.get("/api/transactions").json()["rows"]
    assert {row["coin"] for row in newest} == {"BTC", "ETH"}
    assert {amount["usdt_value"] for row in newest for amount in row["amounts"]} == {None}
    owner.sync(hours=1)
    assert trades() == (3, {"BTCUSDT": 2, "ETHUSDT": 1})


def test_a_part_of_the_history(signed_in: TestClient, trader: Customer) -> None:
    # The price fell on 18 February and rose on the 25th. The first sale was on the 20th.
    span = {"from": "2026-02-18", "to": "2026-02-24"}
    shown = signed_in.get("/api/analytics", params=span).json()
    assert (shown["from_day"], shown["to_day"]) == ("2026-02-18", "2026-02-24")
    assert (shown["first_day"], shown["last_day"]) == ("2026-02-10", "2026-03-02")
    losing = D("1598.4") - 2002
    # 0.06 BTC are left, at 40000. Before that there were 0.1 at 50000.
    assert D(shown["change"]["unrealised"]) == (2400 - 3003) - (5000 - 5005)
    assert D(shown["change"]["realised"]) == losing
    assert D(shown["change"]["profit"]) == losing - 598
    assert (shown["change"]["trades"], shown["trades"]["closed"]) == (1, 1)
    before, after = D(9995), D(9995) + losing - 598
    assert abs(D(shown["change"]["growth"]) - (after / before - 1)) < CLOSE
    assert D(shown["days"][0]["realised"]) == 0
    assert D(shown["days"][-1]["realised"]) == losing
    assert D(shown["days"][-1]["profit"]) == losing - 598
    assert D(shown["days"][-1]["portfolio_value"]) == after
    fall = shown["drawdown"]
    assert abs(D(fall["ratio"]) - (1 - after / before)) < CLOSE
    assert (fall["high_on"], fall["low_on"]) == ("2026-02-18", "2026-02-20")


def test_the_largest_fall() -> None:
    def fall(*indexes: str) -> tuple[Decimal, int, int] | None:
        days = []
        for number, index in enumerate(indexes, 1):
            day = beginning()
            day.day, day.growth_index = date(2026, 3, number), D(index)
            days.append(day)
        found = largest_fall(beginning(), days)
        return (found.ratio, found.high_on.day, found.low_on.day) if found else None

    # From 1.2 to 0.9. What came down after the last high was less.
    assert fall("1.1", "1.2", "1", "0.9", "1.5", "1.2") == (D("0.25"), 2, 4)
    assert fall("1", "1.1") is None
    # A period begins with what there was the day before.
    assert fall("0.8", "0.9") == (D("0.2"), 1, 1)


@pytest.mark.parametrize(
    ("unit", "spans"),
    [
        ("week", ["02-10 02-15", "02-16 02-22", "02-23 03-01", "03-02 03-02"]),
        ("month", ["02-10 02-28", "03-01 03-02"]),
        ("year", ["02-10 03-02"]),
    ],
)
def test_performance_by_period(
    signed_in: TestClient, trader: Customer, unit: str, spans: list[str]
) -> None:
    rows = signed_in.get("/api/analytics/periods", params={"unit": unit}).json()
    assert [f"{row['first'][5:]} {row['last'][5:]}" for row in rows] == spans
    whole = signed_in.get("/api/analytics").json()["change"]
    for name in ("profit", "realised", "unrealised", "fees_paid", "put_in", "taken_out"):
        assert abs(add_up(rows, name) - D(whole[name])) < CLOSE, name
    assert sum(row["trades"] for row in rows) == whole["trades"]
    together = D(1)
    for row in rows:
        together *= 1 + D(row["growth"])
    assert abs(together - 1 - D(whole["growth"])) < CLOSE


def test_one_coin_over_time(signed_in: TestClient, trader: Customer) -> None:
    rows = signed_in.get("/api/analytics/coins/ETH").json()
    assert len(rows) == 21
    assert amounts(rows[17], "quantity", "value", "cost") == [0, 0, 0]
    assert amounts(rows[18], "quantity", "price", "value", "cost") == [D("0.3"), 2000, 600, 600]
    assert {row["in_shorts"] for row in rows} == {"0"}
    assert signed_in.get("/api/analytics/coins/NEVER").json()[0]["quantity"] == "0"


def test_allocation_over_time(signed_in: TestClient, trader: Customer) -> None:
    shares = signed_in.get("/api/analytics").json()["allocation"]
    assert shares["coins"] == ["USDT", "BTC", "ETH"]
    assert len(shares["days"]) == 21
    first = shares["days"][0]
    assert first["day"] == "2026-02-10"
    assert abs(D(first["shares"][0]) - D(4995) / 9995) < CLOSE
    for day in shares["days"]:
        assert abs(sum((D(share) for share in day["shares"]), D(0)) - 1) < CLOSE


@pytest.mark.parametrize(
    ("span", "why"),
    [
        ({"from": "2026-03-01", "to": "2026-02-01"}, "The first day is after the last one."),
        ({"to": "2020-01-01"}, "Your history has nothing in this period."),
        ({"from": "yesterday"}, "Check these fields: from."),
    ],
)
def test_periods_that_make_no_sense(
    signed_in: TestClient, trader: Customer, span: dict[str, str], why: str
) -> None:
    for page in ("analytics", "analytics/periods?unit=day", "analytics/coins/BTC"):
        response = signed_in.get(f"/api/{page}", params={**span, "unit": "day"})
        assert (response.status_code, response.json()) == (422, {"detail": why})


@pytest.mark.parametrize("seed", range(3))
def test_every_part_adds_up_to_the_whole(
    signed_in: TestClient, owner: Owner, stand_in: StandIn, clock: Clock, only: Only, seed: int
) -> None:
    """For any period of any history: by coin, by pair and by day it must be the same profit."""
    only("deposits", "withdrawals", "converts", "trades", "rewards")
    me = owner.open_account(1)
    live_wildly(me, stand_in, clock.now, seed + 10)
    owner.connect(me)
    owner.figures()
    owner.worker.prices.ask()
    chance = random.Random(seed)  # noqa: S311 (nothing secret)
    today = clock.now.date()
    spans: list[tuple[date, date]] = [(today - 90 * DAY, today)]
    for _ in range(5):
        first = today - chance.randint(0, 60) * DAY
        spans.append((first, first + chance.randint(0, 30) * DAY))
    for first, last in spans:
        span = {"from": str(first), "to": str(last)}
        shown = signed_in.get("/api/analytics", params=span).json()
        whole = {name: D(value) for name, value in shown["change"].items()}

        for name in ("profit", "realised", "unrealised", "rewards", "withdrawn_gains"):
            assert abs(add_up(shown["coins"], name) - whole[name]) < CLOSE, (span, name)
        coins, pairs = shown["coins"], shown["pairs"]
        assert abs(add_up(coins, "withdrawal_fees") - whole["withdrawal_fees"]) < CLOSE
        assert abs(add_up(pairs, "realised") - whole["realised"]) < CLOSE, span
        assert abs(add_up(pairs, "fees") - whole["fees_paid"]) < CLOSE, span
        assert add_up(pairs, "trades") == whole["trades"], span
        assert add_up(pairs, "closed") == add_up(coins, "closed") == shown["trades"]["closed"]
        rows = signed_in.get("/api/analytics/periods", params={**span, "unit": "day"}).json()
        assert abs(add_up(rows, "profit") - whole["profit"]) < CLOSE
        # And the profit is what the value rose by, apart from money that came in or went out.
        rose = D(shown["days"][-1]["portfolio_value"]) - D(shown["value_before"])
        assert abs(rose - whole["put_in"] + whole["taken_out"] - whole["profit"]) < CLOSE
