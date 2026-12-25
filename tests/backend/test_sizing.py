"""Position sizes and limits: the example in the plan, every rule once, and many made-up cases."""

import json
from collections.abc import Mapping
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import pytest
from hypothesis import event, example, given, settings
from hypothesis import strategies as st

from app.portfolio.records import NotUnderstood
from app.risk.limits import LIMIT_NAMES, Limits
from app.risk.rules import PairRules, read_rules, rules_to_keep
from app.risk.sizing import (
    Account,
    Budget,
    Check,
    Decision,
    Left,
    Quote,
    needed_to_buy_back,
    size_close,
    size_long,
    size_short,
    to_buy_back,
)

D = Decimal
FEE = D("0.001")

# The example in section 6 of docs/proposal.md. These are no suggestions.
LIMITS = Limits(
    allocation_per_trade=D("0.2"),
    max_per_coin=D("0.25"),
    max_exposure=D("0.6"),
    risk_per_trade=D("0.01"),
    min_cash_reserve=D(1000),
    max_open_positions=5,
    max_daily_loss=D("0.03"),
    max_slippage=D("0.002"),
)
RULES = PairRules(
    symbol="SOLUSDT",
    coin="SOL",
    open=True,
    tick=D("0.01"),
    lowest_price=D("0.01"),
    highest_price=D(100_000),
    step=D("0.01"),
    smallest_quantity=D("0.01"),
    largest_quantity=D(90_000),
    smallest_value=D(5),
    largest_value=D(9_000_000),
    buy_range=(D("0.2"), D(5)),
    sell_range=(D("0.2"), D(5)),
    most_orders=200,
    most_stop_orders=5,
    most_pairs_of_orders=20,
    largest_holding=None,
    can_wait=True,
)
QUOTE = Quote(bid=D("99.99"), ask=D(100), age=D("0.5"), average=D(100))
ACCOUNT = Account(
    free=D(6000),
    equity=D(10_000),
    exposure=D(4000),
    in_coin=D(500),
    shorts=D(1500),
    shorts_in_coin=D(400),
    coins_owned=D(5),
    coins_free=D(0),
    other_positions=2,
    worst_loss=D(0),
    base_equity=D(10_000),
    daily_limit_hit=False,
)
BUDGET = Budget(D(2000), used=D(500))


def long(
    limits: Limits = LIMITS,
    rules: PairRules = RULES,
    quote: Quote = QUOTE,
    account: Account = ACCOUNT,
    budget: Budget | None = BUDGET,
    stop: str | None = "95",
    take: str | None = None,
) -> Decision:
    return size_long(
        limits,
        rules,
        quote,
        account,
        FEE,
        budget,
        None if stop is None else D(stop),
        None if take is None else D(take),
    )


def failed(decision: Decision) -> list[str]:
    return [check.rule for check in decision.checks if not check.ok]


def check_of(decision: Decision, rule: str) -> Check:
    return next(check for check in decision.checks if check.rule == rule)


# --- The example in the plan ---


def test_the_example_in_the_plan() -> None:
    decision = long()
    assert decision.approved
    assert (decision.quantity, decision.price, decision.stop_loss) == (
        D("11.96"),
        D("100.20"),
        D(95),
    )
    assert round(decision.cost, 2) == D("1199.59")
    assert decision.limiting_rule == "Allocation per trade"
    amounts = {check.rule: check.limit for check in decision.checks if check.unit == "usdt"}
    assert amounts["Allocation per trade"] == 1200
    assert amounts["Minimum cash reserve"] == 5000
    assert amounts["Maximum per coin"] == 2000
    assert amounts["Maximum exposure"] == 2000
    assert amounts["Budget of the strategy"] == 1500
    assert round(amounts["Risk per trade"] or 0) == 1796
    loss = check_of(decision, "Loss at the stop-loss")
    assert (round(loss.actual or D(0), 2), loss.limit) == (D("66.80"), D(100))
    assert decision.explanation == (
        "Opens a long: buys 11.96 SOL for at most 1,199.59 USDT. "
        "The size comes from your allocation per trade."
    )


@pytest.mark.parametrize(
    ("change", "rule", "amount"),
    [
        ({"account": {"free": 1300}}, "Allocation per trade", 260),
        ({"account": {"free": 1100}}, "Minimum cash reserve", 100),
        ({"account": {"in_coin": 2400}}, "Maximum per coin", 100),
        ({"account": {"exposure": 5850}}, "Maximum exposure", 150),
        ({"budget": Budget(D(2000), used=D(1800))}, "Budget of the strategy", 200),
        ({"rules": {"largest_quantity": D(3)}}, "Binance's largest order", "300.90"),
        ({"rules": {"largest_value": D(501)}}, "Binance's largest order", "501.501"),
        (
            {"rules": {"largest_holding": D(6)}},
            "The most of this coin that Binance allows",
            "100.3002",
        ),
    ],
)
def test_the_smallest_amount_decides(change: dict[str, Any], rule: str, amount: object) -> None:
    given_parts = _changed(change)
    decision = long(**given_parts)
    assert decision.approved, decision.explanation
    assert decision.limiting_rule == rule
    limit = check_of(decision, rule).limit
    assert limit is not None
    assert round(limit, 2) == round(D(str(amount)), 2)
    assert D(0) <= limit - decision.cost < D("1.01")


