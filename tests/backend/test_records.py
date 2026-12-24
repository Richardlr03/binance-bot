"""What each kind of record means, in amounts that came in or went out.

The records have the fields that Binance documents. Where a test says "real figures", the amounts
come from a record that someone published, and they only fit one way of reading it.
"""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest

from app.portfolio import records
from app.portfolio.records import (
    Entry,
    Event,
    NotUnderstood,
    Reader,
    Waiting,
    moment,
    number,
    plain,
)

PAIRS = {"BTCUSDT": ("BTC", "USDT"), "ETHBTC": ("ETH", "BTC")}
AT = 1_700_000_000_000
WHEN = datetime(2023, 11, 14, 22, 13, 20, tzinfo=UTC)


def read(reader: Reader, record: dict[str, Any], scope: str = "") -> Event:
    event = reader(record, scope, PAIRS)
    assert isinstance(event, Event)
    return event


def amounts(event: Event) -> list[tuple[str, str, str | None, str]]:
    return [(entry.asset, plain(entry.amount), entry.wallet, entry.role) for entry in event.entries]


def without(record: dict[str, Any], *names: str) -> dict[str, Any]:
    return {name: value for name, value in record.items() if name not in names}


# --- Trades and orders ---

TRADE = {
    "symbol": "BTCUSDT",
    "id": 28457,
    "orderId": 100234,
    "price": "30000.50",
    "qty": "0.10000000",
    "quoteQty": "3000.05000000",
    "commission": "0.00750000",
    "commissionAsset": "BNB",
    "time": AT,
    "isBuyer": True,
    "isMaker": False,
}


def test_buying_and_selling() -> None:
    bought = read(records.trade, TRADE, "BTCUSDT")
    assert (bought.type, bought.occurred_at, bought.symbol) == ("trade", WHEN, "BTCUSDT")
    assert bought.order_id == 100234
    assert amounts(bought) == [
        ("BTC", "0.1", "spot", "received"),
        ("USDT", "-3000.05", "spot", "given"),
        ("BNB", "-0.0075", "spot", "fee"),
    ]
    sold = read(records.trade, TRADE | {"isBuyer": False, "commissionAsset": "USDT"}, "BTCUSDT")
    assert amounts(sold) == [
        ("BTC", "-0.1", "spot", "given"),
        ("USDT", "3000.05", "spot", "received"),
        ("USDT", "-0.0075", "spot", "fee"),
    ]
    free = read(records.trade, TRADE | {"commission": "0"}, "BTCUSDT")
    assert len(free.entries) == 2


def test_a_pair_that_is_not_known() -> None:
    with pytest.raises(NotUnderstood, match="unknown trading pair: XYZUSDT"):
        records.trade(TRADE, "XYZUSDT", PAIRS)


@pytest.mark.parametrize("status", ["NEW", "PARTIALLY_FILLED", "PENDING_NEW", "PENDING_CANCEL"])
def test_an_open_order(status: str) -> None:
    assert records.order({"status": status}, "BTCUSDT", PAIRS) == Waiting(
        "An order on BTCUSDT is still open."
    )


@pytest.mark.parametrize(
    "status", ["FILLED", "CANCELED", "REJECTED", "EXPIRED", "EXPIRED_IN_MATCH"]
)
def test_an_order_changes_nothing_by_itself(status: str) -> None:
    assert records.order({"status": status}, "BTCUSDT", PAIRS) is None


# --- Deposits and withdrawals ---

DEPOSIT = {
    "id": "769800519366885376",
    "amount": "0.001",
    "coin": "BNB",
    "status": 1,
    "insertTime": AT - 60_000,
    "completeTime": AT,
    "transferType": 0,
    "walletType": 0,
}


def test_a_deposit() -> None:
    event = read(records.deposit, DEPOSIT)
    assert (event.type, event.occurred_at, event.note) == ("deposit", WHEN, None)
    assert amounts(event) == [("BNB", "0.001", "spot", "received")]
    # Older records do not say when it was credited.
    for old in (DEPOSIT | {"completeTime": 0}, without(DEPOSIT, "completeTime")):
        assert read(records.deposit, old).occurred_at == datetime(
            2023, 11, 14, 22, 12, 20, tzinfo=UTC
        )
    internal = read(records.deposit, DEPOSIT | {"transferType": 1, "walletType": 1})
    assert internal.note == "From another Binance account"
    assert amounts(internal) == [("BNB", "0.001", "funding", "received")]


