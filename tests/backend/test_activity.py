"""The lists of transactions and orders, with their filters, through the web API."""

from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient

from conftest import Only
from owner import Clock, Owner
from stand_in import Customer, StandIn, live_a_little, move_prices

D = Decimal
DAY = timedelta(days=1)


@pytest.fixture
def me(owner: Owner, stand_in: StandIn, clock: Clock, short_history: None) -> Customer:
    """One of everything, and two orders: one that is still open and one that was cancelled."""
    me = owner.open_account(1)
    live_a_little(me, stand_in, clock.now)
    for coin in ("EUR", "NEW"):
        stand_in.add_pair(coin, "USDT")
    move_prices(stand_in, clock.now)
    me.order("BTCUSDT", "SELL", "0.02", "95000", clock.now - 2 * DAY)["executedQty"] = "0.005"
    me.order("ETHBTC", "BUY", "0.1", "0.03", clock.now - 3 * DAY, status="CANCELED")
    owner.connect(me)
    owner.figures()
    return me


def ask(signed_in: TestClient, what: str = "transactions", /, **filters: object) -> dict[str, Any]:
    params = {name: str(value) for name, value in filters.items()}
    response = signed_in.get(f"/api/{what}", params=params)
    assert response.status_code == 200, response.text
    answer: dict[str, Any] = response.json()
    return answer


def types(answer: dict[str, Any]) -> list[str]:
    return [row["type"] for row in answer["rows"]]


def test_transactions(signed_in: TestClient, me: Customer) -> None:
    everything = ask(signed_in)
    assert everything["total"] == len(everything["rows"]) == 24
    moments = [row["occurred_at"] for row in everything["rows"]]
    assert moments == sorted(moments, reverse=True)

    (deposit,) = ask(signed_in, type="fiat deposit")["rows"]
    assert [(row["asset"], row["amount"], row["role"]) for row in deposit["amounts"]] == [
        ("EUR", "5000", "received")
    ]
    assert (deposit["coin"], deposit["price_in"]) == ("EUR", "USDT")
    # Buying does not make a profit, and selling does.
    trades = ask(signed_in, type="trade")["rows"]
    assert [(row["type"], row["coin"], row["price"], row["price_in"]) for row in trades] == [
        ("buy", "币安人生", "0.0001", "USDT"),
        ("buy", "OLD", "0.123456", "USDT"),
        ("buy", "ETH", "0.05", "BTC"),
        ("sell", "BTC", "31000", "USDT"),
        ("buy", "BTC", "30000.1", "USDT"),
    ]
    assert [ask(signed_in, type=side)["total"] for side in ("buy", "sell")] == [4, 1]
    sold, bought = trades[3], trades[4]
    assert bought["profit"] is None
    # 0.1 BTC had cost 3000.01 and a fee of 0.0075 BNB.
    fee = -D(bought["amounts"][2]["usdt_value"])
    assert abs(D(sold["profit"]) - (930 - D("0.93") - (D("3000.01") + fee) * D("0.3"))) < D("1e-6")
    # Paying with BTC sells it.
    assert trades[2]["profit"] is not None

    # The fees of trading, and those of withdrawals.
    with_fee = ask(signed_in, with_fee=True)
    fees = [
        -D(entry["usdt_value"])
        for row in with_fee["rows"]
        for entry in row["amounts"]
        if entry["role"] == "fee"
    ]
    today = signed_in.get("/api/dashboard").json()["today"]
    assert with_fee["fees_without_value"] == 0
    assert abs(D(with_fee["fees"]) - sum(fees, D(0))) < D("1e-6")
    assert abs(sum(fees, D(0)) - D(today["fees_paid"]) - D(today["withdrawal_fees"])) < D("1e-6")

    # Only the whole number of an order finds it, because parts of it are in many others.
    [number] = [row["order_id"] for row in ask(signed_in, "orders", side="SELL")["rows"][1:]]
    assert [row["id"] for row in ask(signed_in, search=number)["rows"]] == [sold["id"]]
    assert ask(signed_in, search=number[:1])["total"] == 0

    offered = signed_in.get("/api/transactions/choices").json()
    assert {row["type"]: row["count"] for row in offered["types"]}["buy"] == 4
    assert sum(row["count"] for row in offered["types"]) == 24
    assert offered["coins"] == sorted(offered["coins"])
    assert {"AUD", "BTC", "币安人生"} <= set(offered["coins"])