def test_a_far_stop_loss_makes_the_order_smaller() -> None:
    near, far = long(stop="99"), long(stop="50")
    assert near.limiting_rule == "Allocation per trade"
    assert far.limiting_rule == "Risk per trade"
    # 100 ÷ (100.3002 - 50 x 0.998 x 0.999) = 1.98
    assert far.quantity == D("1.98")


def test_without_a_stop_loss_the_risk_cannot_be_limited() -> None:
    decision = long(stop=None)
    assert decision.approved
    assert "Risk per trade" not in {check.rule for check in decision.checks}


def _changed(change: Mapping[str, Any], account: Account = ACCOUNT) -> dict[str, Any]:
    base: dict[str, Any] = {
        "limits": LIMITS,
        "rules": RULES,
        "quote": QUOTE,
        "account": account,
    }
    parts: dict[str, Any] = {}
    for name, value in change.items():
        if name in base:
            whole = {key: D(v) if type(v) in (int, str) else v for key, v in value.items()}
            counts = ("max_open_positions", "other_positions", "orders", "stop_orders")
            whole |= {key: int(whole[key]) for key in (*counts, "pairs_of_orders") if key in whole}
            parts[name] = replace(base[name], **whole)
        else:
            parts[name] = value
    return parts


# --- Every reason to reject one ---


# The same for a long and a short.
FOR_BOTH: list[tuple[dict[str, Any], str, str | None]] = [
    (
        {"rules": {"open": False}},
        "Open for trading on Binance",
        "Binance does not take orders for this pair at the moment.",
    ),
    (
        {"rules": {"unknown": ("T_PLUS_SELL",)}},
        "Only rules that the bot knows",
        "Binance has a rule for this pair that the bot does not know.",
    ),
    ({"quote": {"age": "5.1"}}, "Age of the price", "The price is too old."),
    # A clock that runs backwards is no reason to trust a price.
    ({"quote": {"age": "-1"}}, "Age of the price", "The price is too old."),
    (
        {"account": {"worst_loss": 300}},
        "Maximum daily loss",
        "The most that you want to lose in a day is reached.",
    ),
    (
        {"account": {"daily_limit_hit": True}},
        "Maximum daily loss",
        "The most that you want to lose in a day is reached.",
    ),
    (
        {"account": {"other_positions": 5}},
        "Maximum open positions",
        "There are as many different coins as you allow.",
    ),
    (
        {"rules": {"can_wait": False}},
        "Stop-loss and take-profit exist for this pair",
        "Binance has no stop-loss for this pair.",
    ),
    (
        {"budget": Budget(D(500), used=D(500))},
        "Budget of the strategy",
        "The budget of the strategy is used up.",
    ),
    (
        {"account": {"orders": 199}},
        "Open orders on Binance",
        "There are too many open orders for this pair.",
    ),
    (
        {"account": {"stop_orders": 5}},
        "Open stop-losses on Binance",
        "Binance allows no more stop-losses for this pair.",
    ),
    (
        {"account": {"pairs_of_orders": 20}},
        "Linked orders on Binance",
        "There are too many open orders for this pair.",
    ),
]


@pytest.mark.parametrize(
    ("change", "rule", "explanation"),
    [
        *FOR_BOTH,
        (
            {"stop": "99.99"},
            "Stop-loss below the price",
            "The stop-loss is not possible at this price.",
        ),
        ({"stop": "101"}, "Stop-loss below the price", None),
        ({"stop": "0.005", "rules": {"lowest_price": 1}}, "Stop-loss below the price", None),
        (
            {"take": "100"},
            "Take-profit above the price",
            "The take-profit is not possible at this price.",
        ),
        ({"take": "100001"}, "Take-profit above the price", None),
        (
            {"take": "500.01"},
            "Binance's highest price for a take-profit",
            "Binance does not accept a take-profit this far away.",
        ),
        (
            {"account": {"free": 0}},
            "Allocation per trade",
            "There is no free USDT to buy with.",
        ),
        (
            {"account": {"free": 999}},
            "Minimum cash reserve",
            "Only your cash reserve is left.",
        ),
        (
            {"account": {"in_coin": 2500}},
            "Maximum per coin",
            "You have as much of this coin as you allow.",
        ),
        (
            {"account": {"exposure": 7000}},
            "Maximum exposure",
            "As much is in coins as you allow.",
        ),
        (
            {"budget": Budget(D(504), used=D(500))},
            "Binance's smallest order",
            "Too small for Binance: worth 3.01 USDT, and the minimum is 5.00 USDT. "
            "The budget of the strategy leaves only 4.00 USDT.",
        ),
        (
            {"budget": Budget(D("506"), used=D(500)), "stop": "50"},
            "Large enough for its stop-loss",
            "Too small for its stop-loss: worth 2.00 USDT, and the minimum is 5.00 USDT. "
            "The budget of the strategy leaves only 6.00 USDT.",
        ),
        (
            {"budget": Budget(D("505.10"), used=D(500)), "stop": None},
            "Large enough to be sold again",
            None,
        ),
        (
            {"rules": {"largest_holding": 5}},
            "The most of this coin that Binance allows",
            "You own as much of this coin as Binance allows.",
        ),
        (
            {"quote": {"average": 15}},
            "Binance's highest price",
            "The price is too far above the average for Binance.",
        ),
    ],
)
def test_a_long_is_rejected(change: dict[str, Any], rule: str, explanation: str | None) -> None:
    decision = long(**_changed(change))
    assert not decision.approved
    assert rule in failed(decision)
    if explanation is not None:
        assert decision.explanation == explanation