@pytest.mark.parametrize("status", [0, 6, 7, 8])
def test_a_deposit_that_is_not_final(status: int) -> None:
    waiting = records.deposit(DEPOSIT | {"status": status}, "", PAIRS)
    assert isinstance(waiting, Waiting)
    assert waiting.asset == "BNB"
    assert "0.001 BNB" in waiting.reason


def test_a_rejected_deposit() -> None:
    assert records.deposit(DEPOSIT | {"status": 2}, "", PAIRS) is None


# Real figures: the balance went down by 29.00.
WITHDRAWAL = {
    "id": "withdrawal 1",
    "amount": "28.75",
    "transactionFee": "0.25",
    "coin": "XRP",
    "status": 6,
    "applyTime": "2023-11-14 22:13:20",
    "transferType": 0,
    "walletType": 0,
}


def test_the_network_fee_comes_on_top_of_a_withdrawal() -> None:
    event = read(records.withdrawal, WITHDRAWAL)
    assert (event.type, event.occurred_at) == ("withdrawal", WHEN)
    assert amounts(event) == [
        ("XRP", "-28.75", "spot", "given"),
        ("XRP", "-0.25", "spot", "fee"),
    ]
    assert sum(entry.amount for entry in event.entries) == Decimal("-29.00")


@pytest.mark.parametrize("status", [0, 2, 4, 7])
def test_a_withdrawal_on_its_way(status: int) -> None:
    assert records.withdrawal(WITHDRAWAL | {"status": status}, "", PAIRS) == Waiting(
        "A withdrawal of 28.75 XRP is not finished yet.", "XRP"
    )


@pytest.mark.parametrize("status", [1, 3, 5])
def test_a_withdrawal_that_did_not_happen(status: int) -> None:
    assert records.withdrawal(WITHDRAWAL | {"status": status}, "", PAIRS) is None


# --- Money ---

# Real figures: the balance went down by 29.99.
FIAT = {
    "orderNo": "transfer 1",
    "fiatCurrency": "GBP",
    "indicatedAmount": "29.99",
    "amount": "28.49",
    "totalFee": "1.50",
    "method": "BankAccount",
    "status": "Successful",
    "createTime": AT,
    "updateTime": AT + 5,
}


def test_money_to_a_bank() -> None:
    event = read(records.fiat, FIAT, "withdrawals")
    assert event.type == "fiat withdrawal"
    assert amounts(event) == [("GBP", "-28.49", None, "given"), ("GBP", "-1.5", None, "fee")]
    assert sum(entry.amount for entry in event.entries) == Decimal("-29.99")


def test_money_from_a_bank() -> None:
    event = read(records.fiat, FIAT, "deposits")
    assert event.type == "fiat deposit"
    assert amounts(event) == [("GBP", "28.49", None, "received")]
    assert event.note == "A fee of 1.5 GBP was taken before it arrived"


# Real figures: 4.462 at 4.437472 each is 19.8, and with the fee of 0.2 it is the 20 that was paid.
CARD = {
    "orderNo": "payment 1",
    "sourceAmount": "20.0",
    "fiatCurrency": "EUR",
    "obtainAmount": "4.462",
    "cryptoCurrency": "LUNA",
    "totalFee": "0.2",
    "price": "4.437472",
    "status": "Completed",
    "paymentMethod": "Credit Card",
    "createTime": AT,
    "updateTime": AT + 5,
}


def test_the_price_of_a_card_purchase_includes_the_fee() -> None:
    event = read(records.card, CARD, "purchases")
    assert amounts(event) == [
        ("LUNA", "4.462", None, "received"),
        ("EUR", "-19.8", None, "given"),
        ("EUR", "-0.2", None, "fee"),
        # From a card, so it never was in the balance.
        ("EUR", "20", None, "paid in"),
    ]
    assert event.note == "Paid with: Credit Card"
    from_balance = read(records.card, CARD | {"paymentMethod": "Cash Balance"}, "purchases")
    assert amounts(from_balance) == amounts(event)[:3]


@pytest.mark.parametrize(("stated", "why"), [("19.6", "after the fee"), ("19.8", "before the fee")])
def test_a_card_sale_is_read_with_the_help_of_its_price(stated: str, why: str) -> None:
    event = read(records.card, CARD | {"sourceAmount": stated}, "sales")
    assert amounts(event) == [
        ("LUNA", "-4.462", None, "given"),
        ("EUR", "19.8", None, "received"),
        ("EUR", "-0.2", None, "fee"),
    ], why


