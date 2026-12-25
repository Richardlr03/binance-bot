"""What the bot did and why: its orders, the signals it refused, the positions it closed, and
every run. It only reads."""

from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal

from sqlalchemy import BigInteger, ColumnElement, Select, cast, func, null, select, union_all
from sqlalchemy.orm import Session

from app.engine.models import (
    UNFINISHED,
    CloseKind,
    Evaluation,
    Fill,
    OrderEvent,
    OrderRecord,
    OrderStatus,
    Position,
    PositionClose,
    Purpose,
    RiskDecision,
    SignalRecord,
    StrategyRecord,
    StrategyVersion,
)
from app.strategies.interface import PositionSide

ZERO = Decimal(0)
PAGE_SIZE = 50

type Outcome = Literal["open", "filled", "not filled", "rejected"]
type Kind = Literal["open long", "open short", "close", "stop-loss", "take-profit"]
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

    # Such as "order 7" or "refusal 12".
    id: str
    at: datetime
    purpose: Purpose
    # Of the position that it is about. Empty when a strategy wanted to close one that it never had.
    side: PositionSide | None
    strategy_id: int
    strategy: str
    symbol: str
    # The run that led to it. A stop-loss belongs to the run that opened the position.
    run_id: int
    order: OrderRecord | None
    # Why the strategy wanted it. Empty for a stop-loss or take-profit, which come with opening.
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
    match wanted.kind:
        case None:
            pass
        case "open long" | "open short":
            side = "buy" if wanted.kind == "open long" else "sell"
            conditions += [OrderRecord.purpose == "open", OrderRecord.side == side]
        case "close":
            conditions.append(OrderRecord.purpose.in_(("close", "unprotected")))
        case waiting:
            conditions.append(OrderRecord.purpose == waiting)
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
        conditions.append(SignalRecord.kind == wanted.kind)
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
        .join(SignalRecord, SignalRecord.id == RiskDecision.signal_id)
        .join(Evaluation, Evaluation.id == SignalRecord.evaluation_id)
        .where(*conditions)
    )


def _entries(db: Session, numbers: Sequence[tuple[int | None, int | None]]) -> list[Entry]:
    orders = _by_id(db, OrderRecord, [order_id for order_id, _ in numbers if order_id])
    decisions = _decisions_of(db, orders.values())
    own = [decision_id for _, decision_id in numbers if decision_id]
    refusals = _by_id(db, RiskDecision, own)
    behind = {decision.signal_id for decision in (*decisions.values(), *refusals.values())}
    signals = _by_id(db, SignalRecord, behind)
    runs = _by_id(db, Evaluation, {signal.evaluation_id for signal in signals.values()})
    names = _names(db, {run.strategy_id for run in runs.values()})
    sides = sides_of(db, [signals[decision.signal_id] for decision in refusals.values()])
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
            signal = signals[decisions[order_id].signal_id]
            found.append(
                Entry(
                    id=f"order {order.id}",
                    at=order.created_at,
                    purpose=order.purpose,
                    side=order.position_side,
                    strategy_id=order.strategy_id,
                    strategy=names[order.strategy_id],
                    symbol=order.symbol,
                    run_id=signal.evaluation_id,
                    order=order,
                    reason=signal.reason if order.decision_id is not None else None,
                    fees=fees.get(order_id),
                )
            )
        elif decision_id is not None:
            decision = refusals[decision_id]
            signal = signals[decision.signal_id]
            run = runs[signal.evaluation_id]
            found.append(
                Entry(
                    id=f"refusal {decision.id}",
                    at=decision.created_at,
                    purpose="close" if signal.kind == "close" else "open",
                    side=sides.get(signal.id),
                    strategy_id=run.strategy_id,
                    strategy=names[run.strategy_id],
                    symbol=run.symbol,
                    run_id=run.id,
                    order=None,
                    reason=signal.reason,
                    refusal=decision.explanation,
                )
            )
    return found


def _decisions_of(db: Session, orders: Collection[OrderRecord]) -> dict[int, RiskDecision]:
    """For every order, the decision that led to it. An order that protects a position follows from
    the decision to open it."""
    wanted = {order.id: order.decision_id for order in orders if order.decision_id is not None}
    protecting = {
        order.id: order.position_id
        for order in orders
        if order.decision_id is None and order.position_id is not None
    }
    openings = {
        position_id: decision_id
        for position_id, decision_id in db.execute(
            select(Position.id, RiskDecision.id)
            .join(OrderRecord, OrderRecord.id == Position.order_id)
            .join(RiskDecision, RiskDecision.id == OrderRecord.decision_id)
            .where(Position.id.in_(set(protecting.values())))
        )
    }
    wanted |= {order_id: openings[position_id] for order_id, position_id in protecting.items()}
    decisions = _by_id(db, RiskDecision, set(wanted.values()))
    return {order_id: decisions[decision_id] for order_id, decision_id in wanted.items()}


def _position_of(signal: SignalRecord) -> int | None:
    """The one that a strategy wanted to close."""
    return (signal.request or {}).get("position") if signal.kind == "close" else None


