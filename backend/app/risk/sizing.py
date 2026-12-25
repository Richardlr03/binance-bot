"""How much an order may buy or sell. Every limit is checked, and every check is kept.

Nothing here asks Binance or the database, so thousands of made-up cases can test it. The formulas
are the ones in section 6 of docs/proposal.md.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from app.risk.limits import Limits
from app.risk.rules import PairRules

ZERO = Decimal(0)
ONE = Decimal(1)
# In seconds. A price can change a lot in the meantime.
OLDEST_PRICE = Decimal(5)

type Unit = Literal["usdt", "coins", "price", "count", "seconds"]


@dataclass(frozen=True)
class Quote:
    bid: Decimal
    ask: Decimal
    # In seconds.
    age: Decimal
    # Of the last minutes, which Binance measures its price range with.
    average: Decimal


@dataclass(frozen=True)
class Check:
    rule: str
    ok: bool
    unit: Unit | None = None
    # What is allowed, and what this order would do.
    limit: Decimal | None = None
    actual: Decimal | None = None
    note: str | None = None


@dataclass(frozen=True)
class Account:
    """What a buy is measured against. Orders without a result yet count as if they had filled."""

    # USDT that can be spent.
    free: Decimal
    # All USDT and the value of the coins that count.
    equity: Decimal
    # The value of all coins that count, with everything that open orders may still buy.
    exposure: Decimal
    # The same for the coin of this order.
    in_coin: Decimal
    # How many of this coin you own, with everything that open orders may still buy.
    coins_owned: Decimal
    # Different coins that are held, without the one of this order.
    other_positions: int
    # What was lost today at its worst, as a positive number, and the equity it is a share of.
    worst_loss: Decimal
    base_equity: Decimal
    # The general limit was reached today, so there are no more buys until tomorrow.
    daily_limit_hit: bool
    # Coins that no strategy bought.
    not_bought: Decimal
    # Open on Binance for this pair, by whomever.
    orders: int = 0
    stop_orders: int = 0
    pairs_of_orders: int = 0


@dataclass(frozen=True)
class Budget:
    amount: Decimal
    # What the open buys of the strategy cost, with those that have no result yet.
    used: Decimal


@dataclass(frozen=True)
class Closing:
    """A part of one buy that a sale closes."""

    buy: int
    quantity: Decimal


@dataclass(frozen=True)
class Decision:
    approved: bool
    # In plain words, for the page.
    explanation: str
    checks: tuple[Check, ...]
    quantity: Decimal = ZERO
    # The worst price that is accepted.
    price: Decimal = ZERO
    # What decided the size.
    limiting_rule: str | None = None
    # For a buy: exactly as they go to Binance.
    stop_loss: Decimal | None = None
    take_profit: Decimal | None = None
    # The most that a buy can cost, with its fee.
    cost: Decimal = ZERO
    # For a sale.
    closes: tuple[Closing, ...] = ()


def size_buy(
    limits: Limits,
    rules: PairRules,
    quote: Quote,
    account: Account,
    fee: Decimal,
    budget: Budget | None,
    stop_loss: Decimal | None,
    take_profit: Decimal | None,
) -> Decision:
    """The prices come from the signal. Your defaults count when it has none."""
    price = rules.price_down(quote.ask * (ONE + limits.max_slippage))
    cost_per_coin = price * (ONE + fee)
    stop, take = _exits(limits, rules, quote, stop_loss, take_profit)

    equity = account.equity
    amounts: list[tuple[str, Decimal]] = [
        ("Allocation per trade", account.free * limits.allocation_per_trade),
        ("Minimum cash reserve", account.free - limits.min_cash_reserve),
        ("Maximum per coin", equity * limits.max_per_coin - account.in_coin),
        ("Maximum exposure", equity * limits.max_exposure - account.exposure),
    ]
    if budget is not None:
        amounts.append(("Budget of the strategy", budget.amount - budget.used))
    loss_per_coin = ZERO
    # One at or above the price is refused below.
    if stop is not None and stop < quote.bid:
        loss_per_coin = cost_per_coin - stop * (ONE - limits.max_slippage) * (ONE - fee)
        amounts.append(
            ("Risk per trade", equity * limits.risk_per_trade / loss_per_coin * cost_per_coin)
        )
    largest = rules.largest_quantity
    if rules.largest_value > 0:
        largest = min(largest, rules.largest_value / price)
    amounts.append(("Binance's largest order", largest * cost_per_coin))
    if rules.largest_holding is not None:
        room = rules.largest_holding - account.coins_owned
        amounts.append(("The most of this coin that Binance allows", room * cost_per_coin))

    limiting_rule, smallest = min(amounts, key=lambda item: item[1])
    quantity = rules.round_down(max(smallest, ZERO) / cost_per_coin)
    cost = quantity * cost_per_coin

    checks = [
        *_market_checks(rules, quote),
        *_unknown_rule_checks(rules),
        *_day_checks(limits, account),
        _positions_check(limits, account),
        *_protected_checks(limits, rules, account),
        *_exit_checks(rules, quote, stop, take, stop_loss, take_profit),
        *(
            Check(rule, allowed > 0 and cost <= allowed, "usdt", allowed, cost)
            for rule, allowed in amounts
        ),
        *_size_checks(rules, quote, quantity, price, fee, stop),
        *_open_order_checks(rules, account, with_stop=stop is not None),
    ]
    if loss_per_coin > 0:
        # Once more with the final quantity, because this is the promise that matters most.
        allowed = equity * limits.risk_per_trade
        lost = quantity * loss_per_coin
        checks.append(Check("Loss at the stop-loss", lost <= allowed, "usdt", allowed, lost))
    return _decided(
        checks,
        f"Buys {_amount(quantity)} {rules.coin} for at most {_usdt(cost)}. "
        f"The size comes from {_SIZES[limiting_rule]}.",
        f"{_sentence(_SIZES[limiting_rule])} leaves only {_usdt(max(smallest, ZERO))}.",
        quantity=quantity,
        price=price,
        limiting_rule=limiting_rule,
        stop_loss=stop,
        take_profit=take,
        cost=cost,
    )


def size_sale(
    limits: Limits,
    rules: PairRules,
    quote: Quote,
    own_buys: Sequence[Closing],
    wanted: Sequence[int] | None,
    fraction: Decimal | None,
    *,
    owned: Decimal,
    not_bought_free: Decimal,
) -> Decision:
    """`own_buys` are the open buys of the strategy, oldest first, with what is left of them.

    `wanted` closes exactly those. `fraction` sells a part of everything that the strategy may
    sell, its own buys first.
    """
    price = rules.price_up(quote.bid * (ONE - limits.max_slippage))
    protected = limits.protected.get(rules.coin, ZERO)
    checks = list(_market_checks(rules, quote))
    if wanted is not None:
        chosen = [buy for buy in own_buys if buy.buy in wanted]
        asked = sum((buy.quantity for buy in chosen), ZERO)
        allowed = owned - protected
        gone = sorted(set(wanted) - {buy.buy for buy in chosen})
        checks.append(
            Check(
                "Buys to close are still open",
                bool(chosen),
                "count",
                Decimal(len(wanted)),
                Decimal(len(chosen)),
                f"Closed in the meantime: {', '.join(f'#{number}' for number in gone)}."
                if gone
                else None,
            )
        )
    else:
        chosen = list(own_buys)
        may_sell = sum((buy.quantity for buy in own_buys), ZERO) + not_bought_free - protected
        asked = (fraction or ZERO) * max(may_sell, ZERO)
        allowed = min(owned - protected, may_sell)
        checks.append(Check("Coins it may sell", may_sell > 0, "coins", None, max(may_sell, ZERO)))
    reasons = [("The signal", asked), ("Protected amount", allowed)]
    reasons.append(("Binance's largest order", _largest(rules, price)))
    limiting_rule, smallest = min(reasons, key=lambda item: item[1])
    quantity = rules.round_down(max(smallest, ZERO))
    if protected > 0:
        left = owned - quantity
        checks.append(Check("Protected amount", left >= protected, "coins", protected, left))
    checks.append(_smallest_check(rules, quantity, price, "Binance's smallest order"))
    return _decided(
        checks,
        f"Sells {_amount(quantity)} {rules.coin} for at least {_usdt(quantity * price)} "
        "before the fee.",
        f"The size comes from {_SIZES[limiting_rule]}.",
        quantity=quantity,
        price=price,
        limiting_rule=limiting_rule,
        closes=_spread(quantity, chosen),
    )


def refused(rule: str, why: str, before: Decision | None = None) -> Decision:
    """For a reason that has nothing to do with the size. Keeps the checks that were made."""
    checks = before.checks if before is not None else ()
    return Decision(False, why, (*checks, Check(rule, ok=False, note=why)))


def sale_at_market(limits: Limits, rules: PairRules, quote: Quote) -> Decimal:
    """The worst price for getting rid of a buy that Binance does not let the bot protect."""
    return rules.price_up(quote.bid * (ONE - limits.max_slippage))


def _exits(
    limits: Limits,
    rules: PairRules,
    quote: Quote,
    stop_loss: Decimal | None,
    take_profit: Decimal | None,
) -> tuple[Decimal | None, Decimal | None]:
    """Rounded towards the current price, so that neither is worse than asked for."""
    if stop_loss is None and limits.default_stop_loss is not None:
        stop_loss = quote.ask * (ONE - limits.default_stop_loss)
    if take_profit is None and limits.default_take_profit is not None:
        take_profit = quote.ask * (ONE + limits.default_take_profit)
    return (
        None if stop_loss is None else rules.price_up(stop_loss),
        None if take_profit is None else rules.price_down(take_profit),
    )


def _market_checks(rules: PairRules, quote: Quote) -> list[Check]:
    return [
        Check("Open for trading on Binance", rules.open),
        Check(
            "Age of the price",
            ZERO <= quote.age <= OLDEST_PRICE,
            "seconds",
            OLDEST_PRICE,
            quote.age,
        ),
    ]


def _unknown_rule_checks(rules: PairRules) -> list[Check]:
    """Only for a buy. To get out of a coin, it is better to let Binance decide."""
    if not rules.unknown:
        return []
    names = ", ".join(rules.unknown)
    return [Check("Only rules that the bot knows", ok=False, note=f"This one is new: {names}.")]


def _day_checks(limits: Limits, account: Account) -> list[Check]:
    allowed = account.base_equity * limits.max_daily_loss
    ok = not account.daily_limit_hit and account.worst_loss < allowed
    return [Check("Maximum daily loss", ok, "usdt", allowed, account.worst_loss)]


def _positions_check(limits: Limits, account: Account) -> Check:
    allowed = limits.max_open_positions
    with_this = account.other_positions + 1
    return Check(
        "Maximum open positions",
        with_this <= allowed,
        "count",
        Decimal(allowed),
        Decimal(with_this),
    )


def _protected_checks(limits: Limits, rules: PairRules, account: Account) -> list[Check]:
    protected = limits.protected.get(rules.coin, ZERO)
    if protected <= 0:
        return []
    return [
        Check(
            "Protected amount is there",
            account.not_bought >= protected,
            "coins",
            protected,
            account.not_bought,
            "Otherwise the bot could not sell again what it buys.",
        )
    ]


def _exit_checks(
    rules: PairRules,
    quote: Quote,
    stop: Decimal | None,
    take: Decimal | None,
    asked_stop: Decimal | None,
    asked_take: Decimal | None,
) -> list[Check]:
    checks = []
    if (stop is not None or take is not None) and not rules.can_wait:
        checks.append(Check("Stop-loss and take-profit exist for this pair", ok=False))
    if stop is not None:
        ok = stop < quote.bid and rules.allows_price(stop)
        note = "Your default, because the signal has none." if asked_stop is None else None
        checks.append(Check("Stop-loss below the price", ok, "price", quote.bid, stop, note))
    if take is not None:
        ok = take > quote.ask and rules.allows_price(take)
        note = "Your default, because the signal has none." if asked_take is None else None
        checks.append(Check("Take-profit above the price", ok, "price", quote.ask, take, note))
        if rules.sell_range is not None and quote.average > 0:
            highest = quote.average * rules.sell_range[1]
            checks.append(
                Check("Take-profit within Binance's range", take <= highest, "price", highest, take)
            )
    return checks


def _size_checks(
    rules: PairRules,
    quote: Quote,
    quantity: Decimal,
    price: Decimal,
    fee: Decimal,
    stop: Decimal | None,
) -> list[Check]:
    checks = [_smallest_check(rules, quantity, price, "Binance's smallest order")]
    # The fee may be taken from the coins that arrive.
    arrives = rules.round_down(quantity * (ONE - fee))
    if stop is None:
        checks.append(_smallest_check(rules, arrives, quote.bid, "Large enough to be sold again"))
    else:
        checks.append(_smallest_check(rules, arrives, stop, "Large enough for its stop-loss"))
    if rules.buy_range is not None and quote.average > 0:
        highest = quote.average * rules.buy_range[1]
        checks.append(
            Check("Price within Binance's range", price <= highest, "price", highest, price)
        )
    return checks


def _smallest_check(rules: PairRules, quantity: Decimal, price: Decimal, name: str) -> Check:
    smallest = max(rules.smallest_value, rules.smallest_quantity * price)
    ok = rules.can_sell(quantity, price)
    return Check(name, ok, "usdt", smallest, quantity * price)


def _open_order_checks(rules: PairRules, account: Account, *, with_stop: bool) -> list[Check]:
    """The buy needs one place for itself. Its stop-loss and take-profit need two afterwards."""
    places = [("Open orders on Binance", rules.most_orders, account.orders + 2)]
    if with_stop:
        places.append(
            ("Open stop-losses on Binance", rules.most_stop_orders, account.stop_orders + 1)
        )
    places.append(
        ("Linked orders on Binance", rules.most_pairs_of_orders, account.pairs_of_orders + 1)
    )
    return [
        Check(name, with_this <= most, "count", Decimal(most), Decimal(with_this))
        for name, most, with_this in places
        if most is not None
    ]


def _largest(rules: PairRules, price: Decimal) -> Decimal:
    if rules.largest_value <= 0:
        return rules.largest_quantity
    return min(rules.largest_quantity, rules.largest_value / price)


def _spread(quantity: Decimal, buys: Sequence[Closing]) -> tuple[Closing, ...]:
    """Takes the quantity from the oldest buys first. The rest comes from coins nobody bought."""
    closes = []
    for buy in buys:
        part = min(buy.quantity, quantity)
        if part > 0:
            closes.append(Closing(buy.buy, part))
        quantity -= part
    return tuple(closes)


def _decided(checks: Sequence[Check], yes: str, size: str, **outcome: object) -> Decision:
    failed = next((check for check in checks if not check.ok), None)
    explanation = yes if failed is None else _why_not(failed, size)
    return Decision(failed is None, explanation, tuple(checks), **outcome)  # type: ignore[arg-type]


_WHY_NOT: Mapping[str, str] = {
    "Open for trading on Binance": "Binance does not take orders for this pair at the moment.",
    "Only rules that the bot knows": "Binance has a rule for this pair that the bot does not know.",
    "Age of the price": "The price is too old.",
    "Maximum daily loss": "The most that you want to lose in a day is reached.",
    "Maximum open positions": "There are as many different coins as you allow.",
    "Protected amount is there": "You own less of this coin than you protect.",
    "Stop-loss and take-profit exist for this pair": "Binance has no stop-loss for this pair.",
    "Stop-loss below the price": "The stop-loss is not possible at this price.",
    "Take-profit above the price": "The take-profit is not possible at this price.",
    "Take-profit within Binance's range": "Binance does not accept a take-profit this far away.",
    "Allocation per trade": "There is no free balance to buy with.",
    "Minimum cash reserve": "Only your cash reserve is left.",
    "Maximum per coin": "You own as much of this coin as you allow.",
    "Maximum exposure": "As much is in coins as you allow.",
    "Budget of the strategy": "The budget of the strategy is used up.",
    "Risk per trade": "The risk per trade leaves nothing to buy.",
    "Binance's largest order": "Binance does not allow an order of this size.",
    "The most of this coin that Binance allows": "You own as much of this coin as Binance allows.",
    "Loss at the stop-loss": "The stop-loss would lose more than you allow for one trade.",
    "Binance's smallest order": "Too small for Binance.",
    "Large enough to be sold again": "Too small to be sold again.",
    "Large enough for its stop-loss": "Too small for its stop-loss.",
    "Price within Binance's range": "The price is too far from the average for Binance.",
    "Open orders on Binance": "There are too many open orders for this pair.",
    "Open stop-losses on Binance": "Binance allows no more stop-losses for this pair.",
    "Linked orders on Binance": "There are too many open orders for this pair.",
    "Buys to close are still open": "What it wanted to sell is closed already.",
    "Coins it may sell": "There is nothing that it may sell.",
    "Protected amount": "The rest is protected by you.",
}


_TOO_SMALL = {
    "Binance's smallest order",
    "Large enough to be sold again",
    "Large enough for its stop-loss",
}


# What can decide the size, as a part of a sentence.
_SIZES: Mapping[str, str] = {
    "Allocation per trade": "your allocation per trade",
    "Minimum cash reserve": "your cash reserve",
    "Maximum per coin": "your maximum per coin",
    "Maximum exposure": "your maximum exposure",
    "Budget of the strategy": "the budget of the strategy",
    "Risk per trade": "your risk per trade",
    "Binance's largest order": "Binance's largest order",
    "The most of this coin that Binance allows": "the most of this coin that Binance allows",
    "The signal": "the signal",
    "Protected amount": "the amount that you protect",
}


def _why_not(check: Check, size: str) -> str:
    why = _WHY_NOT[check.rule]
    if check.rule not in _TOO_SMALL or check.limit is None or check.actual is None:
        return why
    return (
        f"{why.removesuffix('.')}: worth {_usdt(check.actual)}, "
        f"and the minimum is {_usdt(check.limit)}. {size}"
    )


def _sentence(words: str) -> str:
    return words[0].upper() + words[1:]


def _usdt(amount: Decimal) -> str:
    return f"{amount:,.2f} USDT"


def _amount(amount: Decimal) -> str:
    written = f"{amount:,f}"
    return written.rstrip("0").rstrip(".") if "." in written else written
