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
from app.strategies.interface import PositionSide

ZERO = Decimal(0)
# Every order of the bot has an ID that begins like this, so that another copy can be noticed.
PREFIX = "bnbot-"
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

    @property
    def is_ours(self) -> bool:
        """The bot's, and not one that you placed yourself."""
        return self.client_id.startswith(PREFIX)

    def sells(self, coin: str) -> bool:
        return self.side == "sell" and self.coin == coin


@dataclass(frozen=True)
class View:
    """What Binance said."""

    at: datetime
    # Of the Spot wallet: free, and locked in orders.
    balances: Mapping[str, tuple[Decimal, Decimal]]
    orders: tuple[OpenOrder, ...]
    # The pairs that count: those that a strategy trades, and those with an open position.
    pairs: frozenset[str]
    # Of these pairs, and of some others.
    prices: Mapping[str, BestPrice]

    def free(self, coin: str) -> Decimal:
        return self.balances.get(coin, (ZERO, ZERO))[0]

    def owned(self, coin: str) -> Decimal:
        free, locked = self.balances.get(coin, (ZERO, ZERO))
        return free + locked

    def usdt_in_your_orders(self) -> Decimal:
        """What your own open orders may still take. Those of the bot are not in here."""
        yours = [order for order in self.orders if not order.is_ours]
        buys = [o for o in yours if o.side == "buy" and o.symbol == o.coin + QUOTE]
        spent = sum((order.left for order in yours if order.sells(QUOTE)), ZERO)
        return spent + sum((_cost(o, self._price_of(o.symbol)) for o in buys), ZERO)

    def _price_of(self, symbol: str) -> Decimal:
        """Only for an order at the market price. 0 when the pair does not count."""
        return self.prices[symbol].ask if symbol in self.prices else ZERO


@dataclass(frozen=True)
class OpenShort:
    """What is left of a short."""

    symbol: str
    # Coins that it sold and will buy back.
    coins: Decimal
    # The most USDT that buying them back can take.
    needs: Decimal


@dataclass(frozen=True)
class Pending:
    """An order that opens a position and has no result yet. It counts as filled, at the price that
    is the worst for your limits."""

    strategy_id: int
    symbol: str
    side: PositionSide
    quantity: Decimal
    # What the coins are worth, for a long with its fee.
    value: Decimal
    # The USDT that it takes: all of that for a long, and for a short the most that buying it back
    # can take. What the sale brings may be in your balance already.
    takes: Decimal


@dataclass(frozen=True)
class PairNow:
    """One pair that counts: your coins, its open positions, and what open orders may still buy."""

    symbol: str
    owned: Decimal
    free: Decimal
    price: Decimal
    # Of the coins that you own, those of all open longs.
    in_longs: Decimal
    # What all open shorts sold and will buy back. You do not own these now.
    in_shorts: Decimal
    # By every open order, also by the stop-losses and take-profits of shorts.
    buying: Decimal
    # Only for coins that are not counted yet: by orders of yours, and by new longs.
    buying_usdt: Decimal
    # More than Binance's smallest order, or a short. So it counts for the most open positions.
    counts: bool

    @property
    def coin(self) -> str:
        return coin_of(self.symbol)

    @property
    def value(self) -> Decimal:
        return self.owned * self.price

    @property
    def shorts_usdt(self) -> Decimal:
        return self.in_shorts * self.price

    @property
    def used(self) -> Decimal:
        """What is compared with the maximum per coin.

        The coins that a short sold still count, because it will buy them back.
        """
        return self.value + self.shorts_usdt + self.buying_usdt

    @property
    def yours(self) -> Decimal:
        """Coins that no long bought."""
        return self.owned - self.in_longs