def test_before_the_figures_are_there(
    signed_in: TestClient, owner: Owner, stand_in: StandIn, clock: Clock, short_history: None
) -> None:
    """Nobody knows yet what a fee in BNB was worth. That is not the same as 0."""
    me = owner.open_account(1)
    stand_in.add_pair("BNB", "USDT")
    pair = stand_in.add_pair("BTC", "USDT")
    me.deposit("USDT", "4000", clock.now - 3 * DAY)
    me.deposit("BNB", "1", clock.now - 3 * DAY)
    me.trade(pair, "BUY", "0.1", "30000", clock.now - 2 * DAY, ("0.01", "BNB"))
    owner.connect(me)
    unknown = ask(signed_in)
    assert (unknown["total"], unknown["fees"], unknown["fees_without_value"]) == (3, "0", 1)
    assert {row["usdt_value"] for row in unknown["rows"][0]["amounts"]} == {None}

    move_prices(stand_in, clock.now)
    owner.figures()
    known = ask(signed_in)
    assert D(known["fees"]) > 0
    assert known["fees_without_value"] == 0


def test_filters(signed_in: TestClient, me: Customer) -> None:
    cases: list[tuple[dict[str, object], list[str]]] = [
        ({"type": "withdrawal"}, ["withdrawal"]),
        ({"coin": "NEW"}, ["reward"]),
        ({"coin": "BTC", "type": "convert"}, ["convert"]),
        ({"search": "币安"}, ["buy"]),
        ({"search": "ethb"}, ["buy"]),
        ({"search": "old"}, ["dust", "buy"]),
        ({"search": "launch"}, ["reward"]),
        ({"search": "%"}, []),
        ({"search": "nothing like it"}, []),
        ({"with_fee": True, "type": "fiat withdrawal"}, ["fiat withdrawal"]),
        ({"since": "2025-11-03T09:00Z", "until": "2025-11-04T09:01Z"}, ["deposit", "deposit"]),
        ({"since": "2025-11-03T20:00+11:00", "until": "2025-11-04T20:00+11:00"}, ["deposit"]),
        ({"until": "2025-11-03T00:00Z"}, ["fiat deposit"]),
    ]
    for filters, found in cases:
        answer = ask(signed_in, **filters)
        assert (types(answer), answer["total"]) == (found, len(found)), filters

    orders: list[tuple[dict[str, object], int]] = [
        ({}, 7),
        ({"state": "open"}, 1),
        ({"state": "filled"}, 5),
        ({"state": "not filled"}, 1),
        ({"side": "SELL"}, 2),
        ({"side": "SELL", "state": "filled"}, 1),
        ({"coin": "ETH"}, 2),
        ({"coin": "BTC"}, 5),
        ({"search": "old"}, 1),
        ({"search": "nothing"}, 0),
        ({"since": "2026-02-01T00:00Z"}, 2),
        ({"until": "2025-11-09T00:00Z"}, 1),
    ]
    for filters, count in orders:
        answer = ask(signed_in, "orders", **filters)
        assert (answer["total"], len(answer["rows"])) == (count, count), filters


def test_orders(signed_in: TestClient, me: Customer) -> None:
    everything = ask(signed_in, "orders")
    assert [(row["symbol"], row["side"], row["status"]) for row in everything["rows"]] == [
        ("BTCUSDT", "SELL", "PARTIALLY_FILLED"),
        ("ETHBTC", "BUY", "CANCELED"),
        ("币安人生USDT", "BUY", "FILLED"),
        ("OLDUSDT", "BUY", "FILLED"),
        ("ETHBTC", "BUY", "FILLED"),
        ("BTCUSDT", "SELL", "FILLED"),
        ("BTCUSDT", "BUY", "FILLED"),
    ]
    still_open, cancelled, sold = (everything["rows"][number] for number in (0, 1, 5))
    assert (still_open["quantity"], still_open["executed_quantity"]) == ("0.02", "0.005")
    assert (cancelled["average_price"], cancelled["value"]) == (None, None)
    assert (sold["average_price"], sold["value"], sold["fees"]) == ("31000", "930", "0.93")
    assert (sold["price"], sold["stop_price"]) == ("31000", None)
    # The same as that of its one trade.
    trades = ask(signed_in, type="trade")["rows"]
    assert sold["profit"] == trades[3]["profit"]
    assert everything["rows"][6]["profit"] is None


def test_pages(signed_in: TestClient, owner: Owner, clock: Clock, only: Only) -> None:
    only("deposits")
    me = owner.open_account(1)
    for number in range(103):
        me.deposit("USDT", str(number + 1), clock.now - timedelta(hours=number + 1))
    owner.connect(me)
    seen = [ask(signed_in, page=number) for number in (1, 2, 3, 4)]
    assert [len(answer["rows"]) for answer in seen] == [50, 50, 3, 0]
    assert {answer["total"] for answer in seen} == {103}
    amounts = [row["amounts"][0]["amount"] for answer in seen for row in answer["rows"]]
    assert amounts == [str(number + 1) for number in range(103)]
    for page in ("0", "-1", "x"):
        assert signed_in.get("/api/transactions", params={"page": page}).status_code == 422


