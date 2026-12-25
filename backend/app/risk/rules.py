"""What an order has to respect on Binance: its steps, its smallest and largest size, and more.

Binance refuses an order that breaks one of these, so the bot checks them itself first.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Any

from app.portfolio.records import NotUnderstood, positive, text, yes_or_no

# All limits, budgets and results are in this coin, so the bot only trades pairs priced in it.
QUOTE = "USDT"

# They say nothing about the kinds of orders that the bot places.
_NOT_OURS = {
    "ICEBERG_PARTS",
    "MAX_NUM_ICEBERG_ORDERS",
    "MAX_NUM_ORDER_AMENDS",
    "TRAILING_DELTA",
}
# The kinds of orders that wait on Binance for the bot. All others are carried out at once.
_WAITING = {"STOP_LOSS", "LIMIT_MAKER"}


def coin_of(symbol: str) -> str:
    """The coin that is traded. Only for pairs that the bot can trade."""
    return symbol.removesuffix(QUOTE)


@dataclass(frozen=True)
class PairRules:
    symbol: str
    coin: str
    # Whether Binance takes orders for this pair at all.
    open: bool
    # Prices are a multiple of this. 0 when Binance has no rule, as for every other price here.
    tick: Decimal
    lowest_price: Decimal
    highest_price: Decimal
    # Quantities are a multiple of this.
    step: Decimal
    smallest_quantity: Decimal
    largest_quantity: Decimal
    # In USDT.
    smallest_value: Decimal
    largest_value: Decimal
    # How far from the average price of the last minutes an order may be, as factors.
    buy_range: tuple[Decimal, Decimal] | None
    sell_range: tuple[Decimal, Decimal] | None
    # How many may be open for this pair.
    most_orders: int | None
    most_stop_orders: int | None
    most_pairs_of_orders: int | None
    # How much of the coin you may own.
    largest_holding: Decimal | None
    # Whether a stop-loss and a take-profit can wait there, and can be linked.
    can_wait: bool
    # Rules that this bot does not know.
    unknown: tuple[str, ...] = ()

    def round_down(self, quantity: Decimal) -> Decimal:
        """A quantity that Binance accepts, and never more than was asked for."""
        return _to_multiple(quantity, self.step, ROUND_FLOOR)

    def round_up(self, quantity: Decimal) -> Decimal:
        """A quantity that Binance accepts, and never less than was asked for."""
        return _to_multiple(quantity, self.step, ROUND_CEILING)

    def price_down(self, price: Decimal) -> Decimal:
        return _to_multiple(price, self.tick, ROUND_FLOOR)

    def price_up(self, price: Decimal) -> Decimal:
        return _to_multiple(price, self.tick, ROUND_CEILING)

    def allows_price(self, price: Decimal) -> bool:
        """For a price that is a multiple of the tick already."""
        return price > 0 and self.lowest_price <= price <= (self.highest_price or price)

    def smallest_order(self, price: Decimal) -> Decimal:
        """The fewest coins that Binance takes an order for at this price."""
        return self.round_up(max(self.smallest_quantity, self.smallest_value / price))

    def is_enough(self, quantity: Decimal, price: Decimal) -> bool:
        """Whether Binance takes an order this small. Smaller leftovers cannot be traded."""
        quantity = self.round_down(quantity)
        return (
            quantity > 0
            and quantity >= self.smallest_quantity
            and quantity * price >= self.smallest_value
        )


def _to_multiple(amount: Decimal, unit: Decimal, rounding: str) -> Decimal:
    if unit <= 0:
        return amount
    return (amount / unit).to_integral_value(rounding) * unit


def rules_to_keep(pair: Mapping[str, Any]) -> dict[str, Any]:
    """The part of Binance's answer that is saved, word for word."""
    return {
        "filters": pair.get("filters"),
        "orderTypes": pair.get("orderTypes"),
        "ocoAllowed": pair.get("ocoAllowed"),
        "isSpotTradingAllowed": pair.get("isSpotTradingAllowed"),
    }


