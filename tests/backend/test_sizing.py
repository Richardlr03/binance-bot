"""Position sizes and limits: the example in the plan, every rule once, and many made-up cases."""

import json
from collections.abc import Mapping
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any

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
    Closing,
    Decision,
    Quote,
    size_buy,
    size_sale,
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
    coins_owned=D(5),
    other_positions=2,
    worst_loss=D(0),
    base_equity=D(10_000),
    daily_limit_hit=False,
    not_bought=D(0),
)
BUDGET = Budget(D(2000), used=D(500))


def buy(
    limits: Limits = LIMITS,
    rules: PairRules = RULES,
    quote: Quote = QUOTE,
    account: Account = ACCOUNT,
    budget: Budget | None = BUDGET,
    stop: str | None = "95",
    take: str | None = None,
) -> Decision:
    return size_buy(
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
    decision = buy()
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
        "Buys 11.96 SOL for at most 1,199.59 USDT. The size comes from your allocation per trade."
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
    decision = buy(**given_parts)
    assert decision.approved, decision.explanation
    assert decision.limiting_rule == rule
    limit = check_of(decision, rule).limit
    assert limit is not None
    assert round(limit, 2) == round(D(str(amount)), 2)
    assert D(0) <= limit - decision.cost < D("1.01")


def test_a_far_stop_loss_makes_the_order_smaller() -> None:
    near, far = buy(stop="99"), buy(stop="50")
    assert near.limiting_rule == "Allocation per trade"
    assert far.limiting_rule == "Risk per trade"
    # 100 ÷ (100.3002 - 50 x 0.998 x 0.999) = 1.98
    assert far.quantity == D("1.98")


def test_without_a_stop_loss_the_risk_cannot_be_limited() -> None:
    decision = buy(stop=None)
    assert decision.approved
    assert "Risk per trade" not in {check.rule for check in decision.checks}


def _changed(change: Mapping[str, Any]) -> dict[str, Any]:
    base: dict[str, Any] = {
        "limits": LIMITS,
        "rules": RULES,
        "quote": QUOTE,
        "account": ACCOUNT,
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


# --- Every reason to reject a buy ---


@pytest.mark.parametrize(
    ("change", "rule", "explanation"),
    [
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
            {"limits": {"protected": {"SOL": D(1)}}},
            "Protected amount is there",
            "You own less of this coin than you protect.",
        ),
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
            "Take-profit within Binance's range",
            "Binance does not accept a take-profit this far away.",
        ),
        (
            {"rules": {"can_wait": False}},
            "Stop-loss and take-profit exist for this pair",
            "Binance has no stop-loss for this pair.",
        ),
        (
            {"account": {"free": 0}},
            "Allocation per trade",
            "There is no free balance to buy with.",
        ),
        (
            {"account": {"free": 999}},
            "Minimum cash reserve",
            "Only your cash reserve is left.",
        ),
        (
            {"account": {"in_coin": 2500}},
            "Maximum per coin",
            "You own as much of this coin as you allow.",
        ),
        (
            {"account": {"exposure": 7000}},
            "Maximum exposure",
            "As much is in coins as you allow.",
        ),
        (
            {"budget": Budget(D(500), used=D(500))},
            "Budget of the strategy",
            "The budget of the strategy is used up.",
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
            "Price within Binance's range",
            "The price is too far from the average for Binance.",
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
    ],
)
def test_a_buy_is_rejected(change: dict[str, Any], rule: str, explanation: str | None) -> None:
    decision = buy(**_changed(change))
    assert not decision.approved
    assert rule in failed(decision)
    if explanation is not None:
        assert decision.explanation == explanation


def test_your_defaults_count_when_the_signal_has_none() -> None:
    limits = replace(LIMITS, default_stop_loss=D("0.05"), default_take_profit=D("0.1"))
    own = buy(limits=limits, stop="90", take="120")
    assert (own.stop_loss, own.take_profit) == (D(90), D(120))
    default = buy(limits=limits, stop=None)
    assert (default.stop_loss, default.take_profit) == (D(95), D(110))
    assert check_of(default, "Stop-loss below the price").note is not None


def test_a_stop_loss_and_a_take_profit_fit_the_steps_of_the_price() -> None:
    decision = buy(stop="95.001", take="120.009")
    assert (decision.stop_loss, decision.take_profit) == (D("95.01"), D("120.00"))


# --- Selling ---


OWN = (Closing(7, D("1.005")), Closing(8, D(2)), Closing(9, D(3)))


def sell(
    wanted: list[int] | None = None,
    fraction: str | None = None,
    owned: str = "10",
    free: str = "0",
    limits: Limits = LIMITS,
    rules: PairRules = RULES,
    own: tuple[Closing, ...] = OWN,
    quote: Quote = QUOTE,
) -> Decision:
    return size_sale(
        limits,
        rules,
        quote,
        own,
        wanted,
        None if fraction is None else D(fraction),
        owned=D(owned),
        not_bought_free=D(free),
    )


@pytest.mark.parametrize(
    ("asks", "quantity", "closes"),
    [
        ({"wanted": [8]}, "2", {8: "2"}),
        # What does not fit into a step stays with the last buy.
        ({"wanted": [7]}, "1", {7: "1"}),
        ({"wanted": [9, 7]}, "4", {7: "1.005", 9: "2.995"}),
        # One that has closed already is left out, and nothing is sold in its place.
        ({"wanted": [8, 99]}, "2", {8: "2"}),
        ({"fraction": "1"}, "6", {7: "1.005", 8: "2", 9: "2.995"}),
        ({"fraction": "0.5"}, "3", {7: "1.005", 8: "1.995"}),
        # Its own buys first, then the coins that no strategy bought.
        ({"fraction": "1", "free": "3"}, "9", {7: "1.005", 8: "2", 9: "3"}),
        ({"fraction": "0.1", "free": "3"}, "0.9", {7: "0.9"}),
        ({"fraction": "1", "free": "3", "own": ()}, "3", {}),
        ({"wanted": [9], "rules": replace(RULES, largest_quantity=D(2))}, "2", {9: "2"}),
        ({"wanted": [9], "rules": replace(RULES, largest_value=D(100))}, "1", {9: "1"}),
        # Nothing is bought with a rule that the bot does not know, but it can still get out.
        ({"wanted": [8], "rules": replace(RULES, unknown=("T_PLUS_SELL",))}, "2", {8: "2"}),
    ],
)
def test_what_a_sale_closes(asks: dict[str, Any], quantity: str, closes: dict[int, str]) -> None:
    decision = sell(**asks)
    assert decision.approved, decision.explanation
    assert decision.quantity == D(quantity)
    assert {close.buy: close.quantity for close in decision.closes} == {
        buy: D(amount) for buy, amount in closes.items()
    }
    # At most 0.2 % below what somebody pays now.
    assert decision.price == D("99.80")


def test_protected_coins_are_never_sold() -> None:
    limits = replace(LIMITS, protected={"SOL": D("7.5")})
    part = sell(fraction="1", free="4", limits=limits)
    assert (part.quantity, part.limiting_rule) == (D("2.5"), "Protected amount")
    assert check_of(part, "Protected amount").actual == D("7.5")
    chosen = sell(wanted=[9], limits=limits)
    assert chosen.quantity == D("2.5")
    nothing = sell(fraction="1", limits=replace(LIMITS, protected={"SOL": D(10)}))
    assert not nothing.approved


@pytest.mark.parametrize(
    ("asks", "explanation"),
    [
        ({"wanted": [98, 99]}, "What it wanted to sell is closed already."),
        ({"fraction": "1", "own": ()}, "There is nothing that it may sell."),
        (
            {"fraction": "0.005"},
            "Too small for Binance: worth 2.99 USDT, and the minimum is 5.00 USDT. "
            "The size comes from the signal.",
        ),
        ({"fraction": "1", "quote": replace(QUOTE, age=D(6))}, "The price is too old."),
        (
            {"fraction": "1", "rules": replace(RULES, open=False)},
            "Binance does not take orders for this pair at the moment.",
        ),
    ],
)
def test_a_sale_is_rejected(asks: dict[str, Any], explanation: str) -> None:
    decision = sell(**asks)
    assert not decision.approved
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
def cases(draw: st.DrawFn) -> dict[str, Any]:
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
    equity = free + exposure + part(free, most="0.1")
    most_positions = draw(st.integers(1, 10))
    base_equity = part(equity, "0.5", "2")
    daily = draw(amounts("0.001", "0.2", 4))
    limits = Limits(
        allocation_per_trade=draw(amounts("0.01", "1", 4)),
        max_per_coin=min(in_coin / equity + part(D(1), "-0.001", "0.5"), D(1)),
        max_exposure=min(exposure / equity + part(D(1), "-0.001", "0.5"), D(1)),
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
        coins_owned=in_coin / bid,
        other_positions=most_positions if full else draw(st.integers(0, most_positions - 1)),
        worst_loss=draw(st.just(D(0)) | st.just(part(base_equity * daily))),
        base_equity=base_equity,
        daily_limit_hit=False,
        not_bought=D(0),
    )
    budget = None
    if draw(st.booleans()):
        amount = part(equity, "0.01")
        budget = Budget(amount, used=part(amount))
    too_high = draw(st.integers(0, 9)) == 0
    share = draw(amounts("0.99", "1.005", 4) if too_high else amounts("0.5", "0.99", 4))
    stop = draw(st.sampled_from([None, bid * share, bid * share]))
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
@given(cases())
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
def test_no_buy_ever_breaks_a_limit(case: dict[str, Any]) -> None:
    """Worked out again here from the definitions, for the worst price that can happen."""
    decision = size_buy(**case)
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


@settings(max_examples=2000, deadline=None)
@given(
    own=st.lists(amounts("0.0001", "50", 5), max_size=6),
    others=amounts("0", "50", 5),
    unbought=amounts("0", "50", 5),
    protected=amounts("0", "60", 3),
    step=steps,
    fraction=st.none() | amounts("0.01", "1", 2),
    wanted=st.sets(st.integers(0, 8), min_size=1),
)
def test_no_sale_ever_touches_what_it_may_not(
    own: list[Decimal],
    others: Decimal,
    unbought: Decimal,
    protected: Decimal,
    step: Decimal,
    fraction: Decimal | None,
    wanted: set[int],
) -> None:
    buys = tuple(Closing(number, amount) for number, amount in enumerate(own))
    owned = sum(own, D(0)) + others + unbought
    decision = size_sale(
        replace(LIMITS, protected={"SOL": protected}),
        replace(RULES, step=step),
        QUOTE,
        buys,
        None if fraction is not None else sorted(wanted),
        fraction,
        owned=owned,
        not_bought_free=unbought,
    )
    if not decision.approved:
        assert failed(decision)
        return
    quantity = decision.quantity
    assert quantity % step == 0
    assert owned - quantity >= protected
    closed = {close.buy: close.quantity for close in decision.closes}
    assert all(0 < amount <= own[number] for number, amount in closed.items())
    if fraction is None:
        # Exactly the chosen ones, and never a coin of anybody else.
        assert set(closed) <= wanted
        assert sum(closed.values()) == quantity
    else:
        assert quantity <= sum(own, D(0)) + unbought
        assert quantity - sum(closed.values(), D(0)) <= unbought
        # The oldest first: only the last one can be closed in part.
        assert list(closed) == list(range(len(closed)))
        assert all(closed[number] == own[number] for number in list(closed)[:-1])


def test_the_formulas_are_the_ones_in_the_plan() -> None:
    plan = (Path(__file__).parents[2] / "docs" / "proposal.md").read_text(encoding="utf-8")
    assert "The smallest amount is 1,200, which gives 11.96 coins" in plan
    assert "cost at most 1,199.59 and lose about 66.80" in plan
    assert set(LIMIT_NAMES) < set(Limits.__dataclass_fields__)