P2P = {
    "orderNumber": "20219644646554779648",
    "tradeType": "BUY",
    "asset": "USDT",
    "fiat": "AUD",
    "amount": "500.00",
    "totalPrice": "750.00",
    "orderStatus": "COMPLETED",
    "createTime": AT,
    "commission": "0.5",
    "takerCommission": "0.05",
    "advertisementRole": "TAKER",
}


def test_p2p_money_never_touches_the_balance() -> None:
    bought = read(records.p2p, P2P)
    assert amounts(bought) == [
        ("USDT", "500", "funding", "received"),
        ("USDT", "-0.05", "funding", "fee"),
        ("AUD", "-750", None, "given"),
        ("AUD", "750", None, "paid in"),
    ]
    sold = read(records.p2p, P2P | {"tradeType": "SELL", "advertisementRole": "MAKER"})
    assert amounts(sold) == [
        ("USDT", "-500", "funding", "given"),
        ("USDT", "-0.5", "funding", "fee"),
        ("AUD", "750", None, "received"),
        ("AUD", "-750", None, "paid out"),
    ]
    old = read(records.p2p, without(P2P, "takerCommission"))
    assert len(old.entries) == 3


# --- Changing one coin into another ---

CONVERT = {
    "orderId": 940708407462087195,
    "orderStatus": "SUCCESS",
    "fromAsset": "USDT",
    "fromAmount": "20",
    "toAsset": "BNB",
    "toAmount": "0.06154036",
    "createTime": AT,
}


def test_a_convert() -> None:
    event = read(records.convert, CONVERT)
    assert (event.type, event.occurred_at) == ("convert", WHEN)
    assert amounts(event) == [
        ("USDT", "-20", None, "given"),
        ("BNB", "0.06154036", None, "received"),
    ]


# Real figures from 4 August 2021. At the price of that day, 0.00002992 BNB is what the coins were
# worth before the fee, so the fee still has to be taken off.
DUST = {
    "operateTime": AT,
    "transId": 45178372831,
    "totalTransferedAmount": "0.00002992",
    "totalServiceChargeAmount": "0.0000006",
    "userAssetDribbletDetails": [
        {
            "transId": 45178372831,
            "serviceChargeAmount": "0.0000006",
            "amount": "0.009669",
            "operateTime": AT,
            "transferedAmount": "0.00002992",
            "fromAsset": "USDT",
        }
    ],
}


def test_small_balances_turned_into_bnb() -> None:
    event = read(records.dust, DUST)
    assert amounts(event) == [
        ("USDT", "-0.009669", None, "given"),
        ("BNB", "0.00002992", None, "received"),
        ("BNB", "-0.0000006", None, "fee"),
    ]
    other = DUST | {
        "userAssetDribbletDetails": [
            DUST["userAssetDribbletDetails"][0] | {"targetAsset": "USDC"}  # type: ignore[index]
        ]
    }
    assert {entry.asset for entry in read(records.dust, other).entries} == {"USDT", "USDC"}
    with pytest.raises(NotUnderstood, match="userAssetDribbletDetails"):
        records.dust(DUST | {"userAssetDribbletDetails": []}, "", PAIRS)


# --- Rewards, Simple Earn, Pay, transfers ---


def test_rewards() -> None:
    record = {"amount": "10", "asset": "BHFT", "divTime": AT, "enInfo": "Airdrop", "direction": 1}
    event = read(records.reward, record)
    assert (event.type, event.note) == ("reward", "Airdrop")
    assert amounts(event) == [("BHFT", "10", None, "received")]
    assert read(records.reward, without(record, "direction")) == event
    taken_back = read(records.reward, record | {"direction": -1})
    assert amounts(taken_back) == [("BHFT", "-10", None, "given")]
    with pytest.raises(NotUnderstood, match="unknown direction: 3"):
        records.reward(record | {"direction": 3}, "", PAIRS)


EARN = {"asset": "USDT", "amount": "100", "time": AT}


