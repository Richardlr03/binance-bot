"""How every strategy did in a period, day by day."""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.engine.models import Buy, StrategyDay, StrategyRecord
from app.portfolio.performance import Period
from app.portfolio.results import ClosedTrade, Statistics, statistics
from app.risk.rules import coin_of

ZERO = Decimal(0)
DAY = timedelta(days=1)


@dataclass(frozen=True)
class DayResult:
    day: date
    # Of what was sold.
    realised: Decimal
    # The change of what was not sold yet. Together with the realised part it is the result.
    unrealised: Decimal
    fees: Decimal
    opened: int
    closed: int
    # Of the open buys at the end of the day.
    value_held: Decimal

    @property
    def result(self) -> Decimal:
        return self.realised + self.unrealised


@dataclass
class StrategyResult:
    strategy_id: int
    name: str
    deleted: bool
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
    def fees(self) -> Decimal:
        return sum((day.fees for day in self.days), ZERO)

    @property
    def opened(self) -> int:
        return sum(day.opened for day in self.days)

    @property
    def statistics(self) -> Statistics:
        """Of the buys that were closed in the period, each with its whole result."""
        return statistics(self.closed)


def by_strategy(db: Session, account_id: int, period: Period) -> list[StrategyResult]:
    """Those that did something in the period, the best one first."""
    found: dict[int, StrategyResult] = {}
    names = {row.id: row for row in db.scalars(select(StrategyRecord))}

    def of(strategy_id: int) -> StrategyResult:
        strategy = names[strategy_id]
        return found.setdefault(
            strategy_id,
            StrategyResult(strategy_id, strategy.name, deleted=strategy.archived_at is not None),
        )

    rows = db.execute(
        select(
            StrategyDay.strategy_id,
            StrategyDay.day,
            func.sum(StrategyDay.realised_pnl),
            func.sum(StrategyDay.unrealised_pnl),
            func.sum(StrategyDay.fees_usdt),
            func.sum(StrategyDay.opened_buys),
            func.sum(StrategyDay.closed_buys),
            func.sum(StrategyDay.value_held),
        )
        .where(
            StrategyDay.account_id == account_id,
            # The day before says what the open buys had gained by then.
            StrategyDay.day.between(period.first - DAY, period.last),
        )
        .group_by(StrategyDay.strategy_id, StrategyDay.day)
        .order_by(StrategyDay.day)
    )
    before: dict[int, tuple[date, Decimal]] = defaultdict(lambda: (date.min, ZERO))
    for strategy_id, day, realised, unrealised, fees, opened, closed, held in rows:
        # A day without a row had nothing open at its end, and so nothing to gain.
        last_day, last = before[strategy_id]
        change = unrealised - (last if last_day == day - DAY else ZERO)
        before[strategy_id] = day, unrealised
        if day >= period.first:
            of(strategy_id).days.append(
                DayResult(day, realised, change, fees, opened, closed, held)
            )
    begins, ends = _midnight(period.first), _midnight(period.last + DAY)
    for buy in db.scalars(
        select(Buy).where(
            Buy.account_id == account_id, Buy.closed_at >= begins, Buy.closed_at < ends
        )
    ):
        assert buy.closed_at is not None  # noqa: S101
        held_for = buy.closed_at - buy.opened_at
        of(buy.strategy_id).closed.append(
            ClosedTrade("pair", buy.symbol, coin_of(buy.symbol), buy.realised_pnl, held_for)
        )
    return sorted(
        found.values(), key=lambda each: (-(each.realised + each.unrealised), each.name.lower())
    )


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time(0), UTC)
