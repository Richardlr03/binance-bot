"""What the pages show about the bot as it is now. It only reads."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from hashlib import sha256

from sqlalchemy import func, select, true
from sqlalchemy.orm import Session, aliased

from app.core.models import AuditEntry
from app.core.programs import is_running
from app.core.settings import AccountKind
from app.engine.history import sides_of
from app.engine.models import (
    BotState,
    DailyRisk,
    Evaluation,
    OrderEvent,
    OrderRecord,
    Position,
    PositionClose,
    RiskDecision,
    SignalRecord,
    StrategyDay,
    StrategyFile,
    StrategyPair,
    StrategyRecord,
    StrategyVersion,
)
from app.engine.state import ENGINE
from app.engine.view import Overview, from_saved
from app.portfolio.connection import current_credential
from app.portfolio.models import Balance, Figures, SyncRun
from app.portfolio.prices import load_current
from app.risk.limits import Limits
from app.risk.rules import QUOTE
from app.risk.settings import current_limits
from app.strategies.interface import PositionSide

ZERO = Decimal(0)
DAY = timedelta(days=1)
# The engine looks at the best offer, and the newest price is that of the last trade. They hardly
# differ, but a page should not switch between them all the time. So the newest price is used unless
# it is older than the engine's by this much, because the program that reads it is not running.
MAY_BE_OLDER = timedelta(seconds=15)


def why_not_start(db: Session, kind: AccountKind, now: datetime) -> str | None:
    """What has to be done before you can press Start. The engine checks the rest."""
    if kind != "demo":
        return "On this computer, the bot only trades in Demo Trading."
    credential = current_credential(db, kind)
    if credential is None or credential.status not in ("connected", "failing"):
        return "Connect Demo Trading on the Settings page first."
    if current_limits(db) is None:
        return "Set your limits on the Risk management page first."
    if not is_running(db, ENGINE, now):
        return "The engine is not running, so nothing can start."
    return None


def last_seen(db: Session, kind: AccountKind, state: BotState, account_id: int) -> Overview | None:
    """Your account at the engine's last look, but with the newest prices.

    None when that look was at another account. This is only for the pages: before every run and
    every order, the engine reads the prices from Binance itself.
    """
    if state.account is None or state.account.get("account_id") != account_id:
        return None
    seen = from_saved(state.account)
    newest = {
        coin: price
        for coin, price in load_current(db, kind).items()
        if price.usdt is not None and price.at > seen.at - MAY_BE_OLDER
    }
    at, pairs = seen.at, dict(seen.pairs)
    for symbol, pair in seen.pairs.items():
        price = newest.get(pair.coin)
        if price is not None and price.usdt is not None:
            pairs[symbol] = replace(pair, price=price.usdt)
            at = max(at, price.at)
    return replace(seen, at=at, pairs=pairs)


def last_change(db: Session) -> str:
    """Differs from the last time when something happened that a page shows."""
    run = db.execute(
        select(SyncRun.id, SyncRun.status, SyncRun.finished_at).order_by(SyncRun.id.desc()).limit(1)
    ).first()
    # Everything that someone decides ends up in the log, and all that happens to an order.
    seen = db.execute(
        select(
            select(func.max(Figures.worked_out_at)).scalar_subquery(),
            select(func.max(AuditEntry.id)).scalar_subquery(),
            select(func.max(OrderEvent.id)).scalar_subquery(),
            select(func.max(StrategyFile.found_at)).scalar_subquery(),
            select(func.count(StrategyFile.name)).scalar_subquery(),
            select(func.count(StrategyRecord.problem)).scalar_subquery(),
            BotState.last_run_at,
            BotState.checked_at,
        )
    ).one()
    return sha256(repr((run and tuple(run), tuple(seen))).encode()).hexdigest()[:16]


# --- Strategies ---


@dataclass(frozen=True)
class LastRun:
    run: Evaluation
    # In the order of the strategy, each with what kind of position it is about. Empty when there
    # was no answer.
    signals: list[tuple[SignalRecord, PositionSide | None]]


@dataclass(frozen=True)
class TradedPair:
    pair: StrategyPair
    last_run: LastRun | None


@dataclass(frozen=True)
class StrategyNow:
    strategy: StrategyRecord
    version: StrategyVersion
    pairs: list[TradedPair]
    open_longs: int
    open_shorts: int
    # What the open positions were worth when they opened. The budget is compared with this.
    used: Decimal
    # Of everything it has closed so far.
    realised: Decimal


def strategies(db: Session, account_id: int | None) -> list[StrategyNow]:
    """All that are not deleted, by name. Without an account, none of them has done anything."""
    rows = db.execute(
        select(StrategyRecord, StrategyVersion)
        .join(
            StrategyVersion,
            (StrategyVersion.strategy_id == StrategyRecord.id)
            & (StrategyVersion.number == StrategyRecord.version),
        )
        .where(StrategyRecord.archived_at.is_(None))
        .order_by(func.lower(StrategyRecord.name))
    ).all()
    pairs = _pairs(db, account_id)
    is_open = Position.closed_at.is_(None)
    sums = {
        strategy_id: (longs, shorts, used, realised)
        for strategy_id, longs, shorts, used, realised in db.execute(
            select(
                Position.strategy_id,
                func.count().filter(is_open, Position.side == "long"),
                func.count().filter(is_open, Position.side == "short"),
                func.sum(Position.entry_left),
                func.sum(Position.realised_pnl),
            )
            .where(Position.account_id == account_id)
            .group_by(Position.strategy_id)
        )
    }
    nothing = 0, 0, ZERO, ZERO
    return [
        StrategyNow(strategy, version, pairs[strategy.id], *sums.get(strategy.id, nothing))
        for strategy, version in rows
    ]


def _pairs(db: Session, account_id: int | None) -> Mapping[int, list[TradedPair]]:
    last = (
        select(Evaluation)
        .where(
            Evaluation.strategy_id == StrategyPair.strategy_id,
            Evaluation.symbol == StrategyPair.symbol,
            Evaluation.account_id == account_id,
        )
        .order_by(Evaluation.scheduled_at.desc())
        .limit(1)
        .lateral()
    )
    run = aliased(Evaluation, last)
    rows = db.execute(
        select(StrategyPair, run).outerjoin(last, true()).order_by(StrategyPair.symbol)
    ).all()
    numbers = [last_run.id for _, last_run in rows if last_run is not None]
    given = db.scalars(
        select(SignalRecord)
        .where(SignalRecord.evaluation_id.in_(numbers))
        .order_by(SignalRecord.number)
    ).all()
    sides = sides_of(db, given)
    signals: dict[int, list[tuple[SignalRecord, PositionSide | None]]] = defaultdict(list)
    for signal in given:
        signals[signal.evaluation_id].append((signal, sides.get(signal.id)))
    found: dict[int, list[TradedPair]] = defaultdict(list)
    for pair, last_run in rows:
        ran = LastRun(last_run, signals[last_run.id]) if last_run is not None else None
        found[pair.strategy_id].append(TradedPair(pair, ran))
    return found


def coins_for_shorts(db: Session, account_id: int) -> dict[str, Decimal]:
    """The most that shorts can sell in each pair, before you choose it for a strategy.

    These are the coins in your Spot wallet that wait in no order, that no long bought and that you
    do not protect. Pairs without any are left out. Before every run, the engine asks Binance again.
    """
    longs = {
        symbol: coins
        for symbol, coins in db.execute(
            select(Position.symbol, func.sum(Position.remaining))
            .where(
                Position.account_id == account_id,
                Position.side == "long",
                Position.closed_at.is_(None),
            )
            .group_by(Position.symbol)
        )
    }
    saved = current_limits(db)
    protected = saved.limits.protected if saved else {}
    most = {}
    for balance in db.scalars(
        select(Balance).where(
            Balance.account_id == account_id, Balance.wallet == "spot", Balance.asset != QUOTE
        )
    ):
        coin, symbol = balance.asset, balance.asset + QUOTE
        yours = balance.free + balance.locked - longs.get(symbol, ZERO)
        most[symbol] = min(yours, balance.free) - protected.get(coin, ZERO)
    return {symbol: coins for symbol, coins in most.items() if coins > 0}


# --- Open positions ---


@dataclass(frozen=True)
class PositionNow:
    position: Position
    strategy: str
    # The run that opened it.
    run_id: int
    # Of one coin at this moment. Empty while the engine has not looked yet.
    price: Decimal | None

    @property
    def value(self) -> Decimal | None:
        """Of the coins that a long has, or that a short will buy back."""
        return None if self.price is None else self.position.remaining * self.price

    @property
    def unrealised(self) -> Decimal | None:
        return None if self.price is None else self.position.unrealised(self.price)


def open_positions(db: Session, account_id: int, seen: Overview | None) -> list[PositionNow]:
    """The newest first."""
    rows = db.execute(
        select(Position, StrategyRecord.name, SignalRecord.evaluation_id)
        .join(StrategyRecord, StrategyRecord.id == Position.strategy_id)
        .join(OrderRecord, OrderRecord.id == Position.order_id)
        .join(RiskDecision, RiskDecision.id == OrderRecord.decision_id)
        .join(SignalRecord, SignalRecord.id == RiskDecision.signal_id)
        .where(Position.account_id == account_id, Position.closed_at.is_(None))
        .order_by(Position.id.desc())
    )
    prices = {each.symbol: each.price for each in seen.pairs.values()} if seen else {}
    return [
        PositionNow(position, name, run_id, prices.get(position.symbol))
        for position, name, run_id in rows
    ]


# --- Results and limits ---


def result_today(
    db: Session, account_id: int, now: datetime, open_now: Sequence[PositionNow]
) -> Decimal | None:
    """What the positions of all strategies won or lost since 00:00 UTC, closed or not.

    It is unknown while the engine has not looked since then, because only after that it is certain
    what they were worth at 00:00.
    """
    today = now.date()
    closed = db.scalar(
        select(func.sum(PositionClose.realised_pnl))
        .join(Position, Position.id == PositionClose.position_id)
        .where(
            Position.account_id == account_id,
            PositionClose.closed_at >= datetime.combine(today, time(), UTC),
        )
    )
    if closed is None and not open_now:
        return ZERO
    unrealised = {
        day: amount
        for day, amount in db.execute(
            select(StrategyDay.day, func.sum(StrategyDay.unrealised_pnl))
            .where(StrategyDay.account_id == account_id, StrategyDay.day.in_((today - DAY, today)))
            .group_by(StrategyDay.day)
        )
    }
    open_results = [each.unrealised for each in open_now if each.unrealised is not None]
    if today not in unrealised or len(open_results) < len(open_now):
        return None
    return (closed or ZERO) + sum(open_results, ZERO) - unrealised.get(today - DAY, ZERO)


def risk_today(db: Session, account_id: int, now: datetime) -> DailyRisk | None:
    return db.get(DailyRisk, (account_id, now.date()))


def account_today(today: DailyRisk, seen: Overview | None) -> Decimal:
    """What your whole account won or lost since 00:00 UTC, with the prices of `seen`.

    The engine saves both at the same look, so nothing but the prices can differ.
    """
    return today.pnl + (seen.equity - today.equity if seen else ZERO)


@dataclass(frozen=True)
class InMoney:
    """What your limits come to at the moment, in USDT."""

    allocation_per_trade: Decimal
    max_per_coin: Decimal
    max_exposure: Decimal
    risk_per_trade: Decimal
    max_daily_loss: Decimal


def in_money(limits: Limits, seen: Overview, today: DailyRisk | None) -> InMoney:
    return InMoney(
        allocation_per_trade=max(seen.free, ZERO) * limits.allocation_per_trade,
        max_per_coin=seen.equity * limits.max_per_coin,
        max_exposure=seen.equity * limits.max_exposure,
        risk_per_trade=seen.equity * limits.risk_per_trade,
        max_daily_loss=(today.base_equity if today else seen.equity) * limits.max_daily_loss,
    )