def test_simple_earn_moves_coins_that_stay_yours() -> None:
    into = EARN | {"status": "SUCCESS", "type": "AUTO", "sourceAccount": "FUNDING"}
    event = read(records.earn, into, "flexible subscriptions")
    assert amounts(event) == [
        ("USDT", "-100", "funding", "moved"),
        ("USDT", "100", "earn", "moved"),
    ]
    out = read(records.earn, EARN | {"status": "PAID"}, "locked redemptions")
    assert amounts(out) == [("USDT", "-100", "earn", "moved"), ("USDT", "100", "spot", "moved")]
    # Both wallets at once, so Binance does not say how much came from which.
    both = read(records.earn, into | {"sourceAccount": "ALL"}, "locked subscriptions")
    assert amounts(both)[0] == ("USDT", "-100", None, "moved")
    # Not your coins.
    assert records.earn(into | {"type": "TRIAL"}, "flexible subscriptions", PAIRS) is None


def test_leaving_a_locked_product_early_can_cost_something() -> None:
    early = EARN | {"amount": "99.5", "originalAmount": "100", "status": "PAID"}
    event = read(records.earn, early, "locked redemptions")
    assert amounts(event) == [
        ("USDT", "-100", "earn", "moved"),
        ("USDT", "100", "spot", "moved"),
        ("USDT", "-0.5", "spot", "fee"),
    ]
    with pytest.raises(NotUnderstood, match="more came out of Simple Earn than went in"):
        records.earn(early | {"amount": "101"}, "locked redemptions", PAIRS)


@pytest.mark.parametrize(
    ("kind", "wallet", "note"),
    [
        ("REALTIME", "earn", "Simple Earn interest"),
        ("BONUS", "spot", "Simple Earn bonus"),
        ("REWARDS", "spot", "Simple Earn rewards"),
        ("SOMETHING_NEW", "spot", "Simple Earn (SOMETHING_NEW)"),
    ],
)
def test_simple_earn_rewards(kind: str, wallet: str, note: str) -> None:
    flexible = {"asset": "USDT", "rewards": "0.00687654", "type": kind, "time": AT}
    event = read(records.earn, flexible, "flexible rewards")
    assert (event.type, event.note) == ("reward", note)
    assert amounts(event) == [("USDT", "0.00687654", wallet, "received")]


def test_binance_pay() -> None:
    record = {
        "orderType": "C2C",
        "transactionTime": AT,
        "amount": "23.72469206",
        "currency": "BNB",
        "fundsDetail": [{"currency": "BNB", "amount": "23.72469206"}],
    }
    received = read(records.pay, record)
    assert (received.type, received.note) == ("pay", "Between two people")
    assert read(records.pay, record | {"orderType": "SOMETHING_NEW"}).note == "SOMETHING_NEW"
    assert amounts(received) == [("BNB", "23.72469206", None, "received")]
    # Something that costs 20 USDT can be paid with other coins.
    parts = [{"currency": "BNB", "amount": "0.02"}, {"currency": "USDT", "amount": "8"}]
    paid = read(records.pay, record | {"amount": "-20", "currency": "USDT", "fundsDetail": parts})
    assert amounts(paid) == [("BNB", "-0.02", None, "given"), ("USDT", "-8", None, "given")]
    unsaid = read(records.pay, without(record | {"amount": "-20"}, "fundsDetail"))
    assert amounts(unsaid) == [("BNB", "-20", None, "given")]


@pytest.mark.parametrize(
    ("scope", "expected", "note"),
    [
        (
            "MAIN_FUNDING",
            [("USDT", "-5", "spot", "moved"), ("USDT", "5", "funding", "moved")],
            "From Spot to Funding",
        ),
        ("MAIN_UMFUTURE", [("USDT", "-5", "spot", "given")], "From Spot to USD-M Futures"),
        (
            "PORTFOLIO_MARGIN_MAIN",
            [("USDT", "5", "spot", "received")],
            "From Portfolio Margin to Spot",
        ),
        (
            "MAIN_PORTFOLIO_MARGIN",
            [("USDT", "-5", "spot", "given")],
            "From Spot to Portfolio Margin",
        ),
        ("MARGIN_FUNDING", [("USDT", "5", "funding", "received")], "From Cross Margin to Funding"),
    ],
)
def test_transfers_between_wallets(
    scope: str, expected: list[tuple[str, str, str, str]], note: str
) -> None:
    record = {"asset": "USDT", "amount": "5", "status": "CONFIRMED", "timestamp": AT}
    event = read(records.transfer, record, scope)
    assert (amounts(event), event.note) == (expected, note)


# --- What is not final, or not understood ---

