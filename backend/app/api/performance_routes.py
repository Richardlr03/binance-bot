"""What your portfolio is worth, how it got there, and how your trading went."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.amounts import Exact, Rounded
from app.api.deps import CurrentDatabase, CurrentSettings, require_account, require_sign_in
from app.core.db import one_moment
from app.engine.results import Results, by_strategy
from app.portfolio import performance, results
from app.portfolio.coins import USDT
from app.portfolio.models import (
    Balance,
    ExchangeAccount,
    FigureGap,
    FigureGapKind,
    Figures,
    PortfolioSnapshot,
)
from app.portfolio.performance import Change, Latest, Period, Unit
from app.portfolio.results import Source, Statistics
from app.strategies.interface import PositionSide

public = APIRouter(prefix="/api")
private = APIRouter(prefix="/api", dependencies=[Depends(require_sign_in)])

# More coins than this cannot be told apart in a chart.
COINS_IN_CHART = 6
POINTS_IN_CHART = 120


class DaySummary(BaseModel):
    """How things stood at the end of a day. Apart from the value, all of it since the beginning."""

    day: date
    portfolio_value: Rounded
    net_invested: Rounded
    realised: Rounded
    unrealised: Rounded
    rewards: Rounded
    withdrawn_gains: Rounded
    withdrawal_fees: Rounded
    overall_return: Rounded
    fees_paid: Rounded
    trades: int
    complete: bool


class Holding(BaseModel):
    asset: str
    quantity: Exact
    price: Exact | None
    value: Rounded
    # Without what open shorts got for the coins that they sold.
    cost: Rounded
    # Also of the open shorts.
    unrealised: Rounded
    share: Rounded
    # How many coins they sold and will buy back, and how much they got.
    in_shorts: Exact
    shorts_entry: Rounded


class Missing(BaseModel):
    """Something that is missing in the figures, for each coin and kind."""

    kind: FigureGapKind
    asset: str
    from_day: date
    to_day: date | None
    quantity: Exact | None


class Mismatch(BaseModel):
    """Coins of which your history leads to another amount than you have."""

    coins: list[str]
    value: Rounded


class FiguresState(BaseModel):
    # False while something new still has to be counted.
    up_to_date: bool
    # On Binance's clock. The figures include everything up to this moment.
    as_of: datetime | None
    worked_out_at: datetime | None
    prices_done: int
    prices_total: int | None
    error: str | None


class Dashboard(BaseModel):
    figures: FiguresState
    # Empty until the figures were worked out for the first time.
    today: DaySummary | None
    # Empty as well while you have nothing but USDT.
    prices_at: datetime | None
    holdings: list[Holding]
    # USDT in Spot that is not locked in an order.
    available: Exact
    missing: list[Missing]
    # Empty when everything adds up, or when it is too little to matter.
    mismatch: Mismatch | None


def _summary(day: PortfolioSnapshot) -> DaySummary:
    return DaySummary(
        day=day.day,
        portfolio_value=day.value,
        net_invested=performance.net_invested(day),
        realised=day.realised,
        unrealised=day.unrealised,
        rewards=day.rewards,
        withdrawn_gains=day.withdrawn_gains,
        withdrawal_fees=day.withdrawal_fees,
        overall_return=performance.overall_return(day),
        fees_paid=day.trading_fees,
        trades=day.trades,
        complete=day.complete,
    )


@private.get("/dashboard")
def dashboard(settings: CurrentSettings, database: CurrentDatabase) -> Dashboard:
    with one_moment(database) as db:
        account = require_account(db, settings)
        state = db.get(Figures, account.id)
        now = performance.latest(db, account)
        wrong = performance.mismatch(db, account, now) if now else None
        available = db.scalar(
            select(Balance.free).where(
                Balance.account_id == account.id, Balance.wallet == "spot", Balance.asset == USDT
            )
        )
        return Dashboard(
            figures=FiguresState(
                up_to_date=state is not None and state.wanted == state.done,
                as_of=state.as_of if state else None,
                worked_out_at=state.worked_out_at if state else None,
                prices_done=state.prices_done if state else 0,
                prices_total=state.prices_total if state else None,
                error=state.error if state else None,
            ),
            today=_summary(now.day) if now else None,
            prices_at=now.prices_at if now and any(c.asset != USDT for c in now.coins) else None,
            holdings=[
                Holding.model_validate(coin, from_attributes=True)
                for coin in (now.coins if now else [])
            ],
            available=available or Decimal(0),
            missing=_missing(db, account.id),
            mismatch=Mismatch.model_validate(wrong, from_attributes=True) if wrong else None,
        )


@private.get("/dashboard/days")
def dashboard_days(settings: CurrentSettings, database: CurrentDatabase) -> list[DaySummary]:
    """Only changes when the figures were worked out again."""
    with one_moment(database) as db:
        account = require_account(db, settings)
        return [_summary(day) for day in performance.saved_days(db, account.id)]


def _missing(db: Session, account_id: int, period: Period | None = None) -> list[Missing]:
    """Several days with the same problem are listed once."""
    rows = db.scalars(
        select(FigureGap)
        .where(FigureGap.account_id == account_id)
        .order_by(FigureGap.kind, FigureGap.asset, FigureGap.from_day)
    )
    found: dict[tuple[str, str], Missing] = {}
    for row in rows:
        if period and (row.from_day > period.last or (row.to_day or period.last) < period.first):
            continue
        known = found.get((row.kind, row.asset))
        if known is None:
            found[row.kind, row.asset] = Missing.model_validate(row, from_attributes=True)
            continue
        known.to_day = row.to_day
        if known.quantity is not None and row.quantity is not None:
            known.quantity += row.quantity
    return list(found.values())


# --- Analytics ---


class ChangeInPeriod(BaseModel):
    put_in: Rounded
    taken_out: Rounded
    profit: Rounded
    realised: Rounded
    unrealised: Rounded
    rewards: Rounded
    withdrawn_gains: Rounded
    withdrawal_fees: Rounded
    fees_paid: Rounded
    trades: int
    growth: Rounded


class DayInPeriod(BaseModel):
    """Value and money put in as they were, and everything else since the start of the period."""

    day: date
    portfolio_value: Rounded
    net_invested: Rounded
    profit: Rounded
    realised: Rounded
    unrealised: Rounded
    growth: Rounded
    complete: bool


class Drawdown(BaseModel):
    ratio: Rounded
    high_on: date
    low_on: date


class TradeStatistics(BaseModel):
    closed: int
    wins: int
    losses: int
    win_rate: Rounded | None
    average_win: Rounded | None
    average_loss: Rounded | None
    profit_factor: Rounded | None
    average_holding_seconds: int | None


class CoinRow(BaseModel):
    asset: str
    profit: Rounded
    realised: Rounded
    unrealised: Rounded
    rewards: Rounded
    withdrawn_gains: Rounded
    withdrawal_fees: Rounded
    value: Rounded
    closed: int
    win_rate: Rounded | None


class PairRow(BaseModel):
    source: Source
    symbol: str | None
    trades: int
    volume: Rounded
    fees: Rounded
    realised: Rounded
    closed: int
    win_rate: Rounded | None


class AllocationDay(BaseModel):
    day: date
    # In the order of the coins. What is missing to 1 is everything else.
    shares: list[Rounded]


class Allocation(BaseModel):
    coins: list[str]
    days: list[AllocationDay]


class Analytics(BaseModel):
    # The whole history, and the part of it that this is about.
    first_day: date
    last_day: date
    from_day: date
    to_day: date
    prices_at: datetime
    # At the end of the day before. Together with the change it makes the value on the last day.
    value_before: Rounded
    change: ChangeInPeriod
    days: list[DayInPeriod]
    drawdown: Drawdown | None
    volume: Rounded
    trades: TradeStatistics
    # Sales of coins that came from nowhere, so that nobody knows what they had cost.
    trades_left_out: int
    coins: list[CoinRow]
    pairs: list[PairRow]
    allocation: Allocation
    missing: list[Missing]


class PeriodRow(ChangeInPeriod):
    first: date
    last: date


class CoinDay(BaseModel):
    day: date
    quantity: Exact
    price: Exact | None
    value: Rounded
    # Without what open shorts got for the coins that they sold.
    cost: Rounded
    # How many coins they sold and will buy back.
    in_shorts: Exact


class StrategyDay(BaseModel):
    day: date
    result: Rounded
    realised: Rounded
    unrealised: Rounded
    fees: Rounded
    opened: int
    closed: int
    value_open: Rounded


class StrategyResults(BaseModel):
    result: Rounded
    realised: Rounded
    # The change of what closing its open positions would bring.
    unrealised: Rounded
    fees: Rounded
    # Positions.
    opened: int
    # The oldest first. Added up, they are the figures above.
    days: list[StrategyDay]
    # Of the positions that were closed.
    trades: TradeStatistics


class SideRow(StrategyResults):
    side: PositionSide


class StrategyRow(StrategyResults):
    strategy_id: int
    name: str
    deleted: bool
    # Its longs and its shorts, as far as it had any. Together they are the figures above.
    sides: list[SideRow]


FromDay = Annotated[date | None, Query(alias="from")]
ToDay = Annotated[date | None, Query(alias="to")]


@private.get("/analytics")
def analytics(
    settings: CurrentSettings,
    database: CurrentDatabase,
    first: FromDay = None,
    last: ToDay = None,
) -> Analytics:
    with one_moment(database) as db:
        account = require_account(db, settings)
        now = _latest(db, account)
        everything = performance.all_days(db, account.id, now)
        period, before, days = _choose(everything, first, last)
        closed, left_out = results.closed_trades(db, account.id, period)
        pairs = results.by_pair(db, account.id, period, closed)
        fall = performance.largest_fall(before, days)
        shares = performance.allocation(
            db, account.id, now, period, coins=COINS_IN_CHART, points=POINTS_IN_CHART
        )
        return Analytics(
            first_day=everything[0].day,
            last_day=everything[-1].day,
            from_day=period.first,
            to_day=period.last,
            prices_at=now.prices_at,
            value_before=before.value,
            change=ChangeInPeriod(**_change(performance.change(before, days[-1]))),
            days=[
                DayInPeriod(
                    day=day.day,
                    portfolio_value=day.value,
                    net_invested=performance.net_invested(day),
                    profit=performance.change(before, day).profit,
                    realised=day.realised - before.realised,
                    unrealised=day.unrealised - before.unrealised,
                    growth=performance.growth(before, day),
                    complete=day.complete,
                )
                for day in days
            ],
            drawdown=Drawdown.model_validate(fall, from_attributes=True) if fall else None,
            volume=sum((row.volume for row in pairs), Decimal(0)),
            trades=_statistics(results.statistics(closed)),
            trades_left_out=left_out,
            coins=[
                CoinRow(
                    asset=row.asset,
                    profit=row.profit,
                    realised=row.realised,
                    unrealised=row.unrealised,
                    rewards=row.rewards,
                    withdrawn_gains=row.withdrawn_gains,
                    withdrawal_fees=row.withdrawal_fees,
                    value=row.value,
                    closed=len(row.closed),
                    win_rate=results.statistics(row.closed).win_rate,
                )
                for row in results.by_coin(db, account.id, now, period, closed)
            ],
            pairs=[
                PairRow(
                    source=row.source,
                    symbol=row.symbol,
                    trades=row.trades,
                    volume=row.volume,
                    fees=row.fees,
                    realised=row.realised,
                    closed=len(row.closed),
                    win_rate=results.statistics(row.closed).win_rate,
                )
                for row in pairs
            ],
            allocation=Allocation(
                coins=shares.coins,
                days=[AllocationDay(day=day, shares=parts) for day, parts in shares.days],
            ),
            missing=_missing(db, account.id, period),
        )


@private.get("/analytics/periods")
def periods(
    settings: CurrentSettings,
    database: CurrentDatabase,
    unit: Unit,
    first: FromDay = None,
    last: ToDay = None,
) -> list[PeriodRow]:
    """What happened in each day, week, month or year."""
    with one_moment(database) as db:
        account = require_account(db, settings)
        everything = performance.all_days(db, account.id, _latest(db, account))
        _, before, days = _choose(everything, first, last)
        return [
            PeriodRow(first=part.first, last=part.last, **_change(change))
            for part, change in performance.split(before, days, unit)
        ]


@private.get("/analytics/strategies")
def strategies(
    settings: CurrentSettings,
    database: CurrentDatabase,
    first: FromDay = None,
    last: ToDay = None,
) -> list[StrategyRow]:
    with one_moment(database) as db:
        account = require_account(db, settings)
        everything = performance.all_days(db, account.id, _latest(db, account))
        period, _, _ = _choose(everything, first, last)
        return [
            StrategyRow(
                strategy_id=row.strategy_id,
                name=row.name,
                deleted=row.deleted,
                sides=[SideRow(side=side, **_results(of)) for side, of in row.sides.items()],
                **_results(row.total),
            )
            for row in by_strategy(db, account.id, period)
        ]


@private.get("/analytics/coins/{asset}")
def coin_over_time(
    asset: str,
    settings: CurrentSettings,
    database: CurrentDatabase,
    first: FromDay = None,
    last: ToDay = None,
) -> list[CoinDay]:
    with one_moment(database) as db:
        account = require_account(db, settings)
        now = _latest(db, account)
        period, _, _ = _choose(performance.all_days(db, account.id, now), first, last)
        return [
            CoinDay(
                day=day,
                quantity=held.quantity,
                price=held.price,
                value=held.value,
                cost=held.cost,
                in_shorts=held.in_shorts,
            )
            for day, held in performance.coin_over_time(db, account.id, now, period, asset)
        ]


def _latest(db: Session, account: ExchangeAccount) -> Latest:
    now = performance.latest(db, account)
    if now is None:
        raise HTTPException(409, "Your figures were not worked out yet.")
    return now


def _choose(
    days: list[PortfolioSnapshot], first: date | None, last: date | None
) -> tuple[Period, PortfolioSnapshot, list[PortfolioSnapshot]]:
    """The days between these two, and how things stood before them."""
    chosen = [day for day in days if (first or date.min) <= day.day <= (last or date.max)]
    if not chosen:
        if first and last and first > last:
            raise HTTPException(422, "The first day is after the last one.")
        raise HTTPException(422, "Your history has nothing in this period.")
    position = days.index(chosen[0])
    before = days[position - 1] if position else performance.beginning()
    return Period(chosen[0].day, chosen[-1].day), before, chosen


def _change(change: Change) -> dict[str, Decimal | int]:
    return {
        "put_in": change.put_in,
        "taken_out": change.taken_out,
        "profit": change.profit,
        "realised": change.realised,
        "unrealised": change.unrealised,
        "rewards": change.rewards,
        "withdrawn_gains": change.withdrawn_gains,
        "withdrawal_fees": change.withdrawal_fees,
        "fees_paid": change.trading_fees,
        "trades": change.trades,
        "growth": change.growth,
    }


def _results(found: Results) -> dict[str, Any]:
    return {
        "result": found.result,
        "realised": found.realised,
        "unrealised": found.unrealised,
        "fees": found.fees,
        "opened": found.opened,
        "days": [StrategyDay.model_validate(day, from_attributes=True) for day in found.days],
        "trades": _statistics(found.statistics),
    }


def _statistics(found: Statistics) -> TradeStatistics:
    holding = found.average_holding
    return TradeStatistics(
        closed=found.closed,
        wins=found.wins,
        losses=found.losses,
        win_rate=found.win_rate,
        average_win=found.average_win,
        average_loss=found.average_loss,
        profit_factor=found.profit_factor,
        average_holding_seconds=None if holding is None else round(holding.total_seconds()),
    )