def sides_of(db: Session, signals: Collection[SignalRecord]) -> dict[int, PositionSide]:
    """Whether each signal is about a long or a short."""
    closing = {number for signal in signals if (number := _position_of(signal))}
    known = {
        position_id: side
        for position_id, side in db.execute(
            select(Position.id, Position.side).where(Position.id.in_(closing))
        )
    }
    sides: dict[int, PositionSide] = {}
    for signal in signals:
        if signal.kind == "open long":
            sides[signal.id] = "long"
        elif signal.kind == "open short":
            sides[signal.id] = "short"
        elif (side := known.get(_position_of(signal) or 0)) is not None:
            sides[signal.id] = side
    return sides


# --- Closed positions ---


@dataclass(frozen=True)
class ClosedPosition:
    position: Position
    strategy: str
    # The run that opened it.
    run_id: int
    # What one coin was sold or bought back for on average, without the fee. Empty when there was
    # no trade.
    exit_price: Decimal | None
    # In the order in which it happened, each one once.
    ended_by: Sequence[CloseKind]


@dataclass(frozen=True)
class ClosedPositions:
    total: int
    rows: list[ClosedPosition]


def closed_positions(
    db: Session,
    account_id: int,
    strategy_id: int | None = None,
    side: PositionSide | None = None,
    page: int = 1,
) -> ClosedPositions:
    """The last one first."""
    conditions = [Position.account_id == account_id, Position.closed_at.is_not(None)]
    if strategy_id is not None:
        conditions.append(Position.strategy_id == strategy_id)
    if side is not None:
        conditions.append(Position.side == side)
    total = db.scalar(select(func.count()).select_from(Position).where(*conditions)) or 0
    rows = db.execute(
        select(Position, StrategyRecord.name, SignalRecord.evaluation_id)
        .join(StrategyRecord, StrategyRecord.id == Position.strategy_id)
        .join(OrderRecord, OrderRecord.id == Position.order_id)
        .join(RiskDecision, RiskDecision.id == OrderRecord.decision_id)
        .join(SignalRecord, SignalRecord.id == RiskDecision.signal_id)
        .where(*conditions)
        .order_by(Position.closed_at.desc(), Position.id.desc())
        .limit(PAGE_SIZE)
        .offset((page - 1) * PAGE_SIZE)
    ).all()
    parts: dict[int, list[PositionClose]] = defaultdict(list)
    numbers = [position.id for position, *_ in rows]
    for part in db.scalars(
        select(PositionClose)
        .where(PositionClose.position_id.in_(numbers))
        .order_by(PositionClose.closed_at, PositionClose.id)
    ):
        parts[part.position_id].append(part)
    return ClosedPositions(
        total,
        [
            ClosedPosition(
                position,
                name,
                run_id,
                _exit_price(parts[position.id]),
                _ended_by(parts[position.id]),
            )
            for position, name, run_id in rows
        ],
    )


def _exit_price(parts: Sequence[PositionClose]) -> Decimal | None:
    # These two left for what the position was opened for, whatever the price was.
    priced = [part for part in parts if part.kind not in ("leftover", "reset")]
    coins = sum((part.quantity for part in priced), ZERO)
    return sum((part.exit_usdt for part in priced), ZERO) / coins if coins else None


def _ended_by(parts: Sequence[PositionClose]) -> Sequence[CloseKind]:
    kinds = tuple(dict.fromkeys(part.kind for part in parts))
    # Almost every long ends with a rest that is too small to sell. That only explains something
    # when there is nothing else.
    return tuple(kind for kind in kinds if kind != "leftover") or kinds


# --- Runs ---


@dataclass(frozen=True)
class SignalRow:
    """One thing that a strategy wanted, and what came of it."""

    signal: SignalRecord
    # Of the position that it is about.
    side: PositionSide | None
    # Empty when the run ended before its turn.
    decision: RiskDecision | None
    order: OrderRecord | None


@dataclass(frozen=True)
class RunRow:
    run: Evaluation
    strategy: str
    # In the order of the strategy. Empty when there was no answer.
    signals: list[SignalRow]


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
        acting = select(SignalRecord.evaluation_id).where(SignalRecord.kind != "hold")
        conditions.append(Evaluation.id.in_(acting))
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
    acting = (
        select(SignalRecord.evaluation_id)
        .join(Evaluation, Evaluation.id == SignalRecord.evaluation_id)
        .where(Evaluation.account_id == account_id, SignalRecord.kind != "hold")
        .distinct()
        .order_by(SignalRecord.evaluation_id.desc())
        .limit(most)
    )
    failed = (
        select(Evaluation.id)
        .where(Evaluation.account_id == account_id, Evaluation.error.is_not(None))
        .order_by(Evaluation.id.desc())
        .limit(most)
    )
    last = sorted({*db.scalars(acting), *db.scalars(failed)}, reverse=True)[:most]
    found = _by_id(db, Evaluation, last)
    return _run_rows(db, [found[number] for number in last])


