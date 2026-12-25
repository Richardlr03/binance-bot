"""What the engine can ask for, and what counts as a clear answer.

An order is always one of the three kinds below. Whoever sends them has to follow `Sender`:
demo_orders.py does for Demo Trading, and the live module will in Phase 5.
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol

from app.binance.errors import BinanceProblem, KeyRefused, RequestRefused, SlowDown
from app.engine.models import Side

# How long an order stays valid, in milliseconds. After that Binance refuses it, so one that got
# stuck on the way can never be carried out later.
VALID_FOR = 5_000


@dataclass(frozen=True)
class FillNow:
    """Fills at once, at this price or better. Binance cancels what does not fill."""

    client_id: str
    symbol: str
    side: Side
    quantity: Decimal
    price: Decimal


@dataclass(frozen=True)
class StopLoss:
    """Waits on Binance. Trades at the market price once the price has reached `stop_price`.

    That is below the price for a long, which it sells, and above it for a short, which it buys
    back.
    """

    client_id: str
    symbol: str
    side: Side
    quantity: Decimal
    stop_price: Decimal


@dataclass(frozen=True)
class TakeProfit:
    """Waits on Binance, and trades at this price or better."""

    client_id: str
    symbol: str
    side: Side
    quantity: Decimal
    price: Decimal


@dataclass(frozen=True)
class Both:
    """When one of the two starts to fill, Binance cancels the other."""

    client_id: str
    stop_loss: StopLoss
    take_profit: TakeProfit


type NewOrder = FillNow | StopLoss | TakeProfit


class Sender(Protocol):
    """Sends every request exactly once. A failure is raised, and never tried again here."""

    def place(self, order: NewOrder) -> dict[str, Any]: ...

    def place_both(self, both: Both) -> dict[str, Any]: ...

    def cancel(self, symbol: str, order_id: int) -> dict[str, Any]: ...

    def cancel_both(self, symbol: str, list_id: int) -> dict[str, Any]: ...

    def try_out(self, order: NewOrder) -> None:
        """Lets Binance check an order without carrying it out. Shows whether the key may trade."""


def is_clear_no(problem: BinanceProblem) -> bool:
    """Whether Binance certainly did not do it. In every other case it may have.

    An error on Binance's side can hide an order that was carried out. So can an answer that got
    lost, and one that cannot be read.
    """
    if isinstance(problem, RequestRefused):
        # Binance's own codes are negative. Anything else came from something in between.
        has_code = isinstance(problem.code, int) and problem.code < 0
        # Then an order with this ID is there already.
        return has_code and "duplicate order" not in str(problem).lower()
    return isinstance(problem, KeyRefused | SlowDown)
