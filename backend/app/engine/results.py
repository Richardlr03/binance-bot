"""How every strategy did in a period, day by day, and with longs and shorts apart."""

from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Self

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.engine.models import Position, StrategyDay, StrategyRecord
from app.portfolio.performance import Period
from app.portfolio.results import ClosedTrade, Statistics, statistics
from app.risk.rules import coin_of
from app.strategies.interface import PositionSide

ZERO = Decimal(0)
DAY = timedelta(days=1)


@dataclass
class DayResult:
    day: date
    # Of what was closed.
    realised: Decimal = ZERO
    # The change of what is still open. Together with the realised part it is the result.
    unrealised: Decimal = ZERO
    fees: Decimal = ZERO
    opened: int = 0
    closed: int = 0
    # The coins of the positions that were open at the end of the day: those that longs had, and
    # those that shorts will buy back.
    value_open: Decimal = ZERO

    @property
    def result(self) -> Decimal:
        return self.realised + self.unrealised

    def add(self, other: Self) -> None:
        self.realised += other.realised
        self.unrealised += other.unrealised
        self.fees += other.fees
        self.opened += other.opened
        self.closed += other.closed
        self.value_open += other.value_open


@dataclass
class Results:
    """Of the longs of a strategy, of its shorts, or of both."""

    # Only days on which it had something open or did something. The oldest first.
    days: list[DayResult] = field(default_factory=list)
    closed: list[ClosedTrade] = field(default_factory=list)

    @property
    def realised(self) -> Decimal:
        return sum((day.realised for day in self.days), ZERO)

    @property
    def unrealised(self) -> Decimal:
        return sum((day.unrealised for day in self.days), ZERO)

    @property
    def result(self) -> Decimal:
        return self.realised + self.unrealised

    @property
    def fees(self) -> Decimal:
        return sum((day.fees for day in self.days), ZERO)

    @property
    def opened(self) -> int:
        return sum(day.opened for day in self.days)

    @property
    def statistics(self) -> Statistics:
        """Of the positions that were closed in the period, each with its whole result."""
        return statistics(self.closed)


@dataclass(frozen=True)
class StrategyResult:
    strategy_id: int
    name: str
    deleted: bool
    # Only the ones that it had in the period.
    sides: dict[PositionSide, Results]

    @property
    def total(self) -> Results:
        days: dict[date, DayResult] = {}
        for side in self.sides.values():
            for day in side.days:
                days.setdefault(day.day, DayResult(day.day)).add(day)
        return Results(
            days=[days[day] for day in sorted(days)],
            closed=[trade for side in self.sides.values() for trade in side.closed],
        )


def by_strategy(db: Session, account_id: int, period: Period) -> list[StrategyResult]:
    """Those that did something in the period, the best one first."""
    found: dict[tuple[int, PositionSide], Results] = defaultdict(Results)
    rows = db.scalars(
        select(StrategyDay)
        .where(
            StrategyDay.account_id == account_id,
            # The day before says what the open positions had gained by then.
            StrategyDay.day.between(period.first - DAY, period.last),
        )
        .order_by(StrategyDay.day)
    )
    # A strategy can trade several pairs.
    days: dict[tuple[int, PositionSide], dict[date, DayResult]] = defaultdict(dict)
    for row in rows:
        of_day = days[row.strategy_id, row.side].setdefault(row.day, DayResult(row.day))
        of_day.add(
            DayResult(
                row.day,
                row.realised_pnl,
                row.unrealised_pnl,
                row.fees_usdt,
                row.opened,
                row.closed,
                row.value_open,
            )
        )
    for key, of_side in days.items():
        for day, result in of_side.items():
            if day >= period.first:
                # A day without a row had nothing open at its end, and so nothing to gain.
                before = of_side.get(day - DAY, DayResult(day - DAY)).unrealised
                change = result.unrealised - before
                found[key].days.append(replace(result, unrealised=change))
    begins, ends = _midnight(period.first), _midnight(period.last + DAY)
    for position in db.scalars(
        select(Position)
        .where(
            Position.account_id == account_id,
            Position.closed_at >= begins,
            Position.closed_at < ends,
        )
        .order_by(Position.closed_at, Position.id)
    ):
        assert position.closed_at is not None  # noqa: S101
        symbol, held = position.symbol, position.closed_at - position.opened_at
        found[position.strategy_id, position.side].closed.append(
            ClosedTrade("pair", symbol, coin_of(symbol), position.realised_pnl, held)
        )
    strategies = db.scalars(
        select(StrategyRecord).where(StrategyRecord.id.in_({number for number, _ in found}))
    )
    results = [
        StrategyResult(
            strategy.id,
            strategy.name,
            strategy.archived_at is not None,
            {side: found[strategy.id, side] for side in _SIDES if (strategy.id, side) in found},
        )
        for strategy in strategies
    ]
    return sorted(results, key=lambda each: (-each.total.result, each.name.lower()))


_SIDES: tuple[PositionSide, ...] = ("long", "short")


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time(0), UTC)
