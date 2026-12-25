"""What the bot did and why: its orders, the signals it refused, and every run. It only reads."""

from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal

from sqlalchemy import BigInteger, ColumnElement, Select, cast, func, null, or_, select, union_all
from sqlalchemy.orm import Session

from app.engine.models import (
    UNFINISHED,
    Buy,
    BuyClose,
    Evaluation,
    Fill,
    OrderEvent,
    OrderRecord,
    OrderStatus,
    Purpose,
    RiskDecision,
    StrategyRecord,
    StrategyVersion,
)

PAGE_SIZE = 50

type Outcome = Literal["open", "filled", "not filled", "rejected"]
type Kind = Literal["buy", "sell", "stop-loss", "take-profit"]
type RunKind = Literal["signals", "problems"]

_STATUSES: Mapping[Outcome, tuple[OrderStatus, ...]] = {
    "open": UNFINISHED,
    "filled": ("filled", "partly filled"),
    "not filled": ("not filled", "cancelled", "never placed"),
    "rejected": ("rejected",),
}


@dataclass(frozen=True)
class Wanted:
    """What to look for. Everything that is empty matches."""

    strategy_id: int | None = None
    symbol: str | None = None
    kind: Kind | None = None
    outcome: Outcome | None = None
    since: datetime | None = None
    # Not included any more.
    until: datetime | None = None


# --- Orders and refused signals ---


@dataclass(frozen=True)
class Entry:
    """An order of the bot, or a signal that your limits did not let through."""

    at: datetime
    purpose: Purpose
    strategy_id: int
    strategy: str
    symbol: str
    # The run that led to it. A stop-loss belongs to the run of its buy.
    run_id: int
    order: OrderRecord | None
    # Why the strategy wanted it. Empty for a stop-loss or take-profit, which are part of a buy.
    reason: str | None
    # Why there is no order.
    refusal: str | None = None
    fees: Decimal | None = None


@dataclass(frozen=True)
class Entries:
    total: int
    rows: list[Entry]


def entries(db: Session, account_id: int, wanted: Wanted, page: int = 1) -> Entries:
    """The newest first."""
    found = union_all(_orders(account_id, wanted), _refusals(account_id, wanted)).subquery()
    total = db.scalar(select(func.count()).select_from(found)) or 0
    rows = db.execute(
        select(found.c.order_id, found.c.decision_id)
        .order_by(found.c.at.desc(), found.c.order_id.desc(), found.c.decision_id.desc())
        .limit(PAGE_SIZE)
        .offset((page - 1) * PAGE_SIZE)
    ).all()
    return Entries(total, _entries(db, [(order_id, decision_id) for order_id, decision_id in rows]))


def executed(db: Session, account_id: int, most: int) -> list[Entry]:
    """The last orders that bought or sold something."""
    numbers = db.scalars(
        select(OrderRecord.id)
        .where(OrderRecord.account_id == account_id, OrderRecord.executed_quantity > 0)
        .order_by(func.coalesce(OrderRecord.finished_at, OrderRecord.sent_at).desc())
        .limit(most)
    )
    return _entries(db, [(number, None) for number in numbers])


def _orders(account_id: int, wanted: Wanted) -> Select[datetime, int, int]:
    conditions: list[ColumnElement[bool]] = [OrderRecord.account_id == account_id]
    if wanted.strategy_id is not None:
        conditions.append(OrderRecord.strategy_id == wanted.strategy_id)
    if wanted.symbol is not None:
        conditions.append(OrderRecord.symbol == wanted.symbol)
    if wanted.kind == "sell":
        conditions.append(OrderRecord.purpose.in_(("sell", "unprotected")))
    elif wanted.kind is not None:
        conditions.append(OrderRecord.purpose == wanted.kind)
    if wanted.outcome is not None:
        conditions.append(OrderRecord.status.in_(_STATUSES[wanted.outcome]))
    if wanted.since is not None:
        conditions.append(OrderRecord.created_at >= wanted.since)
    if wanted.until is not None:
        conditions.append(OrderRecord.created_at < wanted.until)
    return select(
        OrderRecord.created_at.label("at"),
        OrderRecord.id.label("order_id"),
        cast(null(), BigInteger).label("decision_id"),
    ).where(*conditions)


def _refusals(account_id: int, wanted: Wanted) -> Select[datetime, int, int]:
    conditions: list[ColumnElement[bool]] = [
        Evaluation.account_id == account_id,
        RiskDecision.approved.is_(False),
    ]
    if wanted.strategy_id is not None:
        conditions.append(Evaluation.strategy_id == wanted.strategy_id)
    if wanted.symbol is not None:
        conditions.append(Evaluation.symbol == wanted.symbol)
    if wanted.kind is not None:
        # There is none for a stop-loss or take-profit.
        conditions.append(Evaluation.signal == wanted.kind)
    if wanted.outcome not in (None, "rejected"):
        conditions.append(RiskDecision.id.is_(None))
    if wanted.since is not None:
        conditions.append(RiskDecision.created_at >= wanted.since)
    if wanted.until is not None:
        conditions.append(RiskDecision.created_at < wanted.until)
    return (
        select(
            RiskDecision.created_at.label("at"),
            cast(null(), BigInteger).label("order_id"),
            RiskDecision.id.label("decision_id"),
        )
        .join(Evaluation, Evaluation.id == RiskDecision.evaluation_id)
        .where(*conditions)
    )