def _run_rows(db: Session, found: Sequence[Evaluation]) -> list[RunRow]:
    names = _names(db, {run.strategy_id for run in found})
    signals = db.scalars(
        select(SignalRecord)
        .where(SignalRecord.evaluation_id.in_([run.id for run in found]))
        .order_by(SignalRecord.evaluation_id, SignalRecord.number)
    ).all()
    sides = sides_of(db, signals)
    decisions = {
        row.signal_id: row
        for row in db.scalars(
            select(RiskDecision).where(RiskDecision.signal_id.in_([each.id for each in signals]))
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
    rows: dict[int, list[SignalRow]] = defaultdict(list)
    for signal in signals:
        decision = decisions.get(signal.id)
        order = orders.get(decision.id) if decision else None
        rows[signal.evaluation_id].append(SignalRow(signal, sides.get(signal.id), decision, order))
    return [RunRow(run, names[run.strategy_id], rows[run.id]) for run in found]


# --- Everything about one run ---


@dataclass(frozen=True)
class OrderStory:
    order: OrderRecord
    events: list[OrderEvent]
    fills: list[Fill]


@dataclass(frozen=True)
class ClosedPart:
    """A part of a position that was closed."""

    close: PositionClose
    # The run of the signal that closed it. A stop-loss has none.
    closed_by: int | None


@dataclass(frozen=True)
class SignalStory:
    """One signal, from the checks to what became of its position."""

    signal: SignalRecord
    side: PositionSide | None
    decision: RiskDecision | None
    order: OrderStory | None
    # The one that it opened or closed, and the run that opened it.
    position: Position | None
    opened_by: int | None
    # For one that opened a position: every order that protected or ended it without a signal.
    exits: list[OrderStory]
    # For one that opened a position, how that was closed. Otherwise what this signal closed.
    closes: list[ClosedPart]


@dataclass(frozen=True)
class Story:
    run: Evaluation
    strategy: StrategyRecord
    version: StrategyVersion
    signals: list[SignalStory]


def story(db: Session, account_id: int, run_id: int) -> Story | None:
    run = db.get(Evaluation, run_id)
    if run is None or run.account_id != account_id:
        return None
    [row] = _run_rows(db, [run])
    return Story(
        run=run,
        strategy=db.get_one(StrategyRecord, run.strategy_id),
        version=db.get_one(StrategyVersion, run.version_id),
        signals=[_signal_story(db, run, each) for each in row.signals],
    )


def _signal_story(db: Session, run: Evaluation, row: SignalRow) -> SignalStory:
    opens, order = row.signal.kind != "close", row.order
    position = None
    exits: list[OrderRecord] = []
    if opens and order is not None:
        position = db.scalar(select(Position).where(Position.order_id == order.id))
    elif not opens and (number := _position_of(row.signal)) is not None:
        found = db.get(Position, number)
        if found is not None and found.strategy_id == run.strategy_id:
            position = found
    if opens and position is not None:
        exits = list(
            db.scalars(
                select(OrderRecord)
                .where(OrderRecord.position_id == position.id, OrderRecord.decision_id.is_(None))
                .order_by(OrderRecord.id)
            )
        )
    return SignalStory(
        signal=row.signal,
        side=row.side,
        decision=row.decision,
        order=_tell(db, [order])[0] if order else None,
        position=position,
        opened_by=_opened_by(db, position) if position else None,
        exits=_tell(db, exits),
        closes=_closed_parts(db, position if opens else order),
    )


def _opened_by(db: Session, position: Position) -> int | None:
    return db.scalar(
        select(SignalRecord.evaluation_id)
        .join(RiskDecision, RiskDecision.signal_id == SignalRecord.id)
        .join(OrderRecord, OrderRecord.decision_id == RiskDecision.id)
        .where(OrderRecord.id == position.order_id)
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


def _closed_parts(db: Session, of: Position | OrderRecord | None) -> list[ClosedPart]:
    """How a position was closed, or what an order closed."""
    if of is None:
        return []
    of_this = (
        PositionClose.position_id == of.id if isinstance(of, Position) else Fill.order_id == of.id
    )
    rows = db.execute(
        select(PositionClose, SignalRecord.evaluation_id)
        .outerjoin(Fill, Fill.id == PositionClose.fill_id)
        .outerjoin(OrderRecord, OrderRecord.id == Fill.order_id)
        .outerjoin(RiskDecision, RiskDecision.id == OrderRecord.decision_id)
        .outerjoin(SignalRecord, SignalRecord.id == RiskDecision.signal_id)
        .where(of_this)
        .order_by(PositionClose.id)
    )
    return [ClosedPart(close, closed_by) for close, closed_by in rows]


def _by_id[Row: (OrderRecord, RiskDecision, SignalRecord, Evaluation)](
    db: Session, table: type[Row], numbers: Collection[int]
) -> dict[int, Row]:
    return {row.id: row for row in db.scalars(select(table).where(table.id.in_(numbers)))}


def _names(db: Session, numbers: Collection[int]) -> dict[int, str]:
    """Also of strategies that you deleted."""
    rows = db.execute(
        select(StrategyRecord.id, StrategyRecord.name).where(StrategyRecord.id.in_(numbers))
    )
    return {strategy_id: name for strategy_id, name in rows}