def test_your_defaults_count_when_the_signal_has_none() -> None:
    limits = replace(LIMITS, default_stop_loss=D("0.05"), default_take_profit=D("0.1"))
    own = long(limits=limits, stop="90", take="120")
    assert (own.stop_loss, own.take_profit) == (D(90), D(120))
    default = long(limits=limits, stop=None)
    assert (default.stop_loss, default.take_profit) == (D(95), D(110))
    assert check_of(default, "Stop-loss below the price").note is not None
    # Mirrored for a short, and rounded towards the price: 99.99 x 1.05 and 99.99 x 0.9.
    default = short(limits=limits, stop=None)
    assert (default.stop_loss, default.take_profit) == (D("104.98"), D("90.00"))
    assert check_of(default, "Stop-loss above the price").note is not None
    # No price falls by 100 %.
    never = short(limits=replace(limits, default_take_profit=D(1)), stop=None)
    assert never.approved
    assert never.take_profit is None


def test_a_stop_loss_and_a_take_profit_fit_the_steps_of_the_price() -> None:
    decision = long(stop="95.001", take="120.009")
    assert (decision.stop_loss, decision.take_profit) == (D("95.01"), D("120.00"))
    decision = short(stop="105.009", take="80.001")
    assert (decision.stop_loss, decision.take_profit) == (D("105.00"), D("80.01"))


# --- Shorts ---


# It sells some of 60 coins that no strategy bought.
FOR_SHORTS = replace(ACCOUNT, coins_owned=D(60), coins_free=D(60), in_coin=D(6400))


def short(
    limits: Limits = LIMITS,
    rules: PairRules = RULES,
    quote: Quote = QUOTE,
    account: Account = FOR_SHORTS,
    budget: Budget | None = BUDGET,
    stop: str | None = "105",
    take: str | None = None,
) -> Decision:
    return size_short(
        limits,
        rules,
        quote,
        account,
        FEE,
        budget,
        None if stop is None else D(stop),
        None if take is None else D(take),
    )


def test_the_example_of_a_short_in_the_plan() -> None:
    decision = short()
    assert decision.approved
    # 20 % of 60 coins, for at most 0.2 % less than what somebody pays now.
    assert (decision.quantity, decision.price, decision.stop_loss) == (D(12), D("99.80"), D(105))
    assert decision.limiting_rule == "Allocation per trade"
    amounts = {check.rule: check.limit for check in decision.checks if check.unit == "usdt"}
    assert amounts["Allocation per trade"] == D("1199.88")
    # Only the other shorts count here, because the coins that it sells counted before.
    assert amounts["Maximum per coin"] == 2100
    assert amounts["Maximum exposure"] == 4500
    assert amounts["Budget of the strategy"] == 1500
    assert round(amounts["Risk per trade"] or 0) == 1781
    assert round(amounts["USDT to buy it back"] or 0) == 89018
    loss = check_of(decision, "Loss at the stop-loss")
    assert (round(loss.actual or D(0), 2), loss.limit) == (D("67.38"), D(100))
    # 12.02 coins, so that 12 arrive after the fee, at 105 and 0.2 % more.
    back = check_of(decision, "Enough USDT to buy it back")
    assert back.actual == D("12.02") * 105 * D("1.002") == D("1264.6242")
    assert back.limit == 6000 + 12 * D("99.80") * D("0.999") - 1000
    assert decision.explanation == (
        "Opens a short: sells 12 SOL for at least 1,197.60 USDT before the fee. "
        "The size comes from your allocation per trade."
    )


@pytest.mark.parametrize(
    ("change", "rule", "amount"),
    [
        ({"account": {"coins_free": 10}}, "Allocation per trade", "199.98"),
        ({"account": {"shorts_in_coin": 2400}}, "Maximum per coin", 100),
        ({"account": {"shorts": 5850}}, "Maximum exposure", 150),
        ({"budget": Budget(D(2000), used=D(1800))}, "Budget of the strategy", 200),
        # 10 USDT without one step at the worst price, for 5.615... of loss for each coin.
        ({"account": {"free": 1010}}, "USDT to buy it back", "159.34"),
        ({"stop": "150"}, "Risk per trade", "197.02"),
        ({"rules": {"largest_quantity": D(3)}}, "Binance's largest order", "298.67"),
        # Buying back at 105 is worth more than the sale.
        ({"rules": {"largest_value": D(525)}}, "Binance's largest order", "498.45"),
    ],
)
def test_the_smallest_amount_decides_for_a_short(
    change: dict[str, Any], rule: str, amount: object
) -> None:
    decision = short(**_changed(change, FOR_SHORTS))
    assert decision.approved, decision.explanation
    assert decision.limiting_rule == rule
    limit = check_of(decision, rule).limit
    assert limit is not None
    assert round(limit, 2) == round(D(str(amount)), 2)
    assert D(0) <= limit - decision.quantity * QUOTE.bid < D("1.01")