FINAL = [
    (records.deposit, "", DEPOSIT, "status"),
    (records.withdrawal, "", WITHDRAWAL, "status"),
    (records.fiat, "deposits", FIAT, "status"),
    (records.fiat, "withdrawals", FIAT, "status"),
    (records.card, "purchases", CARD, "status"),
    (records.card, "sales", CARD, "status"),
    (records.p2p, "", P2P, "orderStatus"),
    (records.convert, "", CONVERT, "orderStatus"),
    (records.order, "BTCUSDT", {"status": "FILLED"}, "status"),
    (records.earn, "flexible subscriptions", EARN | {"status": "SUCCESS"}, "status"),
    (records.earn, "locked redemptions", EARN | {"status": "PAID"}, "status"),
    (
        records.transfer,
        "MAIN_FUNDING",
        {"asset": "USDT", "amount": "5", "status": "CONFIRMED", "timestamp": AT},
        "status",
    ),
]


@pytest.mark.parametrize(("reader", "scope", "record", "field"), FINAL)
def test_a_status_that_is_new_to_this_app_is_never_guessed(
    reader: Reader, scope: str, record: dict[str, Any], field: str
) -> None:
    with pytest.raises(NotUnderstood, match="unknown status: Something new"):
        reader(record | {field: "Something new"}, scope, PAIRS)


@pytest.mark.parametrize(
    ("reader", "scope", "record", "field", "status"),
    [
        (records.fiat, "deposits", FIAT, "status", "Processing"),
        (records.fiat, "withdrawals", FIAT, "status", "Refunding"),
        (records.card, "purchases", CARD, "status", "Processing"),
        (records.convert, "", CONVERT, "orderStatus", "PROCESS"),
        *((records.p2p, "", P2P, "orderStatus", s) for s in ("TRADING", "IN_APPEAL")),
        (records.earn, "flexible redemptions", EARN, "status", "CREATED"),
        (records.earn, "locked subscriptions", EARN, "status", "PURCHASING"),
    ],
)
def test_what_is_not_final_waits(
    reader: Reader, scope: str, record: dict[str, Any], field: str, status: str
) -> None:
    assert isinstance(reader(record | {field: status}, scope, PAIRS), Waiting)


@pytest.mark.parametrize(
    ("reader", "scope", "record", "field", "status"),
    [
        (records.fiat, "deposits", FIAT, "status", "Expired"),
        (records.card, "sales", CARD, "status", "Refunded"),
        (records.convert, "", CONVERT, "orderStatus", "FAIL"),
        (records.p2p, "", P2P, "orderStatus", "CANCELLED_BY_SYSTEM"),
        (records.earn, "locked subscriptions", EARN, "status", "FAILED"),
    ],
)
def test_what_did_not_happen_changes_nothing(
    reader: Reader, scope: str, record: dict[str, Any], field: str, status: str
) -> None:
    assert reader(record | {field: status}, scope, PAIRS) is None


@pytest.mark.parametrize(
    ("value", "why"),
    [
        (None, "is missing"),
        ("", "is missing"),
        (True, "is missing"),
        ("abc", "is not a number: abc"),
        ("NaN", "is not a usable number"),
        ("Infinity", "is not a usable number"),
        ("100000000000000000000", "is not a usable number"),
        ("0.0000000000000000001", "has more than 18 decimals"),
        ("-1", "is negative"),
    ],
)
def test_an_amount_that_makes_no_sense(value: object, why: str) -> None:
    with pytest.raises(NotUnderstood, match=why):
        records.deposit(DEPOSIT | {"amount": value}, "", PAIRS)


def test_amounts_are_read_exactly() -> None:
    exact = "12345678901234567890.123456789012345678"
    assert str(number({"a": exact}, "a")) == exact
    assert number({"a": 5}, "a") == 5
    assert plain(Decimal("1E-8")) == "0.00000001"
    assert plain(Decimal("100")) == "100"
    assert plain(Decimal("0.500")) == "0.5"


def test_times() -> None:
    assert moment({"t": AT}, "t") == WHEN
    assert moment({"t": "2023-11-14 22:13:20"}, "t") == WHEN
    for wrong in (None, 0, -1, True, "", "yesterday", "2023-11-14"):
        with pytest.raises(NotUnderstood, match="is not a time"):
            moment({"t": wrong}, "t")


def test_an_entry_can_be_compared() -> None:
    assert Entry("BTC", Decimal(1), "spot", "received") == Entry(
        "BTC", Decimal("1.0"), "spot", "received"
    )