def _entries(db: Session, numbers: Sequence[tuple[int | None, int | None]]) -> list[Entry]:
    orders = _by_id(db, OrderRecord, [order_id for order_id, _ in numbers if order_id])
    decisions = _decisions_of(db, orders.values())
    own = [decision_id for _, decision_id in numbers if decision_id]
    refusals = _by_id(db, RiskDecision, own)
    behind = {decision.evaluation_id for decision in (*decisions.values(), *refusals.values())}
    runs = _by_id(db, Evaluation, behind)
    names = _names(db, {run.strategy_id for run in runs.values()})
    fees = {
        order_id: fee
        for order_id, fee in db.execute(
            select(Fill.order_id, func.sum(Fill.fee_usdt))
            .where(Fill.order_id.in_(orders))
            .group_by(Fill.order_id)
        )
    }
    found = []
    for order_id, decision_id in numbers:
        if order_id is not None:
            order = orders[order_id]
            run = runs[decisions[order_id].evaluation_id]
            found.append(
                Entry(
                    at=order.created_at,
                    purpose=order.purpose,
                    strategy_id=order.strategy_id,
                    strategy=names[order.strategy_id],
                    symbol=order.symbol,
                    run_id=run.id,
                    order=order,
                    reason=run.reason if order.decision_id is not None else None,
                    fees=fees.get(order_id),
                )
            )
        elif decision_id is not None:
            decision = refusals[decision_id]
            run = runs[decision.evaluation_id]
            found.append(
                Entry(
                    at=decision.created_at,
                    purpose="buy" if run.signal == "buy" else "sell",
                    strategy_id=run.strategy_id,
                    strategy=names[run.strategy_id],
                    symbol=run.symbol,
                    run_id=run.id,
                    order=None,
                    reason=run.reason,
                    refusal=decision.explanation,
                )
            )
    return found


def _decisions_of(db: Session, orders: Collection[OrderRecord]) -> dict[int, RiskDecision]:
    """For every order, the decision that led to it. An order that protects a buy follows from the
    decision to buy."""
    wanted = {order.id: order.decision_id for order in orders if order.decision_id is not None}
    protecting = {
        order.id: order.buy_id or order.closes[0]["buy"]
        for order in orders
        if order.decision_id is None
    }
    of_buys = {
        buy_id: decision_id
        for buy_id, decision_id in db.execute(
            select(Buy.id, RiskDecision.id)
            .join(OrderRecord, OrderRecord.id == Buy.order_id)
            .join(RiskDecision, RiskDecision.id == OrderRecord.decision_id)
            .where(Buy.id.in_(set(protecting.values())))
        )
    }
    wanted |= {order_id: of_buys[buy_id] for order_id, buy_id in protecting.items()}
    decisions = _by_id(db, RiskDecision, set(wanted.values()))
    return {order_id: decisions[decision_id] for order_id, decision_id in wanted.items()}


# --- Runs ---


@dataclass(frozen=True)
class RunRow:
    run: Evaluation
    strategy: str
    decision: RiskDecision | None
    order: OrderRecord | None


@dataclass(frozen=True)
class Runs:
    total: int
    rows: list[RunRow]


def runs(
    db: Session,
    account_id: int,
    strategy_id: int,
    symbol: str | None = None,
    kind: RunKind | None = None,
    page: int = 1,
) -> Runs:
    """Of one strategy, also those in which there was nothing to do."""
    conditions = [Evaluation.account_id == account_id, Evaluation.strategy_id == strategy_id]
    if symbol is not None:
        conditions.append(Evaluation.symbol == symbol)
    if kind == "signals":
        conditions.append(Evaluation.signal.in_(("buy", "sell")))
    elif kind == "problems":
        conditions.append(Evaluation.error.is_not(None))
    total = db.scalar(select(func.count()).select_from(Evaluation).where(*conditions)) or 0
    found = db.scalars(
        select(Evaluation)
        .where(*conditions)
        .order_by(Evaluation.scheduled_at.desc(), Evaluation.id.desc())
        .limit(PAGE_SIZE)
        .offset((page - 1) * PAGE_SIZE)
    ).all()
    return Runs(total, _run_rows(db, found))


def last_signals(db: Session, account_id: int, most: int) -> list[RunRow]:
    """Of all strategies, without the runs in which there was nothing to do."""
    found = db.scalars(
        select(Evaluation)
        .where(
            Evaluation.account_id == account_id,
            or_(Evaluation.signal.in_(("buy", "sell")), Evaluation.error.is_not(None)),
        )
        .order_by(Evaluation.id.desc())
        .limit(most)
    ).all()
    return _run_rows(db, found)


