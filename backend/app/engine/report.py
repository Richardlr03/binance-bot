"""What the pages show about the bot as it is now. It only reads."""

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256

from sqlalchemy import func, select, true
from sqlalchemy.orm import Session, aliased

from app.core.models import AuditEntry
from app.core.programs import is_running
from app.core.settings import AccountKind
from app.engine.models import (
    BotState,
    Buy,
    DailyRisk,
    Evaluation,
    OrderEvent,
    OrderRecord,
    RiskDecision,
    StrategyDay,
    StrategyFile,
    StrategyPair,
    StrategyRecord,
    StrategyVersion,
)
from app.engine.state import ENGINE
from app.engine.view import Overview, from_saved
from app.portfolio.connection import current_credential
from app.portfolio.models import Figures, SyncRun
from app.risk.limits import Limits
from app.risk.settings import current_limits

ZERO = Decimal(0)
DAY = timedelta(days=1)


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


def last_seen(state: BotState, account_id: int) -> Overview | None:
    """Your account at the engine's last look, unless that was at another account."""
    if state.account is None or state.account.get("account_id") != account_id:
        return None
    return from_saved(state.account)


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
class PairNow:
    pair: StrategyPair
    last_run: Evaluation | None


@dataclass(frozen=True)
class StrategyNow:
    strategy: StrategyRecord
    version: StrategyVersion
    pairs: list[PairNow]
    open_buys: int
    # What the open buys cost. The budget is compared with this.
    used: Decimal
    # Of everything it has sold so far.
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
    sums = {
        strategy_id: (count, used, realised)
        for strategy_id, count, used, realised in db.execute(
            select(
                Buy.strategy_id,
                func.count().filter(Buy.closed_at.is_(None)),
                func.sum(Buy.cost_left),
                func.sum(Buy.realised_pnl),
            )
            .where(Buy.account_id == account_id)
            .group_by(Buy.strategy_id)
        )
    }
    return [
        StrategyNow(strategy, version, pairs[strategy.id], *sums.get(strategy.id, (0, ZERO, ZERO)))
        for strategy, version in rows
    ]


def _pairs(db: Session, account_id: int | None) -> Mapping[int, list[PairNow]]:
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
    found: dict[int, list[PairNow]] = defaultdict(list)
    rows = db.execute(
        select(StrategyPair, run).outerjoin(last, true()).order_by(StrategyPair.symbol)
    )
    for pair, last_run in rows:
        found[pair.strategy_id].append(PairNow(pair, last_run))
    return found


# --- Open buys ---


@dataclass(frozen=True)
class BuyNow:
    buy: Buy
    strategy: str
    # The run that it came from.
    run_id: int
    # What one coin would bring now. Empty while the engine has not looked yet.
    price: Decimal | None

    @property
    def value(self) -> Decimal | None:
        return None if self.price is None else self.buy.remaining * self.price

    @property
    def unrealised(self) -> Decimal | None:
        return None if self.value is None else self.value - self.buy.cost_left


def open_buys(db: Session, account_id: int, seen: Overview | None) -> list[BuyNow]:
    """The newest first."""
    rows = db.execute(
        select(Buy, StrategyRecord.name, RiskDecision.evaluation_id)
        .join(StrategyRecord, StrategyRecord.id == Buy.strategy_id)
        .join(OrderRecord, OrderRecord.id == Buy.order_id)
        .join(RiskDecision, RiskDecision.id == OrderRecord.decision_id)
        .where(Buy.account_id == account_id, Buy.closed_at.is_(None))
        .order_by(Buy.id.desc())
    )
    prices = {each.symbol: each.price for each in seen.positions.values()} if seen else {}
    return [BuyNow(buy, name, run_id, prices.get(buy.symbol)) for buy, name, run_id in rows]


# --- Results and limits ---


def result_today(db: Session, account_id: int, now: datetime) -> Decimal | None:
    """What the buys of all strategies won or lost since 00:00 UTC, sold or not.

    It is unknown while the engine has not looked at an open buy since then.
    """
    today = now.date()
    by_day = {
        day: (realised, unrealised)
        for day, realised, unrealised in db.execute(
            select(
                StrategyDay.day,
                func.sum(StrategyDay.realised_pnl),
                func.sum(StrategyDay.unrealised_pnl),
            )
            .where(StrategyDay.account_id == account_id, StrategyDay.day.in_((today - DAY, today)))
            .group_by(StrategyDay.day)
        )
    }
    if today not in by_day:
        is_open = select(Buy.id).where(Buy.account_id == account_id, Buy.closed_at.is_(None))
        return None if db.scalar(is_open.limit(1)) else ZERO
    realised, unrealised = by_day[today]
    _, before = by_day.get(today - DAY, (ZERO, ZERO))
    return realised + unrealised - before


def risk_today(db: Session, account_id: int, now: datetime) -> DailyRisk | None:
    return db.get(DailyRisk, (account_id, now.date()))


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