def test_a_reward_that_is_listed_twice_is_shown_once(
    signed_in: TestClient, owner: Owner, clock: Clock, only: Only
) -> None:
    only("rewards", "simple_earn", "deposits")
    me = owner.open_account(1)
    me.deposit("USDT", "100", clock.now - 9 * DAY)
    me.subscribe("USDT", "100", clock.now - 8 * DAY)
    me.earn_reward("USDT", "0.01", clock.now - 5 * DAY)
    me.list_reward("USDT", "0.01", clock.now - 5 * DAY + timedelta(hours=3), "Flexible")
    owner.connect(me)
    assert types(ask(signed_in)) == ["reward", "earn", "deposit"]
    offered = signed_in.get("/api/transactions/choices").json()["types"]
    assert {row["type"]: row["count"] for row in offered}["reward"] == 1


def test_an_order_in_many_trades(
    signed_in: TestClient, owner: Owner, stand_in: StandIn, clock: Clock, only: Only
) -> None:
    """Its price is the average, and what it cost and brought is added up. It counts as one trade,
    on the day on which it began.
    """
    only("deposits", "trades", "orders")
    btc = stand_in.add_pair("BTC", "USDT")
    stand_in.set_prices(btc, {clock.now - 9 * DAY: "50000"})
    me = owner.open_account(1)
    me.deposit("USDT", "10000", clock.now - 7 * DAY)
    me.trade(btc, "BUY", "0.01", "40000", clock.now - 6 * DAY)
    me.trade(btc, "BUY", "0.1", "50000", clock.now - 4 * DAY)
    first = me.trade(btc, "SELL", "0.03", "51000", clock.now - DAY, fee=("1", "USDT"))
    second = me.trade(btc, "SELL", "0.01", "50600", clock.now, fee=("0.5", "USDT"))
    # Binance filled one order in two parts.
    order = me.orders["BTCUSDT"].pop()
    second["orderId"] = first["orderId"]
    me.orders["BTCUSDT"][-1] |= {"origQty": "0.04", "executedQty": "0.04"}
    assert order["side"] == "SELL"
    owner.connect(me)
    owner.figures()
    row = ask(signed_in, "orders", side="SELL")["rows"][0]
    assert (row["average_price"], row["value"], row["fees"]) == ("50900", "2036", "1.5")
    assert (row["coin"], row["price_in"]) == ("BTC", "USDT")
    assert D(row["profit"]) == 2036 - D("1.5") - 400 - 1500

    # It is one transaction too, with the same figures.
    sales = ask(signed_in, type="sell")
    [sale] = sales["rows"]
    assert (sale["price"], sale["profit"], sales["fees"]) == ("50900", row["profit"], "1.5")
    assert [(part["role"], part["asset"], part["amount"]) for part in sale["amounts"]] == [
        ("given", "BTC", "-0.04"),
        ("received", "USDT", "2036"),
        ("fee", "USDT", "-1.5"),
    ]
    # When a part of it matches, all of it is shown. It belongs to the day on which it ended.
    today = f"{clock.now:%Y-%m-%d}T00:00Z"
    for filters in ({"search": first["orderId"]}, {"search": first["id"]}, {"since": today}):
        assert ask(signed_in, **filters)["rows"] == [sale], filters
    assert ask(signed_in, until=today, type="sell")["total"] == 0
    assert ask(signed_in)["total"] == 4

    shown = signed_in.get("/api/analytics").json()
    assert (shown["change"]["trades"], shown["trades"]["closed"]) == (3, 1)
    # 0.01 BTC was held for five days, 0.02 for three and 0.01 for four.
    assert shown["trades"]["average_holding_seconds"] == 3.75 * 86400
    for period, trades in (({"to": "2026-03-01"}, 3), ({"from": "2026-03-02"}, 0)):
        shown = signed_in.get("/api/analytics", params=period).json()
        assert (shown["change"]["trades"], shown["pairs"][0]["trades"]) == (trades, trades)


@pytest.mark.parametrize(
    "filters",
    [
        {"type": "gift"},
        {"since": "2026-03-01T00:00Z", "until": "2026-03-01T00:00Z"},
        {"since": "2026-03-01T00:00"},
        {"search": "x" * 101},
        {"since": "soon"},
    ],
)
def test_filters_that_make_no_sense(
    signed_in: TestClient, owner: Owner, clock: Clock, only: Only, filters: dict[str, Any]
) -> None:
    only("deposits")
    owner.connect(owner.open_account(1))
    assert signed_in.get("/api/transactions", params=filters).status_code == 422