def _run_rows(db: Session, found: Sequence[Evaluation]) -> list[RunRow]:
    names = _names(db, {run.strategy_id for run in found})
    decisions = {
        row.evaluation_id: row
        for row in db.scalars(
            select(RiskDecision).where(RiskDecision.evaluation_id.in_([run.id for run in found]))
        )
    }
    orders = {
        row.decision_id: row
        for row in db.scalars(
            select(OrderRecord).where(
                OrderRecord.decision_id.in_([decision.id for decision in decisions.values()])
            )
        )
    }
    result = []
    for run in found:
        decision = decisions.get(run.id)
        order = orders.get(decision.id) if decision else None
        result.append(RunRow(run, names[run.strategy_id], decision, order))
    return result


# --- Everything about one run ---


@dataclass(frozen=True)
class OrderStory:
    order: OrderRecord
    events: list[OrderEvent]
    fills: list[Fill]


@dataclass(frozen=True)
class ClosedPart:
    """What became of a part of a buy."""

    close: BuyClose
    # The run of the buy, and the one of the signal that sold it. A stop-loss has no signal.
    bought_by: int
    sold_by: int | None


@dataclass(frozen=True)
class Story:
    run: Evaluation
    strategy: StrategyRecord
    version: StrategyVersion
    decision: RiskDecision | None
    order: OrderStory | None
    # For a buy: what it became, and the orders that protected it.
    buy: Buy | None
    exits: list[OrderStory]
    # For a buy, how it was closed. For a sale, what it closed.
    closes: list[ClosedPart]


def story(db: Session, account_id: int, run_id: int) -> Story | None:
    run = db.get(Evaluation, run_id)
    if run is None or run.account_id != account_id:
        return None
    [row] = _run_rows(db, [run])
    buy = None
    exits: list[OrderRecord] = []
    if row.order is not None:
        buy = db.scalars(select(Buy).where(Buy.order_id == row.order.id)).one_or_none()
    if buy is not None:
        about_it = OrderRecord.closes.contains([{"buy": buy.id}])
        exits = list(
            db.scalars(
                select(OrderRecord)
                .where(OrderRecord.decision_id.is_(None), about_it)
                .order_by(OrderRecord.id)
            )
        )
    told = _tell(db, [*([row.order] if row.order else []), *exits])
    return Story(
        run=run,
        strategy=db.get_one(StrategyRecord, run.strategy_id),
        version=db.get_one(StrategyVersion, run.version_id),
        decision=row.decision,
        order=told[0] if row.order else None,
        buy=buy,
        exits=told[1:] if row.order else told,
        closes=_closed_parts(db, row.order, buy),
    )


def _tell(db: Session, orders: Sequence[OrderRecord]) -> list[OrderStory]:
    numbers = [order.id for order in orders]
    events: dict[int, list[OrderEvent]] = defaultdict(list)
    for event in db.scalars(
        select(OrderEvent).where(OrderEvent.order_id.in_(numbers)).order_by(OrderEvent.id)
    ):
        events[event.order_id].append(event)
    fills: dict[int | None, list[Fill]] = defaultdict(list)
    for fill in db.scalars(select(Fill).where(Fill.order_id.in_(numbers)).order_by(Fill.id)):
        fills[fill.order_id].append(fill)
    return [OrderStory(order, events[order.id], fills[order.id]) for order in orders]


def _closed_parts(db: Session, order: OrderRecord | None, buy: Buy | None) -> list[ClosedPart]:
    if order is None:
        return []
    of_this = BuyClose.buy_id == buy.id if buy is not None else Fill.order_id == order.id
    sale = select(OrderRecord.id, OrderRecord.decision_id).subquery()
    sold_by = select(RiskDecision.id, RiskDecision.evaluation_id).subquery()
    opening = select(OrderRecord.id, OrderRecord.decision_id).subquery()
    bought_by = select(RiskDecision.id, RiskDecision.evaluation_id).subquery()
    rows = db.execute(
        select(BuyClose, bought_by.c.evaluation_id, sold_by.c.evaluation_id)
        .join(Buy, Buy.id == BuyClose.buy_id)
        .join(opening, opening.c.id == Buy.order_id)
        .join(bought_by, bought_by.c.id == opening.c.decision_id)
        .outerjoin(Fill, Fill.id == BuyClose.fill_id)
        .outerjoin(sale, sale.c.id == Fill.order_id)
        .outerjoin(sold_by, sold_by.c.id == sale.c.decision_id)
        .where(of_this)
        .order_by(BuyClose.id)
    )
    return [ClosedPart(close, bought, sold) for close, bought, sold in rows]


def _by_id[Row: (OrderRecord, RiskDecision, Evaluation)](
    db: Session, table: type[Row], numbers: Collection[int]
) -> dict[int, Row]:
    return {row.id: row for row in db.scalars(select(table).where(table.id.in_(numbers)))}


def _names(db: Session, numbers: Collection[int]) -> dict[int, str]:
    """Also of strategies that you deleted."""
    rows = db.execute(
        select(StrategyRecord.id, StrategyRecord.name).where(StrategyRecord.id.in_(numbers))
    )
    return {strategy_id: name for strategy_id, name in rows}