@pytest.mark.parametrize(
    ("change", "rule", "explanation"),
    [
        *FOR_BOTH,
        (
            {"account": {"coins_free": 0}},
            "Coins for a short",
            "A short sells coins that you have, and there are none left that no long bought.",
        ),
        # More are protected than there are.
        ({"account": {"coins_free": -1}}, "Coins for a short", None),
        (
            {"stop": None},
            "A short has a stop-loss",
            "A short needs a stop-loss: from the strategy, or your default on the Risk "
            "management page.",
        ),
        (
            {"stop": "100"},
            "Stop-loss above the price",
            "The stop-loss is not possible at this price.",
        ),
        ({"stop": "95"}, "Stop-loss above the price", None),
        ({"stop": "100001"}, "Stop-loss above the price", None),
        (
            {"take": "99.99"},
            "Take-profit below the price",
            "The take-profit is not possible at this price.",
        ),
        ({"take": "0.005", "rules": {"lowest_price": 1}}, "Take-profit below the price", None),
        (
            {"take": "19.99"},
            "Binance's lowest price for a take-profit",
            "Binance does not accept a take-profit this far away.",
        ),
        (
            {"account": {"free": 1000}},
            "USDT to buy it back",
            "There is too little free USDT to buy it back at its stop-loss.",
        ),
        (
            {"account": {"shorts_in_coin": 2500}},
            "Maximum per coin",
            "The open shorts of this coin are worth as much as you allow.",
        ),
        (
            {"account": {"shorts": 6000}},
            "Maximum exposure",
            "All open shorts together are worth as much as you allow.",
        ),
        (
            {"account": {"coins_free": "0.2"}},
            "Binance's smallest order",
            "Too small for Binance: worth 3.99 USDT, and the minimum is 5.00 USDT. "
            "Your allocation per trade leaves only 4.00 USDT.",
        ),
        # A take-profit is an order too, and it is worth less than the sale.
        (
            {"budget": Budget(D(510), used=D(500)), "take": "40"},
            "Large enough to be bought back",
            "Too small to be bought back: worth 4.40 USDT, and the minimum is 5.00 USDT. "
            "The budget of the strategy leaves only 10.00 USDT.",
        ),
        # The coins that it buys back count twice there: in the stop-loss and in the take-profit.
        (
            {"rules": {"largest_holding": 72}, "take": "90"},
            "The most of this coin that Binance allows",
            "You own as much of this coin as Binance allows.",
        ),
        (
            {"quote": {"average": 500}},
            "Binance's lowest price",
            "The price is too far below the average for Binance.",
        ),
    ],
)
def test_a_short_is_rejected(change: dict[str, Any], rule: str, explanation: str | None) -> None:
    decision = short(**_changed(change, FOR_SHORTS))
    assert not decision.approved
    assert rule in failed(decision)
    if explanation is not None:
        assert decision.explanation == explanation


def test_the_most_that_binance_allows_is_enough_with_a_stop_loss_alone() -> None:
    rules = replace(RULES, largest_holding=D(72))
    assert short(rules=rules).approved


# --- Closing ---


def close(
    side: Literal["long", "short"] = "long",
    quantity: str | None = "2",
    fraction: str = "1",
    free: str = "10000",
    limits: Limits = LIMITS,
    rules: PairRules = RULES,
    quote: Quote = QUOTE,
) -> Decision:
    left = None if quantity is None else Left(side, D(quantity))
    return size_close(limits, rules, quote, left, D(fraction), FEE, D(free))


@pytest.mark.parametrize(
    ("asks", "quantity"),
    [
        ({"quantity": "2"}, "2"),
        # What does not fit into a step is left.
        ({"quantity": "1.005"}, "1"),
        ({"quantity": "3", "fraction": "0.335"}, "1"),
        ({"quantity": "3", "rules": replace(RULES, largest_quantity=D(2))}, "2"),
        ({"quantity": "3", "rules": replace(RULES, largest_value=D(100))}, "1"),
        # Nothing is opened with a rule that the bot does not know, but it can still get out.
        ({"rules": replace(RULES, unknown=("T_PLUS_SELL",))}, "2"),
        # It is the long's own coins, whatever you protect of yours.
        ({"limits": replace(LIMITS, protected={"SOL": D(50)})}, "2"),
    ],
)
def test_closing_a_long_sells_its_coins(asks: dict[str, Any], quantity: str) -> None:
    decision = close(**asks)
    assert decision.approved, decision.explanation
    assert decision.quantity == D(quantity)
    # At most 0.2 % below what somebody pays now.
    assert decision.price == D("99.80")


