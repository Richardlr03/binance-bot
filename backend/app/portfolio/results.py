"""How your trading went in a period: closed trades, and results by coin and by pair.

A trade is a Spot order that was filled, at least in part, or a convert. It closes when it sells a
coin, because then its result is known. Selling money, such as USDT for another coin, is not that.
When the bot opens a short, the result is known when it buys the coins back.
"""

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from sqlalchemy import ColumnElement, and_, case, func, or_, select
from sqlalchemy.orm import Session

from app.portfolio.coins import MONEY
from app.portfolio.models import Figures, LedgerEntry, LotDisposal, SnapshotAsset, Transaction
from app.portfolio.performance import Latest, Period
from app.portfolio.profit import SWAPS

# What a result comes from when it is not from an order on a trading pair.
type Source = Literal["pair", "convert", "other exchange", "fees", "rewards"]

NOTHING = Decimal(0)
TRADES = ("trade", "convert")
CLOSING = ("sale", "short")
# What the coins had cost. For a short, it is always known what selling them had brought.
IS_KNOWN = or_(LotDisposal.lot_number.is_not(None), LotDisposal.kind == "short")


@dataclass(frozen=True)
class ClosedTrade:
    source: Source
    symbol: str | None
    asset: str
    gain: Decimal
    held: timedelta


@dataclass(frozen=True)
class Statistics:
    """Everything is None when there are no trades to say it about."""

    closed: int
    wins: int
    losses: int
    average_win: Decimal | None
    average_loss: Decimal | None
    # What the winning trades brought for each USDT that the others lost.
    profit_factor: Decimal | None
    average_holding: timedelta | None

    @property
    def win_rate(self) -> Decimal | None:
        return Decimal(self.wins) / self.closed if self.closed else None


def statistics(trades: Collection[ClosedTrade]) -> Statistics:
    wins = [trade.gain for trade in trades if trade.gain > 0]
    losses = [trade.gain for trade in trades if trade.gain < 0]
    won, lost = sum(wins, NOTHING), sum(losses, NOTHING)
    held = sum((trade.held for trade in trades), timedelta())
    return Statistics(
        closed=len(trades),
        wins=len(wins),
        losses=len(losses),
        average_win=won / len(wins) if wins else None,
        average_loss=lost / len(losses) if losses else None,
        profit_factor=won / -lost if losses else None,
        average_holding=held / len(trades) if trades else None,
    )


def closed_trades(db: Session, account_id: int, period: Period) -> tuple[list[ClosedTrade], int]:
    """And how many are left out, because nothing shows what their coins had cost."""
    # Binance can fill one order in many trades, and one sale can take coins from many lots.
    one_trade = func.coalesce(LotDisposal.order_id, LotDisposal.transaction_id)
    quantity = func.sum(LotDisposal.quantity)
    rows = db.execute(
        select(
            LotDisposal.symbol,
            LotDisposal.asset,
            func.sum(LotDisposal.realised_pnl),
            func.sum(LotDisposal.held_seconds * LotDisposal.quantity) / quantity,
            func.bool_and(IS_KNOWN),
        )
        .join(Transaction, Transaction.id == LotDisposal.transaction_id)
        .where(
            _in_period(account_id, period),
            LotDisposal.kind.in_(CLOSING),
            LotDisposal.asset.not_in(MONEY),
            Transaction.type.in_(TRADES),
        )
        .group_by(LotDisposal.symbol, LotDisposal.asset, Transaction.type, one_trade)
    )
    found, left_out = [], 0
    for symbol, asset, gain, seconds, is_known in rows:
        if is_known:
            held = timedelta(seconds=float(seconds or 0))
            found.append(ClosedTrade("pair" if symbol else "convert", symbol, asset, gain, held))
        else:
            left_out += 1
    return found, left_out


# --- By trading pair ---


@dataclass
class PairResult:
    source: Source
    # Only for a trading pair.
    symbol: str | None
    trades: int = 0
    volume: Decimal = NOTHING
    fees: Decimal = NOTHING
    realised: Decimal = NOTHING
    closed: list[ClosedTrade] = field(default_factory=list)


