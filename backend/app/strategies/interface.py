"""What a strategy gets and what it answers. strategies/README.md explains how to write one.

A strategy only sees a snapshot. It cannot place an order, choose its size or change a limit.
Amounts and prices are `Decimal`, so that nothing is rounded by accident.
"""

from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, Literal, Self, get_args

from pydantic import AfterValidator, BaseModel, ConfigDict

type Interval = Literal["1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "8h", "12h", "1d"]
INTERVALS: tuple[Interval, ...] = get_args(Interval.__value__)
_UNITS = {"m": timedelta(minutes=1), "h": timedelta(hours=1), "d": timedelta(days=1)}
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
# The most that Binance returns in one answer.
MOST_CANDLES = 1000

type Number = Decimal | int | float
# What a strategy may show next to its answer.
type Shown = Number | str | bool | None


def _tidied(number: Decimal) -> Decimal:
    """3815.1100 becomes 3815.11, because a strategy may write it in its reason."""
    written = f"{number:f}"
    return Decimal(written.rstrip("0").rstrip(".")) if "." in written else number


type Amount = Annotated[Decimal, AfterValidator(_tidied)]


def length(interval: Interval) -> timedelta:
    return int(interval[:-1]) * _UNITS[interval[-1]]


def last_full(moment: datetime, every: Interval) -> datetime:
    """The last full interval, such as the last full hour, in UTC."""
    return moment - (moment - _EPOCH) % length(every)


def next_full(moment: datetime, every: Interval) -> datetime:
    return last_full(moment, every) + length(every)


class StrategyParams(BaseModel):
    """The settings of a strategy. Each one becomes a field on the Strategies page."""

    model_config = ConfigDict(extra="forbid", frozen=True, validate_default=True)


@dataclass(frozen=True)
class DataNeeded:
    """Closed candles of the pair: how long each one is, and how many."""

    candles: Interval | None = None
    count: int = 0

    def __post_init__(self) -> None:
        if self.candles is None:
            if self.count:
                raise ValueError('Say how long the candles are, such as candles="1h".')
        elif self.candles not in INTERVALS:
            raise ValueError(f"candles must be one of {', '.join(INTERVALS)}.")
        elif not 1 <= self.count <= MOST_CANDLES:
            raise ValueError(f"count must be between 1 and {MOST_CANDLES}.")


@dataclass(frozen=True)
class Candle:
    open_time: datetime
    open: Amount
    high: Amount
    low: Amount
    close: Amount
    volume: Amount


@dataclass(frozen=True)
class Price:
    # The best price that somebody pays, and the best one that somebody asks for.
    bid: Amount
    ask: Amount
    # Of the last trade.
    last: Amount
    # In seconds.
    age: float


@dataclass(frozen=True)
class OpenBuy:
    """A buy of this strategy that is still open."""

    id: int
    # What one coin cost, with the fee.
    price: Amount
    # What is left of it.
    quantity: Amount
    time: datetime
    stop_loss: Amount | None
    take_profit: Amount | None


@dataclass(frozen=True)
class Holding:
    """Coins that this strategy may sell."""

    bought: Amount
    # Coins that no strategy bought, without the amount that you protect.
    already_held: Amount


@dataclass(frozen=True)
class Snapshot:
    symbol: str
    # The moment that this run belongs to, in UTC.
    time: datetime
    candles: tuple[Candle, ...]
    price: Price
    open_buys: tuple[OpenBuy, ...]
    holding: Holding
    # What this strategy may still spend, in USDT. The limit for one trade can be lower.
    cash_available: Amount


@dataclass(frozen=True)
class StrategyContext[Params: StrategyParams](Snapshot):
    params: Params
    # Yours to change. What is in it after the run is there again at the next one.
    memory: dict[str, Any]


def _exact(name: str, value: Number) -> Decimal:
    try:
        number = value if isinstance(value, Decimal) else Decimal(str(value))
    except InvalidOperation:
        raise ValueError(f"{name} must be a number.") from None
    if not number.is_finite() or number <= 0:
        raise ValueError(f"{name} must be more than 0.")
    return number


@dataclass(frozen=True)
class Signal:
    """Made with `hold`, `buy` or `sell`."""

    kind: Literal["hold", "buy", "sell"]
    reason: str
    # Prices. Without them, your default from the Risk management page counts, if you set one.
    stop_loss: Decimal | None = None
    take_profit: Decimal | None = None
    # What to sell: these buys, or a share of everything it may sell.
    buys: tuple[int, ...] | None = None
    fraction: Decimal | None = None
    indicators: Mapping[str, Shown] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.reason, str) or not self.reason.strip():
            raise ValueError("Give a reason, so that you can see later why the bot did this.")

    @classmethod
    def hold(cls, reason: str, indicators: Mapping[str, Shown] | None = None) -> Self:
        """Do nothing."""
        return cls("hold", reason, indicators=dict(indicators or {}))

    @classmethod
    def buy(
        cls,
        reason: str,
        stop_loss: Number | None = None,
        take_profit: Number | None = None,
        indicators: Mapping[str, Shown] | None = None,
    ) -> Self:
        """The bot works out how much. Every buy is a new one, next to those that are open."""
        return cls(
            "buy",
            reason,
            stop_loss=None if stop_loss is None else _exact("stop_loss", stop_loss),
            take_profit=None if take_profit is None else _exact("take_profit", take_profit),
            indicators=dict(indicators or {}),
        )

    @classmethod
    def sell(
        cls,
        reason: str,
        buys: Iterable[OpenBuy | int] | None = None,
        fraction: Number | None = None,
        indicators: Mapping[str, Shown] | None = None,
    ) -> Self:
        """Either `buys`, to close exactly those, or `fraction`, where 1 is everything."""
        if (buys is None) == (fraction is None):
            raise ValueError("Say what to sell: either buys=[...] or fraction=...")
        if buys is not None:
            numbers = tuple(dict.fromkeys(b.id if isinstance(b, OpenBuy) else b for b in buys))
            if not numbers or not all(type(number) is int for number in numbers):
                raise ValueError("buys must be a list of open buys, such as ctx.open_buys.")
            return cls("sell", reason, buys=numbers, indicators=dict(indicators or {}))
        share = _exact("fraction", fraction or 0)
        if share > 1:
            raise ValueError("fraction cannot be more than 1, which is everything.")
        return cls("sell", reason, fraction=share, indicators=dict(indicators or {}))


class Strategy(ABC):
    """Made anew for every run, so what it should remember belongs in `ctx.memory`."""

    class Params(StrategyParams):
        """No settings."""

    def data_needed(self, params: Any) -> DataNeeded:
        """Without this method it gets no candles."""
        return DataNeeded()

    @abstractmethod
    def evaluate(self, ctx: StrategyContext[Any]) -> Signal: ...