@pytest.mark.parametrize(
    ("asks", "quantity"),
    [
        # So many that 2 arrive after the fee.
        ({"quantity": "2"}, "2.01"),
        ({"quantity": "3", "fraction": "0.5"}, "1.51"),
        ({"quantity": "3", "rules": replace(RULES, largest_quantity=D(2))}, "2"),
        # As far as the USDT goes. The rest stays open.
        ({"quantity": "3", "free": "150"}, "1.49"),
        # The price has fallen, so it is worth less than Binance's smallest order. The coins that
        # it buys too many are yours.
        ({"quantity": "0.02"}, "0.05"),
    ],
)
def test_closing_a_short_buys_the_coins_back(asks: dict[str, Any], quantity: str) -> None:
    decision = close("short", **asks)
    assert decision.approved, decision.explanation
    assert decision.quantity == D(quantity)
    # At most 0.2 % above what somebody asks for now.
    assert decision.price == D("100.20")


def test_what_closing_says() -> None:
    assert close().explanation == "Sells 2 SOL of a long for at least 199.60 USDT before the fee."
    assert close("short").explanation == ("Buys back 2.01 SOL of a short for at most 201.40 USDT.")


@pytest.mark.parametrize(
    ("asks", "explanation"),
    [
        ({"quantity": None}, "What it wanted to close is closed already."),
        (
            {"fraction": "0.02"},
            "Too small for Binance: worth 3.99 USDT, and the minimum is 5.00 USDT. "
            "The size comes from the signal.",
        ),
        (
            {"side": "short", "fraction": "0.01"},
            "Too small for Binance: worth 3.01 USDT, and the minimum is 5.00 USDT. "
            "The size comes from the signal.",
        ),
        (
            {"side": "short", "free": "4"},
            "Too small for Binance: worth 3.01 USDT, and the minimum is 5.00 USDT. "
            "The size comes from the free USDT for buying it back.",
        ),
        ({"side": "short", "free": "-1"}, None),
        ({"quote": replace(QUOTE, age=D(6))}, "The price is too old."),
        (
            {"rules": replace(RULES, open=False)},
            "Binance does not take orders for this pair at the moment.",
        ),
    ],
)
def test_closing_is_rejected(asks: dict[str, Any], explanation: str | None) -> None:
    decision = close(**asks)
    assert not decision.approved
    if explanation is not None:
        assert decision.explanation == explanation


# --- Limits ---


def test_a_strategy_can_only_tighten() -> None:
    own = {
        "allocation_per_trade": "0.1",
        "max_per_coin": "0.9",
        "min_cash_reserve": "500",
        "max_open_positions": 3,
        "max_slippage": "0.001",
    }
    tight = LIMITS.tightened(own)
    assert tight == replace(
        LIMITS, allocation_per_trade=D("0.1"), max_open_positions=3, max_slippage=D("0.001")
    )
    assert LIMITS.tightened({"min_cash_reserve": "2000"}).min_cash_reserve == 2000


@pytest.mark.parametrize(
    ("change", "looser"),
    [
        ({}, False),
        ({"max_per_coin": D("0.2")}, False),
        ({"max_per_coin": D("0.26")}, True),
        ({"min_cash_reserve": D(999)}, True),
        ({"min_cash_reserve": D(1001)}, False),
        ({"max_open_positions": 6}, True),
        ({"max_per_coin": D("0.1"), "max_slippage": D("0.1")}, True),
        ({"default_stop_loss": D("0.05")}, True),
        ({"default_stop_loss": None}, True),
        ({"default_stop_loss": D("0.03")}, False),
        ({"default_take_profit": D("0.5")}, False),
        ({"protected": {"BTC": D(1)}}, True),
        ({"protected": {"BTC": D(3), "ETH": D(1)}}, False),
        ({"protected": {}}, True),
    ],
)
def test_what_counts_as_looser(change: dict[str, Any], looser: bool) -> None:
    before = replace(LIMITS, default_stop_loss=D("0.04"), protected={"BTC": D(2)})
    assert replace(before, **change).allows_more_than(before) is looser


# --- Binance's rules ---


BTC: dict[str, Any] = {
    "symbol": "BTCUSDT",
    "status": "TRADING",
    "orderTypes": ["LIMIT", "LIMIT_MAKER", "MARKET", "STOP_LOSS", "STOP_LOSS_LIMIT"],
    "ocoAllowed": True,
    "isSpotTradingAllowed": True,
    "filters": [
        {
            "filterType": "PRICE_FILTER",
            "minPrice": "0.01000000",
            "maxPrice": "1000000.00000000",
            "tickSize": "0.01000000",
        },
        {
            "filterType": "LOT_SIZE",
            "minQty": "0.00001000",
            "maxQty": "9000.00000000",
            "stepSize": "0.00001000",
        },
        {"filterType": "ICEBERG_PARTS", "limit": 100},
        {
            "filterType": "MARKET_LOT_SIZE",
            "minQty": "0.00000000",
            "maxQty": "287.23584920",
            "stepSize": "0.00000000",
        },
        {
            "filterType": "PERCENT_PRICE_BY_SIDE",
            "bidMultiplierUp": "1.2",
            "bidMultiplierDown": "0.5",
            "askMultiplierUp": "2",
            "askMultiplierDown": "0.8",
            "avgPriceMins": 5,
        },
        {
            "filterType": "NOTIONAL",
            "minNotional": "5.00000000",
            "applyMinToMarket": True,
            "maxNotional": "9000000.00000000",
            "applyMaxToMarket": False,
            "avgPriceMins": 5,
        },
        {"filterType": "MAX_NUM_ORDERS", "maxNumOrders": 200},
        {"filterType": "MAX_NUM_ORDER_LISTS", "maxNumOrderLists": 20},
        {"filterType": "MAX_NUM_ALGO_ORDERS", "maxNumAlgoOrders": 5},
    ],
}


