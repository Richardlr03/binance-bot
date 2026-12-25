"""How much an order may buy or sell. Every limit is checked, and every check is kept.

A long buys coins and sells them later. A short sells coins that you have and buys them back later.
Both are normal Spot orders, so a long needs USDT, and a short needs coins.

Nothing here asks Binance or the database, so thousands of made-up cases can test it. The formulas
are the ones in section 6 of docs/proposal.md.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from app.risk.limits import Limits
from app.risk.rules import PairRules
from app.strategies.interface import PositionSide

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
    """What a new position is measured against. Orders without a result yet count as if they had
    filled."""

    # USDT that can be spent. What the open shorts need for buying back is not in here.
    free: Decimal
    # All USDT and the value of the coins that count.
    equity: Decimal
    # The value of all coins that count, with everything that open orders may still buy, and with
    # everything that the open shorts sold and will buy back.
    exposure: Decimal
    # The same for the coin of this order.
    in_coin: Decimal
    # Of these two, only what belongs to open shorts.
    shorts: Decimal
    shorts_in_coin: Decimal
    # How many of this coin you own, with everything that open orders may still buy.
    coins_owned: Decimal
    # How many of them a short may sell: those that no long bought, that no order of yours sells
    # and that you do not protect.
    coins_free: Decimal
    # Different coins that are held or sold short, without the one of this order.
    other_positions: int
    # What was lost today at its worst, as a positive number, and the equity it is a share of.
    worst_loss: Decimal
    base_equity: Decimal
    # The general limit was reached today, so nothing more is opened until tomorrow.
    daily_limit_hit: bool
    # Open on Binance for this pair, by whomever.
    orders: int = 0
    stop_orders: int = 0
    pairs_of_orders: int = 0


@dataclass(frozen=True)
class Budget:
    amount: Decimal
    # What the open positions of the strategy were worth when they opened, with those that have no
    # result yet.
    used: Decimal


@dataclass(frozen=True)
class Left:
    """What is left of an open position."""

    side: PositionSide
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
    # For a new position: exactly as they go to Binance.
    stop_loss: Decimal | None = None
    take_profit: Decimal | None = None
    # The most that a long can cost, with its fee.
    cost: Decimal = ZERO


def worst_price(
    limits: Limits, rules: PairRules, quote: Quote, order: Literal["buy", "sell"]
) -> Decimal:
    """An order never trades at a worse price than this, however fast the market moves."""
    if order == "buy":
        return rules.price_down(quote.ask * (ONE + limits.max_slippage))
    return rules.price_up(quote.bid * (ONE - limits.max_slippage))


def to_buy_back(rules: PairRules, coins: Decimal, fee: Decimal) -> Decimal:
    """How many to buy so that this many arrive, because the fee may be taken from them."""
    return rules.round_up(coins / (ONE - fee))


def needed_to_buy_back(
    limits: Limits, rules: PairRules, coins: Decimal, stop: Decimal, fee: Decimal
) -> Decimal:
    """The most USDT that closing a short can take: at its stop-loss, for the worst price."""
    return to_buy_back(rules, coins, fee) * stop * (ONE + limits.max_slippage)


def size_long(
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
    price = worst_price(limits, rules, quote, "buy")
    cost_per_coin = price * (ONE + fee)
    stop, take = _exits("long", limits, rules, quote, stop_loss, take_profit)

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
    amounts.append(("Binance's largest order", _largest(rules, price) * cost_per_coin))
    if rules.largest_holding is not None:
        room = rules.largest_holding - account.coins_owned
        amounts.append(("The most of this coin that Binance allows", room * cost_per_coin))

    limiting_rule, smallest = min(amounts, key=lambda item: item[1])
    quantity = rules.round_down(max(smallest, ZERO) / cost_per_coin)
    cost = quantity * cost_per_coin
    # The fee may be taken from the coins that arrive.
    arrives = rules.round_down(quantity * (ONE - fee))

    checks = [
        *_market_checks(rules, quote),
        *_unknown_rule_checks(rules),
        *_day_checks(limits, account),
        _positions_check(limits, account),
        *_exit_checks("long", rules, quote, stop, take, stop_loss, take_profit),
        *_amount_checks(amounts, cost),
        _smallest_check(rules, quantity, price, "Binance's smallest order"),
        _smallest_check(rules, arrives, quote.bid, "Large enough to be sold again")
        if stop is None
        else _smallest_check(rules, arrives, stop, "Large enough for its stop-loss"),
        *_range_checks(rules, quote, price, "buy"),
        *_open_order_checks(rules, account, with_stop=stop is not None),
    ]
    if loss_per_coin > 0:
        # Once more with the final quantity, because this is the promise that matters most.
        checks.append(_loss_check(limits, account, quantity * loss_per_coin))
    return _decided(
        checks,
        f"Opens a long: buys {_amount(quantity)} {rules.coin} for at most {_usdt(cost)}. "
        f"The size comes from {_SIZES[limiting_rule]}.",
        f"{_sentence(_SIZES[limiting_rule])} leaves only {_usdt(max(smallest, ZERO))}.",
        _WHY_NOT,
        quantity=quantity,
        price=price,
        limiting_rule=limiting_rule,
        stop_loss=stop,
        take_profit=take,
        cost=cost,
    )


def size_short(
    limits: Limits,
    rules: PairRules,
    quote: Quote,
    account: Account,
    fee: Decimal,
    budget: Budget | None,
    stop_loss: Decimal | None,
    take_profit: Decimal | None,
) -> Decision:
    """Like a long of the same size, but it sells coins that you have.

    Only the other shorts count for the maximum per coin and the maximum exposure, because the
    coins that it sells were counted there before. And it is never larger than what the free USDT
    can buy back at its stop-loss.
    """
    price = worst_price(limits, rules, quote, "sell")
    stop, take = _exits("short", limits, rules, quote, stop_loss, take_profit)

    # What it is worth now is measured against the limits.
    worth, equity = quote.bid, account.equity
    amounts: list[tuple[str, Decimal]] = [
        ("Allocation per trade", account.coins_free * limits.allocation_per_trade * worth),
        ("Maximum per coin", equity * limits.max_per_coin - account.shorts_in_coin),
        ("Maximum exposure", equity * limits.max_exposure - account.shorts),
    ]
    if budget is not None:
        amounts.append(("Budget of the strategy", budget.amount - budget.used))
    largest = _largest(rules, worth)
    loss_per_coin = ZERO
    # One at or below the price is refused below.
    if stop is not None and stop > quote.ask:
        back = stop * (ONE + limits.max_slippage)
        loss_per_coin = back / (ONE - fee) - price * (ONE - fee)
        # What is bought back is rounded up, by one step at most.
        spare = account.free - limits.min_cash_reserve - rules.step * back
        amounts.append(("USDT to buy it back", spare / loss_per_coin * worth))
        amounts.append(("Risk per trade", equity * limits.risk_per_trade / loss_per_coin * worth))
        largest = min(largest, (_largest(rules, stop) - rules.step) * (ONE - fee))
    amounts.append(("Binance's largest order", largest * worth))

    limiting_rule, smallest = min(amounts, key=lambda item: item[1])
    quantity = rules.round_down(max(smallest, ZERO) / worth)
    bought_back = to_buy_back(rules, quantity, fee)

    checks = [
        *_market_checks(rules, quote),
        *_unknown_rule_checks(rules),
        *_day_checks(limits, account),
        _positions_check(limits, account),
        Check(
            "Coins for a short",
            account.coins_free > 0 and quantity <= account.coins_free,
            "coins",
            max(account.coins_free, ZERO),
            quantity,
        ),
        Check("A short has a stop-loss", stop is not None),
        *_exit_checks("short", rules, quote, stop, take, stop_loss, take_profit),
        *_amount_checks(amounts, quantity * worth),
        _smallest_check(rules, quantity, price, "Binance's smallest order"),
        _smallest_check(rules, bought_back, take or worth, "Large enough to be bought back"),
        *_range_checks(rules, quote, price, "sell"),
        *_open_order_checks(rules, account, with_stop=stop is not None),
    ]
    if rules.largest_holding is not None:
        # Binance counts every open order that buys, so also the stop-loss and the take-profit.
        waiting = bought_back * (1 if take is None else 2)
        with_them = account.coins_owned - quantity + waiting
        checks.append(
            Check(
                "The most of this coin that Binance allows",
                with_them <= rules.largest_holding,
                "coins",
                rules.largest_holding,
                with_them,
            )
        )
    if stop is not None and loss_per_coin > 0:
        # Both once more with the final quantity, because these are the promises that matter most.
        checks.append(_loss_check(limits, account, quantity * loss_per_coin))
        there = account.free + quantity * price * (ONE - fee) - limits.min_cash_reserve
        needed = needed_to_buy_back(limits, rules, quantity, stop, fee)
        checks.append(Check("Enough USDT to buy it back", needed <= there, "usdt", there, needed))
    return _decided(
        checks,
        f"Opens a short: sells {_amount(quantity)} {rules.coin} for at least "
        f"{_usdt(quantity * price)} before the fee. The size comes from {_SIZES[limiting_rule]}.",
        f"{_sentence(_SIZES[limiting_rule])} leaves only {_usdt(max(smallest, ZERO))}.",
        _WHY_NO_SHORT,
        quantity=quantity,
        price=price,
        limiting_rule=limiting_rule,
        stop_loss=stop,
        take_profit=take,
    )


def size_close(
    limits: Limits,
    rules: PairRules,
    quote: Quote,
    left: Left | None,
    fraction: Decimal,
    fee: Decimal,
    free: Decimal,
) -> Decision:
    """A part of one position, or all of it. `left` is None when it has closed in the meantime.

    A long is sold. A short is bought back, which needs `free` USDT.
    """
    checks = [*_market_checks(rules, quote), Check("Position is still open", left is not None)]
    if left is None:
        return _decided(checks, "", "", _WHY_NOT)
    if left.side == "long":
        price = worst_price(limits, rules, quote, "sell")
        reasons = [("The signal", left.quantity * fraction)]
    else:
        price = worst_price(limits, rules, quote, "buy")
        wanted = to_buy_back(rules, left.quantity * fraction, fee)
        if fraction == 1:
            # When the price has fallen far, it is worth less than Binance's smallest order. Then
            # it buys a few coins too many, which become yours, so that it can always be closed.
            wanted = max(wanted, rules.smallest_order(price))
        reasons = [("The signal", wanted), ("USDT to buy it back", free / price)]
    reasons.append(("Binance's largest order", _largest(rules, price)))
    limiting_rule, smallest = min(reasons, key=lambda item: item[1])
    quantity = rules.round_down(max(smallest, ZERO))
    checks.append(_smallest_check(rules, quantity, price, "Binance's smallest order"))
    coins, value = f"{_amount(quantity)} {rules.coin}", _usdt(quantity * price)
    return _decided(
        checks,
        f"Sells {coins} of a long for at least {value} before the fee."
        if left.side == "long"
        else f"Buys back {coins} of a short for at most {value}.",
        f"The size comes from {_SIZES[limiting_rule]}.",
        _WHY_NOT,
        quantity=quantity,
        price=price,
        limiting_rule=limiting_rule,
    )


def refused(rule: str, why: str, before: Decision | None = None) -> Decision:
    """For a reason that has nothing to do with the size. Keeps the checks that were made."""
    checks = before.checks if before is not None else ()
    return Decision(False, why, (*checks, Check(rule, ok=False, note=why)))


def _exits(
    side: PositionSide,
    limits: Limits,
    rules: PairRules,
    quote: Quote,
    stop_loss: Decimal | None,
    take_profit: Decimal | None,
) -> tuple[Decimal | None, Decimal | None]:
    """Rounded towards the current price, so that neither is worse than asked for."""
    if side == "long":
        if stop_loss is None and limits.default_stop_loss is not None:
            stop_loss = quote.ask * (ONE - limits.default_stop_loss)
        if take_profit is None and limits.default_take_profit is not None:
            take_profit = quote.ask * (ONE + limits.default_take_profit)
        return (
            None if stop_loss is None else rules.price_up(stop_loss),
            None if take_profit is None else rules.price_down(take_profit),
        )
    if stop_loss is None and limits.default_stop_loss is not None:
        stop_loss = quote.bid * (ONE + limits.default_stop_loss)
    # A price cannot fall by 100 %, so a short never gets that far.
    if take_profit is None and limits.default_take_profit and limits.default_take_profit < 1:
        take_profit = quote.bid * (ONE - limits.default_take_profit)
    return (
        None if stop_loss is None else rules.price_down(stop_loss),
        None if take_profit is None else rules.price_up(take_profit),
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
    """Only for a new position. To get out of one, it is better to let Binance decide."""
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


def _exit_checks(
    side: PositionSide,
    rules: PairRules,
    quote: Quote,
    stop: Decimal | None,
    take: Decimal | None,
    asked_stop: Decimal | None,
    asked_take: Decimal | None,
) -> list[Check]:
    long = side == "long"
    default = "Your default, because the signal has none."
    checks = []
    if (stop is not None or take is not None) and not rules.can_wait:
        checks.append(Check("Stop-loss and take-profit exist for this pair", ok=False))
    if stop is not None:
        name = "Stop-loss below the price" if long else "Stop-loss above the price"
        now = quote.bid if long else quote.ask
        ok = (stop < now if long else stop > now) and rules.allows_price(stop)
        checks.append(Check(name, ok, "price", now, stop, default if asked_stop is None else None))
    if take is not None:
        name = "Take-profit above the price" if long else "Take-profit below the price"
        now = quote.ask if long else quote.bid
        ok = (take > now if long else take < now) and rules.allows_price(take)
        checks.append(Check(name, ok, "price", now, take, default if asked_take is None else None))
        allowed = rules.sell_range if long else rules.buy_range
        if allowed is not None and quote.average > 0:
            furthest = quote.average * allowed[1 if long else 0]
            ok = take <= furthest if long else take >= furthest
            name = f"Binance's {'highest' if long else 'lowest'} price for a take-profit"
            checks.append(Check(name, ok, "price", furthest, take))
    return checks


def _amount_checks(amounts: Sequence[tuple[str, Decimal]], value: Decimal) -> list[Check]:
    return [
        Check(rule, allowed > 0 and value <= allowed, "usdt", allowed, value)
        for rule, allowed in amounts
    ]


def _range_checks(
    rules: PairRules, quote: Quote, price: Decimal, order: Literal["buy", "sell"]
) -> list[Check]:
    allowed = rules.buy_range if order == "buy" else rules.sell_range
    if allowed is None or quote.average <= 0:
        return []
    furthest = quote.average * allowed[1 if order == "buy" else 0]
    ok = price <= furthest if order == "buy" else price >= furthest
    name = f"Binance's {'highest' if order == 'buy' else 'lowest'} price"
    return [Check(name, ok, "price", furthest, price)]


def _loss_check(limits: Limits, account: Account, lost: Decimal) -> Check:
    allowed = account.equity * limits.risk_per_trade
    return Check("Loss at the stop-loss", lost <= allowed, "usdt", allowed, lost)


def _smallest_check(rules: PairRules, quantity: Decimal, price: Decimal, name: str) -> Check:
    smallest = max(rules.smallest_value, rules.smallest_quantity * price)
    ok = rules.is_enough(quantity, price)
    return Check(name, ok, "usdt", smallest, quantity * price)


def _open_order_checks(rules: PairRules, account: Account, *, with_stop: bool) -> list[Check]:
    """The order needs one place for itself. Its stop-loss and take-profit need two afterwards."""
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


def _decided(
    checks: Sequence[Check], yes: str, size: str, texts: Mapping[str, str], **outcome: object
) -> Decision:
    failed = next((check for check in checks if not check.ok), None)
    explanation = yes if failed is None else _why_not(failed, size, texts)
    return Decision(failed is None, explanation, tuple(checks), **outcome)  # type: ignore[arg-type]


_WHY_NOT: Mapping[str, str] = {
    "Open for trading on Binance": "Binance does not take orders for this pair at the moment.",
    "Only rules that the bot knows": "Binance has a rule for this pair that the bot does not know.",
    "Age of the price": "The price is too old.",
    "Maximum daily loss": "The most that you want to lose in a day is reached.",
    "Maximum open positions": "There are as many different coins as you allow.",
    "Stop-loss and take-profit exist for this pair": "Binance has no stop-loss for this pair.",
    "Stop-loss below the price": "The stop-loss is not possible at this price.",
    "Take-profit above the price": "The take-profit is not possible at this price.",
    "Binance's highest price for a take-profit": (
        "Binance does not accept a take-profit this far away."
    ),
    "Allocation per trade": "There is no free USDT to buy with.",
    "Minimum cash reserve": "Only your cash reserve is left.",
    "Maximum per coin": "You have as much of this coin as you allow.",
    "Maximum exposure": "As much is in coins as you allow.",
    "Budget of the strategy": "The budget of the strategy is used up.",
    "Risk per trade": "The risk per trade leaves nothing to trade with.",
    "Binance's largest order": "Binance does not allow an order of this size.",
    "The most of this coin that Binance allows": "You own as much of this coin as Binance allows.",
    "Loss at the stop-loss": "The stop-loss would lose more than you allow for one trade.",
    "Binance's smallest order": "Too small for Binance.",
    "Large enough to be sold again": "Too small to be sold again.",
    "Large enough for its stop-loss": "Too small for its stop-loss.",
    "Binance's highest price": "The price is too far above the average for Binance.",
    "Open orders on Binance": "There are too many open orders for this pair.",
    "Open stop-losses on Binance": "Binance allows no more stop-losses for this pair.",
    "Linked orders on Binance": "There are too many open orders for this pair.",
    "Position is still open": "What it wanted to close is closed already.",
}
_WHY_NO_SHORT: Mapping[str, str] = {
    **_WHY_NOT,
    "Coins for a short": (
        "A short sells coins that you have, and there are none left that no long bought."
    ),
    "A short has a stop-loss": (
        "A short needs a stop-loss: from the strategy, or your default on the Risk management page."
    ),
    "Stop-loss above the price": "The stop-loss is not possible at this price.",
    "Take-profit below the price": "The take-profit is not possible at this price.",
    "Binance's lowest price for a take-profit": (
        "Binance does not accept a take-profit this far away."
    ),
    "Binance's lowest price": "The price is too far below the average for Binance.",
    "Maximum per coin": "The open shorts of this coin are worth as much as you allow.",
    "Maximum exposure": "All open shorts together are worth as much as you allow.",
    "USDT to buy it back": "There is too little free USDT to buy it back at its stop-loss.",
    "Enough USDT to buy it back": "There is too little free USDT to buy it back at its stop-loss.",
    "Large enough to be bought back": "Too small to be bought back.",
}


_TOO_SMALL = {
    "Binance's smallest order",
    "Large enough to be sold again",
    "Large enough to be bought back",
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
    "USDT to buy it back": "the free USDT for buying it back",
    "Binance's largest order": "Binance's largest order",
    "The most of this coin that Binance allows": "the most of this coin that Binance allows",
    "The signal": "the signal",
}


def _why_not(check: Check, size: str, texts: Mapping[str, str]) -> str:
    why = texts[check.rule]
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