def by_pair(
    db: Session, account_id: int, period: Period, closed: Iterable[ClosedTrade]
) -> list[PairResult]:
    """The largest volume first. Together they make up all fees and all realised profit."""
    found: dict[tuple[Source, str | None], PairResult] = {}

    def result(source: Source, symbol: str | None) -> PairResult:
        return found.setdefault((source, symbol), PairResult(source, symbol))

    # What happened after your balances were read counts from the next sync on, as in all figures.
    as_of = select(Figures.as_of).where(Figures.account_id == account_id).scalar_subquery()
    is_included = and_(Transaction.account_id == account_id, Transaction.occurred_at <= as_of)

    # An order counts when it was filled for the first time.
    begun_at = func.min(Transaction.occurred_at).label("begun_at")
    one_trade = func.coalesce(Transaction.order_id, -Transaction.id)
    orders = (
        select(Transaction.type, Transaction.symbol, begun_at)
        .where(is_included, Transaction.type.in_(TRADES))
        .group_by(Transaction.type, Transaction.symbol, one_trade)
        .subquery()
    )
    counts = db.execute(
        select(orders.c.type, orders.c.symbol, func.count())
        .where(orders.c.begun_at >= period.begin, orders.c.begun_at < period.end)
        .group_by(orders.c.type, orders.c.symbol)
    )
    for event, symbol, number in counts:
        result(_source(event, symbol), symbol).trades += number

    worth = func.abs(LedgerEntry.usdt_value)
    exchanges = db.execute(
        select(
            Transaction.type,
            Transaction.symbol,
            func.coalesce(func.sum(worth).filter(LedgerEntry.role == "received"), NOTHING),
            func.coalesce(func.sum(worth).filter(LedgerEntry.role == "fee"), NOTHING),
        )
        .join(LedgerEntry, LedgerEntry.transaction_id == Transaction.id)
        .where(
            is_included,
            Transaction.type.in_(SWAPS),
            Transaction.occurred_at >= period.begin,
            Transaction.occurred_at < period.end,
        )
        .group_by(Transaction.type, Transaction.symbol)
    )
    for event, symbol, volume, fees in exchanges:
        row = result(_source(event, symbol), symbol)
        row.fees += fees
        row.volume += volume if event in TRADES else NOTHING

    gains = db.execute(
        select(
            LotDisposal.kind,
            Transaction.type,
            LotDisposal.symbol,
            func.sum(LotDisposal.realised_pnl),
        )
        .outerjoin(Transaction, Transaction.id == LotDisposal.transaction_id)
        .where(_in_period(account_id, period), LotDisposal.kind.in_((*CLOSING, "fee", "reward")))
        .group_by(LotDisposal.kind, Transaction.type, LotDisposal.symbol)
    )
    for kind, sold_by, symbol, realised in gains:
        if kind in CLOSING:
            result(_source(sold_by, symbol), symbol).realised += realised
        else:
            # A coin that you pay with has its own gain or loss since you got it.
            result("fees" if kind == "fee" else "rewards", None).realised += realised
    for trade in closed:
        result(trade.source, trade.symbol).closed.append(trade)
    return sorted(
        found.values(), key=lambda row: (row.symbol is None, -row.volume, row.symbol or row.source)
    )


def _source(kind: str | None, symbol: str | None) -> Source:
    if symbol is not None:
        return "pair"
    return "convert" if kind == "convert" else "other exchange"


# --- By coin ---


@dataclass
class CoinResult:
    asset: str
    realised: Decimal = NOTHING
    # How much more or less than at the beginning of the period.
    unrealised: Decimal = NOTHING
    rewards: Decimal = NOTHING
    withdrawn_gains: Decimal = NOTHING
    withdrawal_fees: Decimal = NOTHING
    # At the end of the period.
    value: Decimal = NOTHING
    closed: list[ClosedTrade] = field(default_factory=list)

    @property
    def profit(self) -> Decimal:
        return (
            self.realised
            + self.unrealised
            + self.rewards
            + self.withdrawn_gains
            - self.withdrawal_fees
        )


def by_coin(
    db: Session, account_id: int, now: Latest, period: Period, closed: Iterable[ClosedTrade]
) -> list[CoinResult]:
    """The largest profit first. Together they make up the whole profit of the period."""
    found: dict[str, CoinResult] = {}

    def result(asset: str) -> CoinResult:
        return found.setdefault(asset, CoinResult(asset))

    is_withdrawn = LotDisposal.kind.in_(("withdrawal", "withdrawal fee"))
    gains = db.execute(
        select(LotDisposal.asset, is_withdrawn, func.sum(LotDisposal.realised_pnl))
        .where(_in_period(account_id, period))
        .group_by(LotDisposal.asset, is_withdrawn)
    )
    for asset, withdrawn, gain in gains:
        if withdrawn:
            result(asset).withdrawn_gains += gain
        else:
            result(asset).realised += gain

    # The same distinction as in profit.py, where something comes in or goes out by itself.
    is_reward = or_(
        Transaction.type == "reward",
        and_(Transaction.type == "earn", LedgerEntry.amount < 0),
    )
    is_fee = and_(~is_reward, LedgerEntry.role == "fee")
    others = db.execute(
        select(
            LedgerEntry.asset,
            func.coalesce(func.sum(case((is_reward, LedgerEntry.usdt_value))), NOTHING),
            func.coalesce(func.sum(case((is_fee, -LedgerEntry.usdt_value))), NOTHING),
        )
        .join(Transaction, Transaction.id == LedgerEntry.transaction_id)
        .where(
            Transaction.account_id == account_id,
            Transaction.type.not_in(SWAPS),
            Transaction.occurred_at >= period.begin,
            Transaction.occurred_at < period.end,
            LedgerEntry.role != "moved",
            or_(is_reward, is_fee),
        )
        .group_by(LedgerEntry.asset)
    )
    for asset, rewards, fees in others:
        result(asset).rewards += rewards
        result(asset).withdrawal_fees += fees

    first_day = period.begin.date() - timedelta(days=1)
    for asset, (value, cost) in _worth_on(db, account_id, now, first_day).items():
        result(asset).unrealised -= value - cost
    for asset, (value, cost) in _worth_on(db, account_id, now, period.last).items():
        result(asset).unrealised += value - cost
        result(asset).value = value
    for trade in closed:
        result(trade.asset).closed.append(trade)
    return sorted(found.values(), key=lambda row: (-row.profit, row.asset))


def _worth_on(
    db: Session, account_id: int, now: Latest, day: date
) -> Mapping[str, tuple[Decimal, Decimal]]:
    """The value and the cost of every coin at the end of a day."""
    if day == now.day.day:
        return {coin.asset: (coin.value, coin.cost) for coin in now.coins}
    rows = db.execute(
        select(SnapshotAsset.asset, SnapshotAsset.value, SnapshotAsset.cost).where(
            SnapshotAsset.account_id == account_id, SnapshotAsset.day == day
        )
    )
    return {asset: (value, cost) for asset, value, cost in rows}


def _in_period(account_id: int, period: Period) -> ColumnElement[bool]:
    return and_(
        LotDisposal.account_id == account_id,
        LotDisposal.occurred_at >= period.begin,
        LotDisposal.occurred_at < period.end,
    )
