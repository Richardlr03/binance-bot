"""What your account looks like at one moment, and how much of every limit is used.

Only arithmetic. execution/reconcile.py asks Binance, and risk/sizing.py decides.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from app.engine.models import Side
from app.risk.rules import QUOTE, coin_of

ZERO = Decimal(0)
# Binance counts these separately, and allows only a few of them for each pair.
STOP_ORDERS = {"STOP_LOSS", "STOP_LOSS_LIMIT", "TAKE_PROFIT", "TAKE_PROFIT_LIMIT"}


@dataclass(frozen=True)
class BestPrice:
    bid: Decimal
    ask: Decimal
    # From before the question was sent, so a price is never taken for newer than it is.
    at: datetime


@dataclass(frozen=True)
class OpenOrder:
    """One that waits on Binance, whoever placed it."""

    number: int
    client_id: str
    # Of a stop-loss and take-profit that belong together.
    list_number: int | None
    symbol: str
    coin: str
    side: Side
    kind: str
    # 0 when it is carried out at the market price.
    price: Decimal
    executed: Decimal
    left: Decimal

    @property
    def is_stop(self) -> bool:
        return self.kind in STOP_ORDERS


@dataclass(frozen=True)
class View:
    """What Binance said."""

    at: datetime
    # Of the Spot wallet: free, and locked in orders.
    balances: Mapping[str, tuple[Decimal, Decimal]]
    orders: tuple[OpenOrder, ...]
    # The pairs that count: those that a strategy trades, and those with an open buy.
    pairs: frozenset[str]
    # Of these pairs, and of some others.
    prices: Mapping[str, BestPrice]

    def free(self, coin: str) -> Decimal:
        return self.balances.get(coin, (ZERO, ZERO))[0]

    def owned(self, coin: str) -> Decimal:
        free, locked = self.balances.get(coin, (ZERO, ZERO))
        return free + locked


@dataclass(frozen=True)
class Pending:
    """A buy of the bot without a result yet. It counts as filled, at its highest price."""

    strategy_id: int
    symbol: str
    quantity: Decimal
    cost: Decimal


@dataclass(frozen=True)
class Position:
    """One coin that counts, and what open orders may still buy of it."""

    symbol: str
    owned: Decimal
    free: Decimal
    price: Decimal
    # Of these, the open buys of all strategies.
    bought: Decimal
    buying: Decimal
    buying_usdt: Decimal
    # Worth more than the smallest order on Binance, so it counts as an open position.
    counts: bool

    @property
    def coin(self) -> str:
        return coin_of(self.symbol)

    @property
    def value(self) -> Decimal:
        return self.owned * self.price

    @property
    def not_bought(self) -> Decimal:
        return self.owned - self.bought


@dataclass(frozen=True)
class Overview:
    """Your account, as every limit sees it."""

    at: datetime
    # USDT that can be spent, and all of it.
    free: Decimal
    usdt: Decimal
    positions: Mapping[str, Position] = field(default_factory=dict)

    @property
    def equity(self) -> Decimal:
        return self.usdt + sum((each.value for each in self.positions.values()), ZERO)

    @property
    def exposure(self) -> Decimal:
        return sum((each.value + each.buying_usdt for each in self.positions.values()), ZERO)

    def others_open(self, symbol: str) -> int:
        """Different coins that you have or are about to have, without this one."""
        return sum(1 for each in self.positions.values() if each.symbol != symbol and each.counts)


def overview(
    view: View,
    bought: Mapping[str, Decimal],
    smallest_values: Mapping[str, Decimal],
    pending: Sequence[Pending] = (),
) -> Overview:
    positions = {}
    for symbol in sorted(view.pairs):
        coin, price = coin_of(symbol), view.prices[symbol].bid
        waiting = [o for o in view.orders if o.side == "buy" and o.coin == coin]
        expected = [order for order in pending if order.symbol == symbol]
        buying = sum((order.left for order in waiting), ZERO)
        buying += sum((order.quantity for order in expected), ZERO)
        buying_usdt = sum((_cost(order, price) for order in waiting), ZERO)
        buying_usdt += sum((order.cost for order in expected), ZERO)
        owned = view.owned(coin)
        positions[symbol] = Position(
            symbol=symbol,
            owned=owned,
            free=view.free(coin),
            price=price,
            bought=bought.get(symbol, ZERO),
            buying=buying,
            buying_usdt=buying_usdt,
            counts=owned * price + buying_usdt > smallest_values.get(symbol, ZERO),
        )
    return Overview(
        at=view.at,
        free=view.free(QUOTE) - sum((order.cost for order in pending), ZERO),
        usdt=view.owned(QUOTE),
        positions=positions,
    )


def _cost(order: OpenOrder, price: Decimal) -> Decimal:
    """An order of yours can be priced in another coin than USDT. Then today's price counts."""
    in_usdt = order.symbol.endswith(QUOTE) and order.price > 0
    return order.left * (order.price if in_usdt else price)


def to_save(seen: Overview) -> dict[str, Any]:
    """For the pages. Numbers are text, so that no digit gets lost."""
    return {
        "at": seen.at.isoformat(),
        "free": _text(seen.free),
        "usdt": _text(seen.usdt),
        "equity": _text(seen.equity),
        "exposure": _text(seen.exposure),
        "positions": [
            {
                "symbol": each.symbol,
                "owned": _text(each.owned),
                "free": _text(each.free),
                "price": _text(each.price),
                "bought": _text(each.bought),
                "buying": _text(each.buying),
                "buying_usdt": _text(each.buying_usdt),
                "counts": each.counts,
            }
            for each in seen.positions.values()
        ],
    }


def from_saved(saved: Mapping[str, Any]) -> Overview:
    return Overview(
        at=datetime.fromisoformat(saved["at"]),
        free=Decimal(saved["free"]),
        usdt=Decimal(saved["usdt"]),
        positions={
            row["symbol"]: Position(
                symbol=row["symbol"],
                counts=row["counts"],
                **{
                    name: Decimal(row[name])
                    for name in ("owned", "free", "price", "bought", "buying", "buying_usdt")
                },
            )
            for row in saved["positions"]
        },
    )


def _text(amount: Decimal) -> str:
    return f"{amount:f}"