def read_rules(symbol: str, coin: str, status: str, kept: Mapping[str, Any]) -> PairRules:
    """Raises `NotUnderstood` when Binance's rules have changed too much to be sure."""
    filters = kept.get("filters")
    if not isinstance(filters, list) or not all(isinstance(rule, dict) for rule in filters):
        raise NotUnderstood("the rules of the pair are missing")
    found = {text(rule, "filterType"): rule for rule in filters}
    price, lot = _one(found, "PRICE_FILTER"), _one(found, "LOT_SIZE")
    market_lot = found.get("MARKET_LOT_SIZE")
    largest = positive(lot, "maxQty")
    if market_lot is not None and (at_market := positive(market_lot, "maxQty")) > 0:
        # A stop-loss trades at the market price, so all of it has to fit into one such order.
        largest = min(largest, at_market)
    value = found.get("NOTIONAL") or _one(found, "MIN_NOTIONAL")
    order_types = kept.get("orderTypes")
    if not isinstance(order_types, list):
        raise NotUnderstood('"orderTypes" is missing')
    known = {
        "PRICE_FILTER",
        "LOT_SIZE",
        "MARKET_LOT_SIZE",
        "NOTIONAL",
        "MIN_NOTIONAL",
        "PERCENT_PRICE",
        "PERCENT_PRICE_BY_SIDE",
        "MAX_NUM_ORDERS",
        "MAX_NUM_ALGO_ORDERS",
        "MAX_NUM_ORDER_LISTS",
        "MAX_POSITION",
    }
    return PairRules(
        symbol=symbol,
        coin=coin,
        open=status == "TRADING"
        and yes_or_no(kept, "isSpotTradingAllowed")
        and "LIMIT" in order_types,
        tick=positive(price, "tickSize"),
        lowest_price=positive(price, "minPrice"),
        highest_price=positive(price, "maxPrice"),
        step=positive(lot, "stepSize"),
        smallest_quantity=positive(lot, "minQty"),
        largest_quantity=largest,
        smallest_value=positive(value, "minNotional"),
        largest_value=positive(value, "maxNotional") if "maxNotional" in value else Decimal(0),
        buy_range=_range(found, "bid"),
        sell_range=_range(found, "ask"),
        most_orders=_count(found, "MAX_NUM_ORDERS", "maxNumOrders"),
        most_stop_orders=_count(found, "MAX_NUM_ALGO_ORDERS", "maxNumAlgoOrders"),
        most_pairs_of_orders=_count(found, "MAX_NUM_ORDER_LISTS", "maxNumOrderLists"),
        largest_holding=positive(found["MAX_POSITION"], "maxPosition")
        if "MAX_POSITION" in found
        else None,
        can_wait=order_types_allow_waiting(order_types) and yes_or_no(kept, "ocoAllowed"),
        unknown=tuple(sorted(found.keys() - known - _NOT_OURS)),
    )


def order_types_allow_waiting(order_types: list[Any]) -> bool:
    return {str(kind) for kind in order_types} >= _WAITING


def _one(found: Mapping[str, Mapping[str, Any]], name: str) -> Mapping[str, Any]:
    if name not in found:
        raise NotUnderstood(f"the rule {name} is missing")
    return found[name]


def _count(found: Mapping[str, Mapping[str, Any]], name: str, field: str) -> int | None:
    return int(positive(found[name], field)) if name in found else None


def _range(found: Mapping[str, Mapping[str, Any]], side: str) -> tuple[Decimal, Decimal] | None:
    if (rule := found.get("PERCENT_PRICE_BY_SIDE")) is not None:
        return positive(rule, f"{side}MultiplierDown"), positive(rule, f"{side}MultiplierUp")
    if (rule := found.get("PERCENT_PRICE")) is not None:
        return positive(rule, "multiplierDown"), positive(rule, "multiplierUp")
    return None
