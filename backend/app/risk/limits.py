"""Your limits. None has a built-in value: the bot does not start until you have set them."""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any, Literal

# The limits that a strategy may tighten for itself.
type LimitName = Literal[
    "allocation_per_trade",
    "max_per_coin",
    "max_exposure",
    "min_cash_reserve",
    "max_open_positions",
    "max_daily_loss",
    "risk_per_trade",
    "max_slippage",
]


@dataclass(frozen=True)
class Limits:
    """Shares are fractions: 0.2 is 20 %."""

    # Of the free balance: of the USDT for a long, and of the coins for a short.
    allocation_per_trade: Decimal
    # Of the equity, as the next two.
    max_per_coin: Decimal
    max_exposure: Decimal
    risk_per_trade: Decimal
    # In USDT.
    min_cash_reserve: Decimal
    # Different coins at the same time.
    max_open_positions: int
    # Of the equity at the beginning of the day.
    max_daily_loss: Decimal
    # Of the current price, as the two below.
    max_slippage: Decimal
    default_stop_loss: Decimal | None = None
    default_take_profit: Decimal | None = None
    # Per coin, how many of your own a short never sells.
    protected: Mapping[str, Decimal] = field(default_factory=dict)

    def tightened(self, own: Mapping[str, Any]) -> "Limits":
        """With a strategy's own limits. Whichever is tighter counts, so none can loosen."""
        changes: dict[str, Any] = {}
        for name, value in own.items():
            general = getattr(self, name)
            limit = type(general)(value)
            changes[name] = (
                max(general, limit) if name == "min_cash_reserve" else min(general, limit)
            )
        return replace(self, **changes)

    def allows_more_than(self, before: "Limits") -> bool:
        """Whether anything is looser than it was. That asks for your authenticator code."""
        return (
            before.tightened({name: getattr(self, name) for name in LIMIT_NAMES})
            != replace(before, **{name: getattr(self, name) for name in LIMIT_NAMES})
            or self._less_stop_loss(before)
            or any(
                self.protected.get(coin, Decimal(0)) < amount
                for coin, amount in before.protected.items()
            )
        )

    def _less_stop_loss(self, before: "Limits") -> bool:
        if before.default_stop_loss is None:
            return False
        return self.default_stop_loss is None or self.default_stop_loss > before.default_stop_loss


LIMIT_NAMES: tuple[LimitName, ...] = LimitName.__value__.__args__
