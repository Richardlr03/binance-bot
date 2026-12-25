"""What a strategy gets and what it answers. strategies/README.md explains how to write one.

A strategy only sees a snapshot. It cannot place an order, choose its size or change a limit.
Amounts and prices are `Decimal`, so that nothing is rounded by accident.
"""

from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, Literal, Self, get_args

from pydantic import AfterValidator, BaseModel, ConfigDict

type PositionSide = Literal["long", "short"]
type SignalKind = Literal["hold", "open long", "open short", "close"]
type Interval = Literal["1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "8h", "12h", "1d"]
INTERVALS: tuple[Interval, ...] = get_args(Interval.__value__)
_UNITS = {"m": timedelta(minutes=1), "h": timedelta(hours=1), "d": timedelta(days=1)}
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
# The most that Binance returns in one answer.
MOST_CANDLES = 1000
# In one answer of a strategy. Each one becomes an order of its own.
MOST_SIGNALS = 50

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
class OpenPosition:
    """A long or a short of this strategy that is still open."""

    id: int
    side: PositionSide
    # What one coin was bought or sold for when it was opened, without the fee.
    price: Amount
    # Coins: what is left of it.
    quantity: Amount
    time: datetime
    stop_loss: Amount | None
    take_profit: Amount | None


@dataclass(frozen=True)
class Snapshot:
    symbol: str
    # The moment that this run belongs to, in UTC.
    time: datetime
    candles: tuple[Candle, ...]
    price: Price
    # The oldest first.
    open_positions: tuple[OpenPosition, ...]
    # USDT for a new long. The limit for one trade can be lower.
    cash_available: Amount
    # Coins that a new short may sell: yours, without those that you protect. With 0 it cannot
    # open one.
    coins_available: Amount

    @property
    def longs(self) -> tuple[OpenPosition, ...]:
        return tuple(position for position in self.open_positions if position.side == "long")

    @property
    def shorts(self) -> tuple[OpenPosition, ...]:
        return tuple(position for position in self.open_positions if position.side == "short")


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
    """Made with `hold`, `open_long`, `open_short` or `close`."""

    kind: SignalKind
    reason: str
    # Prices. Without them, your default from the Risk management page counts, if you set one.
    stop_loss: Decimal | None = None
    take_profit: Decimal | None = None
    # What to close, and how much of it. 1 is all of it.
    position: int | None = None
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
    def open_long(
        cls,
        reason: str,
        stop_loss: Number | None = None,
        take_profit: Number | None = None,
        indicators: Mapping[str, Shown] | None = None,
    ) -> Self:
        """Buy now, because the price will rise. It becomes a position of its own, next to those
        that are open. The bot works out how much."""
        return cls._open("open long", reason, stop_loss, take_profit, indicators)

    @classmethod
    def open_short(
        cls,
        reason: str,
        stop_loss: Number | None = None,
        take_profit: Number | None = None,
        indicators: Mapping[str, Shown] | None = None,
    ) -> Self:
        """Sell now, because the price will fall, and buy back later. It never touches a long.

        It needs a stop-loss, which is above the price: from here, or your default.
        """
        return cls._open("open short", reason, stop_loss, take_profit, indicators)

    @classmethod
    def close(
        cls,
        reason: str,
        position: OpenPosition | int,
        fraction: Number = 1,
        indicators: Mapping[str, Shown] | None = None,
    ) -> Self:
        """Exactly this position, or a part of it. A long is sold, and a short is bought back."""
        number = position.id if isinstance(position, OpenPosition) else position
        if type(number) is not int:
            raise ValueError("position must be an open position, such as ctx.open_positions[0].")
        share = _exact("fraction", fraction)
        if share > 1:
            raise ValueError("fraction cannot be more than 1, which is all of it.")
        return cls(
            "close", reason, position=number, fraction=share, indicators=dict(indicators or {})
        )

    @classmethod
    def _open(
        cls,
        kind: SignalKind,
        reason: str,
        stop_loss: Number | None,
        take_profit: Number | None,
        indicators: Mapping[str, Shown] | None,
    ) -> Self:
        return cls(
            kind,
            reason,
            stop_loss=None if stop_loss is None else _exact("stop_loss", stop_loss),
            take_profit=None if take_profit is None else _exact("take_profit", take_profit),
            indicators=dict(indicators or {}),
        )


def in_one_answer(answer: object) -> tuple[Signal, ...]:
    """What a strategy returned: one signal, or a list of them that fit together."""
    given = (answer,) if isinstance(answer, Signal) else answer
    if not isinstance(given, list | tuple) or not all(isinstance(each, Signal) for each in given):
        raise ValueError(
            "evaluate() must return Signal.hold(...), .open_long(...), .open_short(...) or "
            ".close(...), or a list of them."
        )
    if not given:
        raise ValueError(
            'evaluate() returned an empty list. To do nothing, return Signal.hold("why").'
        )
    if len(given) > MOST_SIGNALS:
        raise ValueError(f"evaluate() cannot return more than {MOST_SIGNALS} signals.")
    if len(given) > 1 and any(signal.kind == "hold" for signal in given):
        raise ValueError("Signal.hold(...) cannot be in one list with other signals.")
    closing = [signal.position for signal in given if signal.kind == "close"]
    if len(closing) != len(set(closing)):
        raise ValueError("evaluate() cannot close the same position twice in one list.")
    return tuple(given)


class Strategy(ABC):
    """Made anew for every run, so what it should remember belongs in `ctx.memory`."""

    class Params(StrategyParams):
        """No settings."""

    def data_needed(self, params: Any) -> DataNeeded:
        """Without this method it gets no candles."""
        return DataNeeded()

    @abstractmethod
    def evaluate(self, ctx: StrategyContext[Any]) -> Signal | Sequence[Signal]:
        """One signal, or several that are carried out one after the other, in this order."""