def btc(**change: Any) -> dict[str, Any]:
    kept = rules_to_keep(BTC | change)
    # It goes through the database as JSON.
    stored: dict[str, Any] = json.loads(json.dumps(kept))
    return stored


def test_the_rules_of_a_pair_as_binance_sends_them() -> None:
    assert read_rules("BTCUSDT", "BTC", "TRADING", btc()) == PairRules(
        symbol="BTCUSDT",
        coin="BTC",
        open=True,
        tick=D("0.01"),
        lowest_price=D("0.01"),
        highest_price=D(1_000_000),
        step=D("0.00001"),
        smallest_quantity=D("0.00001"),
        # A stop-loss has to fit into one order at the market price.
        largest_quantity=D("287.23584920"),
        smallest_value=D(5),
        largest_value=D(9_000_000),
        buy_range=(D("0.5"), D("1.2")),
        sell_range=(D("0.8"), D(2)),
        most_orders=200,
        most_stop_orders=5,
        most_pairs_of_orders=20,
        largest_holding=None,
        can_wait=True,
    )


def test_pairs_that_are_closed_or_have_other_rules() -> None:
    def rules(status: str = "TRADING", **change: Any) -> PairRules:
        return read_rules("BTCUSDT", "BTC", status, btc(**change))

    assert not rules(status="BREAK").open
    assert not rules(isSpotTradingAllowed=False).open
    assert not rules(orderTypes=["LIMIT", "LIMIT_MAKER"]).can_wait
    assert not rules(ocoAllowed=False).can_wait
    new_rule = {"filterType": "T_PLUS_SELL", "endTime": 1}
    assert rules(filters=[*BTC["filters"], new_rule]).unknown == ("T_PLUS_SELL",)


@pytest.mark.parametrize("missing", ["PRICE_FILTER", "LOT_SIZE", "NOTIONAL"])
def test_a_pair_without_a_rule_that_it_needs(missing: str) -> None:
    filters = [rule for rule in BTC["filters"] if rule["filterType"] != missing]
    with pytest.raises(NotUnderstood):
        read_rules("BTCUSDT", "BTC", "TRADING", btc(filters=filters))


def test_rounding_never_gives_more_than_was_asked_for() -> None:
    assert RULES.round_down(D("1.0099999")) == 1
    assert RULES.round_down(D("0.009")) == 0
    assert (RULES.price_down(D("99.999")), RULES.price_up(D("99.991"))) == (D("99.99"), D(100))
    no_steps = replace(RULES, step=D(0), tick=D(0))
    assert no_steps.round_down(D("1.0099999")) == D("1.0099999")
    assert no_steps.price_up(D("1.0099999")) == D("1.0099999")


# --- Many made-up cases ---


def amounts(least: str, most: str, places: int = 8) -> st.SearchStrategy[Decimal]:
    return st.decimals(D(least), D(most), places=places)


steps = st.sampled_from([D(10) ** -power for power in range(-1, 9)])