@dataclass(frozen=True)
class Overview:
    """Your account, as every limit sees it."""

    at: datetime
    # USDT that a new position can take. What the open shorts need is not in here.
    free: Decimal
    # The most that buying back all open shorts can take.
    for_shorts: Decimal
    # All USDT.
    usdt: Decimal
    pairs: Mapping[str, PairNow] = field(default_factory=dict)

    @property
    def equity(self) -> Decimal:
        return self.usdt + sum((each.value for each in self.pairs.values()), ZERO)

    @property
    def exposure(self) -> Decimal:
        return sum((each.used for each in self.pairs.values()), ZERO)

    @property
    def shorts_usdt(self) -> Decimal:
        return sum((each.shorts_usdt for each in self.pairs.values()), ZERO)

    def others_open(self, symbol: str) -> int:
        """Different coins that you have or are about to have, without this one."""
        return sum(1 for each in self.pairs.values() if each.symbol != symbol and each.counts)


def overview(
    view: View,
    longs: Mapping[str, Decimal],
    shorts: Sequence[OpenShort],
    smallest_values: Mapping[str, Decimal],
    pending: Sequence[Pending] = (),
) -> Overview:
    """`longs` are the coins of all open longs, for each pair."""
    pairs = {}
    for symbol in sorted(view.pairs):
        coin, price = coin_of(symbol), view.prices[symbol].bid
        waiting = [o for o in view.orders if o.side == "buy" and o.coin == coin]
        expected = [order for order in pending if order.symbol == symbol]
        buys = [order for order in expected if order.side == "long"]
        in_shorts = sum((short.coins for short in shorts if short.symbol == symbol), ZERO)
        in_shorts += sum((order.quantity for order in expected if order.side == "short"), ZERO)
        buying = sum((order.left for order in waiting), ZERO)
        buying += sum((order.quantity for order in buys), ZERO)
        buying_usdt = sum((_cost(o, price) for o in waiting if not o.is_ours), ZERO)
        buying_usdt += sum((order.value for order in buys), ZERO)
        owned = view.owned(coin)
        worth = owned * price + buying_usdt
        pairs[symbol] = PairNow(
            symbol=symbol,
            owned=owned,
            free=view.free(coin),
            price=price,
            in_longs=longs.get(symbol, ZERO),
            in_shorts=in_shorts,
            buying=buying,
            buying_usdt=buying_usdt,
            counts=in_shorts > 0 or worth > smallest_values.get(symbol, ZERO),
        )
    usdt, for_shorts = view.owned(QUOTE), sum((short.needs for short in shorts), ZERO)
    # Binance may lock USDT for the stop-loss of a short, or not. This is right in both cases.
    free = min(view.free(QUOTE), usdt - view.usdt_in_your_orders() - for_shorts)
    return Overview(
        at=view.at,
        free=free - sum((order.takes for order in pending), ZERO),
        for_shorts=for_shorts,
        usdt=usdt,
        pairs=pairs,
    )


def _cost(order: OpenOrder, price: Decimal) -> Decimal:
    """An order of yours can be priced in another coin than USDT. Then today's price counts."""
    in_usdt = order.symbol.endswith(QUOTE) and order.price > 0
    return order.left * (order.price if in_usdt else price)


_AMOUNTS = (
    "owned",
    "free",
    "price",
    "in_longs",
    "in_shorts",
    "buying",
    "buying_usdt",
)


def to_save(seen: Overview) -> dict[str, Any]:
    """For the pages. Numbers are text, so that no digit gets lost."""
    return {
        "at": seen.at.isoformat(),
        "free": _text(seen.free),
        "for_shorts": _text(seen.for_shorts),
        "usdt": _text(seen.usdt),
        "equity": _text(seen.equity),
        "exposure": _text(seen.exposure),
        "pairs": [
            {
                "symbol": each.symbol,
                "counts": each.counts,
                **{name: _text(getattr(each, name)) for name in _AMOUNTS},
            }
            for each in seen.pairs.values()
        ],
    }


def from_saved(saved: Mapping[str, Any]) -> Overview:
    return Overview(
        at=datetime.fromisoformat(saved["at"]),
        free=Decimal(saved["free"]),
        for_shorts=Decimal(saved["for_shorts"]),
        usdt=Decimal(saved["usdt"]),
        pairs={
            row["symbol"]: PairNow(
                symbol=row["symbol"],
                counts=row["counts"],
                **{name: Decimal(row[name]) for name in _AMOUNTS},
            )
            for row in saved["pairs"]
        },
    )


def _text(amount: Decimal) -> str:
    return f"{amount:f}"