@st.composite
def cases(draw: st.DrawFn, side: Literal["long", "short"]) -> dict[str, Any]:
    """Close to every limit, mostly just below it and sometimes above."""

    def part(whole: Decimal, least: str = "0", most: str = "1.02") -> Decimal:
        return round(whole * draw(amounts(least, most, 4)), 8)

    bid = draw(amounts("0.00001", "150000"))
    tick = draw(st.sampled_from([D(10) ** -power for power in range(2, 9)]))
    bid = max(bid // tick * tick, tick)
    ask = bid + min(tick * draw(st.integers(1, 200)), max(tick, bid / 50 // tick * tick))
    # One step is worth between a hundredth of a cent and ten dollars.
    step = D(10) ** (-ask.adjusted() + draw(st.integers(-4, 1)))

    free = draw(amounts("20", "1000000", 2))
    exposure = part(free, most="2")
    in_coin = part(exposure, most="1")
    # What was sold short is counted in both.
    shorts_in_coin = part(in_coin, most="1")
    shorts = min(shorts_in_coin + part(exposure, most="0.5"), exposure)
    equity = free + exposure + part(free, most="0.1")
    # What the limits are compared with.
    coin, everything = (in_coin, exposure) if side == "long" else (shorts_in_coin, shorts)
    most_positions = draw(st.integers(1, 10))
    base_equity = part(equity, "0.5", "2")
    daily = draw(amounts("0.001", "0.2", 4))
    limits = Limits(
        allocation_per_trade=draw(amounts("0.01", "1", 4)),
        max_per_coin=min(coin / equity + part(D(1), "-0.001", "0.5"), D(1)),
        max_exposure=min(everything / equity + part(D(1), "-0.001", "0.5"), D(1)),
        risk_per_trade=draw(amounts("0.001", "0.05", 4)),
        min_cash_reserve=part(free),
        max_open_positions=most_positions,
        max_daily_loss=daily,
        max_slippage=draw(amounts("0.0001", "0.05", 4)),
        default_stop_loss=draw(st.none() | amounts("0.001", "0.5", 3)),
    )
    rules = replace(
        RULES,
        tick=tick,
        step=step,
        smallest_quantity=step,
        smallest_value=draw(st.sampled_from([D(1), D(5), D(10)])),
        lowest_price=tick,
        highest_price=D(10_000_000),
        largest_quantity=max(step, part(equity / ask, "0.01", "5") // step * step),
    )
    # Often none at all, and otherwise up to a little too many.
    full = draw(st.integers(0, 19)) == 0
    account = Account(
        free=free,
        equity=equity,
        exposure=exposure,
        in_coin=in_coin,
        shorts=shorts,
        shorts_in_coin=shorts_in_coin,
        coins_owned=in_coin / bid,
        # Often a lot, so that something else decides.
        coins_free=part(equity / bid, "-0.01", "3"),
        other_positions=most_positions if full else draw(st.integers(0, most_positions - 1)),
        worst_loss=draw(st.just(D(0)) | st.just(part(base_equity * daily))),
        base_equity=base_equity,
        daily_limit_hit=False,
    )
    budget = None
    if draw(st.booleans()):
        amount = part(equity, "0.01")
        budget = Budget(amount, used=part(amount))
    too_high = draw(st.integers(0, 9)) == 0
    share = draw(amounts("0.99", "1.005", 4) if too_high else amounts("0.5", "0.99", 4))
    away = bid * share if side == "long" else ask * (2 - share)
    stop = draw(st.sampled_from([None, away, away]))
    return {
        "limits": limits,
        "rules": rules,
        "quote": Quote(bid, ask, D(1), bid),
        "account": account,
        "fee": draw(amounts("0", "0.005", 4)),
        "budget": budget,
        "stop_loss": stop,
        "take_profit": None,
    }


@settings(max_examples=4000, deadline=None)
@given(cases("long"))
@example(
    {
        "limits": LIMITS,
        "rules": RULES,
        "quote": QUOTE,
        "account": ACCOUNT,
        "fee": FEE,
        "budget": BUDGET,
        "stop_loss": D(95),
        "take_profit": None,
    }
)
def test_no_long_ever_breaks_a_limit(case: dict[str, Any]) -> None:
    """Worked out again here from the definitions, for the worst price that can happen."""
    decision = size_long(**case)
    event("approved" if decision.approved else f"rejected: {failed(decision)[0]}")
    if not decision.approved:
        assert decision.explanation
        return
    limits, rules, quote, account = case["limits"], case["rules"], case["quote"], case["account"]
    fee, budget = case["fee"], case["budget"]
    quantity, price, stop = decision.quantity, decision.price, decision.stop_loss
    assert quantity > 0
    assert quote.ask <= price <= quote.ask * (1 + limits.max_slippage)
    assert price % rules.tick == 0
    assert quantity % rules.step == 0
    assert rules.smallest_value <= quantity * price
    assert quantity <= rules.largest_quantity
    cost = quantity * price * (1 + fee)
    assert cost <= account.free * limits.allocation_per_trade
    assert account.free - cost >= limits.min_cash_reserve
    assert account.in_coin + cost <= account.equity * limits.max_per_coin
    assert account.exposure + cost <= account.equity * limits.max_exposure
    assert account.other_positions + 1 <= limits.max_open_positions
    assert account.worst_loss < account.base_equity * limits.max_daily_loss
    if budget is not None:
        assert budget.used + cost <= budget.amount
    sellable = quantity * (1 - fee) // rules.step * rules.step
    if stop is None:
        assert limits.default_stop_loss is None
        assert sellable * quote.bid >= rules.smallest_value
    else:
        assert stop < quote.bid
        assert sellable * stop >= rules.smallest_value
        back = quantity * stop * (1 - limits.max_slippage) * (1 - fee)
        assert cost - back <= account.equity * limits.risk_per_trade
    # And it is not smaller than it has to be: one step more would break a limit.
    more = replace(rules, smallest_value=D(0))
    assert not _fits(quantity + rules.step, case, more, price, stop)


def _fits(
    quantity: Decimal,
    case: dict[str, Any],
    rules: PairRules,
    price: Decimal,
    stop: Decimal | None,
) -> bool:
    limits, account, budget = case["limits"], case["account"], case["budget"]
    cost = quantity * price * (1 + case["fee"])
    lost = (
        D(0)
        if stop is None
        else cost - quantity * stop * (1 - limits.max_slippage) * (1 - case["fee"])
    )
    return bool(
        cost <= account.free * limits.allocation_per_trade
        and cost <= account.free - limits.min_cash_reserve
        and account.in_coin + cost <= account.equity * limits.max_per_coin
        and account.exposure + cost <= account.equity * limits.max_exposure
        and (budget is None or budget.used + cost <= budget.amount)
        and lost <= account.equity * limits.risk_per_trade
        and quantity <= rules.largest_quantity
        and quantity * price <= rules.largest_value
    )


@settings(max_examples=4000, deadline=None)
@given(cases("short"))
@example(
    {
        "limits": LIMITS,
        "rules": RULES,
        "quote": QUOTE,
        "account": FOR_SHORTS,
        "fee": FEE,
        "budget": BUDGET,
        "stop_loss": D(105),
        "take_profit": None,
    }
)
def test_no_short_ever_breaks_a_limit(case: dict[str, Any]) -> None:
    """The same for a short, and that it can always be bought back."""
    decision = size_short(**case)
    event("approved" if decision.approved else f"rejected: {failed(decision)[0]}")
    if not decision.approved:
        assert decision.explanation
        return
    limits, rules, quote, account = case["limits"], case["rules"], case["quote"], case["account"]
    fee, budget = case["fee"], case["budget"]
    quantity, price, stop = decision.quantity, decision.price, decision.stop_loss
    assert quantity > 0
    assert stop is not None
    assert stop > quote.ask
    assert quote.bid * (1 - limits.max_slippage) <= price <= quote.bid
    assert (price % rules.tick, quantity % rules.step) == (0, 0)
    assert rules.smallest_value <= quantity * price
    # Never a coin of a long, or one that you protect.
    assert quantity <= account.coins_free * limits.allocation_per_trade
    worth = quantity * quote.bid
    assert account.shorts_in_coin + worth <= account.equity * limits.max_per_coin
    assert account.shorts + worth <= account.equity * limits.max_exposure
    assert account.other_positions + 1 <= limits.max_open_positions
    assert account.worst_loss < account.base_equity * limits.max_daily_loss
    if budget is not None:
        assert budget.used + worth <= budget.amount
    # At the worst prices for both orders, all of it can be bought back, and your cash reserve is
    # still there.
    bought_back = to_buy_back(rules, quantity, fee)
    assert bought_back % rules.step == 0
    assert bought_back <= rules.largest_quantity
    arrives = bought_back * (1 - fee)
    assert quantity <= arrives <= quantity + rules.step
    received = quantity * price * (1 - fee)
    paid = bought_back * stop * (1 + limits.max_slippage)
    assert paid == needed_to_buy_back(limits, rules, quantity, stop, fee)
    assert account.free + received - paid >= limits.min_cash_reserve
    # What arrives too much is yours, so it is no loss.
    lost = paid * quantity / arrives - received
    assert lost <= account.equity * limits.risk_per_trade + D("1e-15")


@settings(max_examples=2000, deadline=None)
@given(
    side=st.sampled_from(["long", "short"]),
    coins=amounts("0.0001", "50", 5),
    fraction=st.just(D(1)) | amounts("0.01", "1", 2),
    step=steps,
    fee=amounts("0", "0.005", 4),
    free=st.just(D(100_000)) | amounts("0", "6000", 2),
)
def test_closing_never_trades_more_than_it_has_to(
    side: Literal["long", "short"],
    coins: Decimal,
    fraction: Decimal,
    step: Decimal,
    fee: Decimal,
    free: Decimal,
) -> None:
    rules = replace(RULES, step=step, smallest_quantity=step)
    decision = size_close(LIMITS, rules, QUOTE, Left(side, coins), fraction, fee, free)
    if not decision.approved:
        assert failed(decision) == ["Binance's smallest order"]
        # All of a short can be bought back, however little it is, if there is USDT for it.
        assert side == "long" or fraction < 1 or free < 1100
        return
    quantity, price = decision.quantity, decision.price
    assert quantity % step == 0
    assert quantity * price >= rules.smallest_value
    if side == "long":
        assert coins * fraction - step < quantity <= coins * fraction
        return
    assert quantity * price <= free
    wanted = coins * fraction
    if quantity * price > free - step * price:
        return
    assert quantity * (1 - fee) >= wanted
    smallest = rules.smallest_value / price + step
    assert quantity <= max(wanted / (1 - fee) + step, smallest)


def test_the_formulas_are_the_ones_in_the_plan() -> None:
    plan = (Path(__file__).parents[2] / "docs" / "proposal.md").read_text(encoding="utf-8")
    assert "The smallest amount is 1,200, which gives 11.96 coins" in plan
    assert "cost at most 1,199.59 and lose about 66.80" in plan
    assert "The smallest amount is 1,199.88, which gives 12 coins" in plan
    assert "bring at least 1,197.60 before the fee and lose about 67.38" in plan
    assert set(LIMIT_NAMES) < set(Limits.__dataclass_fields__)
