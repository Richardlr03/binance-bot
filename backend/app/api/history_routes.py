"""What the bot did, and exactly why: its orders, the signals it refused, the positions it closed,
and every run."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import AwareDatetime, BaseModel

from app.api.amounts import Exact, Rounded
from app.api.deps import CurrentDatabase, CurrentSettings, require_account, require_sign_in
from app.engine import history
from app.engine.history import (
    ClosedPart,
    ClosedPosition,
    Entry,
    Kind,
    OrderStory,
    Outcome,
    RunKind,
    SignalStory,
    Wanted,
)
from app.engine.history import RunRow as FoundRun
from app.engine.history import SignalRow as FoundSignal
from app.engine.models import (
    CloseKind,
    EndedBy,
    OrderRecord,
    OrderStatus,
    Position,
    Protection,
    Purpose,
    RiskDecision,
    Side,
)
from app.risk.rules import coin_of
from app.risk.sizing import Unit
from app.strategies.interface import Interval, PositionSide, SignalKind

public = APIRouter(prefix="/api")
private = APIRouter(prefix="/api", dependencies=[Depends(require_sign_in)])

type WantedPage = Annotated[int, Query(alias="page", ge=1, le=1_000_000)]


class OrderShort(BaseModel):
    status: OrderStatus
    # Why it was rejected, or what else there is to say about how it ended.
    status_reason: str | None
    ended_by: EndedBy | None
    quantity: Exact
    executed_quantity: Exact
    limit_price: Exact | None
    stop_price: Exact | None
    average_price: Rounded | None
    value: Rounded
    # Of what it closed.
    result: Rounded | None
    finished_at: datetime | None


class EntryRow(BaseModel):
    # Only tells the rows apart.
    id: str
    at: datetime
    purpose: Purpose
    # Of the position that it is about. Empty when a strategy wanted to close one that it never had.
    side: PositionSide | None
    strategy_id: int
    strategy: str
    symbol: str
    run_id: int
    reason: str | None
    # Why your limits did not let it through. Then there is no order.
    refusal: str | None
    order: OrderShort | None
    fees: Rounded | None


class EntryList(BaseModel):
    total: int
    page_size: int
    rows: list[EntryRow]


class SignalRow(BaseModel):
    kind: SignalKind
    # Of the position that it is about.
    side: PositionSide | None
    reason: str
    # Why your limits did not let it through.
    refusal: str | None
    # Without one and without a refusal, the run ended before its turn, or it only wanted to hold.
    order: OrderShort | None


class RunRow(BaseModel):
    id: int
    scheduled_at: datetime
    strategy_id: int
    strategy: str
    symbol: str
    # In the order of the strategy. Empty when there was no answer.
    signals: list[SignalRow]
    # Why there was no answer, or why not all of it was carried out.
    error: str | None


class RunList(BaseModel):
    total: int
    page_size: int
    rows: list[RunRow]


class Step(BaseModel):
    at: datetime
    status: OrderStatus
    note: str | None


class Trade(BaseModel):
    at: datetime
    # As text, because it can be too long for a number in a browser.
    number: str
    price: Exact
    quantity: Exact
    value: Rounded
    fee: Exact
    fee_asset: str
    fee_usdt: Rounded


class OrderDetail(OrderShort):
    purpose: Purpose
    side: Side
    # The bot's own ID of the order, and Binance's.
    client_order_id: str
    binance_order_id: str | None
    then_stop_loss: Exact | None
    then_take_profit: Exact | None
    # All USDT.
    balance_before: Rounded | None
    balance_after: Rounded | None
    sent_at: datetime
    fees: Rounded
    steps: list[Step]
    trades: list[Trade]


class CheckRow(BaseModel):
    rule: str
    ok: bool
    unit: Unit | None
    limit: Exact | None
    actual: Exact | None
    note: str | None


class DecisionDetail(BaseModel):
    approved: bool
    explanation: str
    limiting_rule: str | None
    checks: list[CheckRow]


class PositionDetail(BaseModel):
    id: int
    side: PositionSide
    # The run that opened it.
    opened_by: int | None
    quantity: Exact
    remaining: Exact
    # What one coin was bought or sold for, without the fee.
    entry_price: Rounded
    # What it cost with the fee, or what selling it brought after the fee.
    entry: Rounded
    fees: Rounded
    stop_loss: Exact | None
    take_profit: Exact | None
    protection: Protection
    protection_note: str | None
    result: Rounded
    opened_at: datetime
    closed_at: datetime | None


class ClosedDetail(BaseModel):
    kind: CloseKind
    quantity: Exact
    # This part of what it was opened for, and what the coins were sold or bought back for.
    entry: Rounded
    exit: Rounded
    fee: Rounded
    result: Rounded
    closed_at: datetime
    # The run of the signal that closed it, if it was one.
    closed_by: int | None


class SignalDetail(BaseModel):
    kind: SignalKind
    side: PositionSide | None
    reason: str
    # What it asked for, and what the strategy showed next to it. Numbers are text.
    request: dict[str, Any] | None
    indicators: dict[str, Any] | None
    decision: DecisionDetail | None
    order: OrderDetail | None
    # The one that it opened or closed.
    position: PositionDetail | None
    # Only of a signal that opened one: the orders that protected or ended it.
    exits: list[OrderDetail]
    # How the position that it opened was closed, or what this signal closed.
    closes: list[ClosedDetail]


class RunDetail(BaseModel):
    """One run, from its signals over every check to what became of them."""

    id: int
    strategy_id: int
    strategy: str
    file: str
    version: int
    run_every: Interval
    parameters: dict[str, Any]
    symbol: str
    scheduled_at: datetime
    started_at: datetime
    error: str | None
    # What the strategy saw. Numbers are text.
    market: dict[str, Any] | None
    signals: list[SignalDetail]


class ClosedRow(BaseModel):
    id: int
    side: PositionSide
    # The run that opened it.
    run_id: int
    strategy_id: int
    strategy: str
    symbol: str
    coin: str
    opened_at: datetime
    closed_at: datetime
    quantity: Exact
    # What one coin was bought and sold for on average, without the fees.
    entry_price: Rounded
    exit_price: Rounded | None
    # What it cost with the fee, or what selling it brought after the fee.
    entry: Rounded
    fees: Rounded
    result: Rounded
    ended_by: list[CloseKind]


class ClosedList(BaseModel):
    total: int
    page_size: int
    rows: list[ClosedRow]


@private.get("/bot/orders")
def orders(
    settings: CurrentSettings,
    database: CurrentDatabase,
    strategy: int | None = None,
    symbol: Annotated[str | None, Query(max_length=30)] = None,
    kind: Kind | None = None,
    outcome: Outcome | None = None,
    since: AwareDatetime | None = None,
    until: AwareDatetime | None = None,
    page: WantedPage = 1,
) -> EntryList:
    wanted = Wanted(strategy, symbol, kind, outcome, since, until)
    with database() as db:
        account = require_account(db, settings)
        found = history.entries(db, account.id, wanted, page)
        return EntryList(
            total=found.total,
            page_size=history.PAGE_SIZE,
            rows=[entry_row(entry) for entry in found.rows],
        )


@private.get("/bot/positions/closed")
def closed_positions(
    settings: CurrentSettings,
    database: CurrentDatabase,
    strategy: int | None = None,
    side: PositionSide | None = None,
    page: WantedPage = 1,
) -> ClosedList:
    with database() as db:
        account = require_account(db, settings)
        found = history.closed_positions(db, account.id, strategy, side, page)
        return ClosedList(
            total=found.total,
            page_size=history.PAGE_SIZE,
            rows=[_closed_row(row) for row in found.rows],
        )


@private.get("/bot/runs")
def runs(
    settings: CurrentSettings,
    database: CurrentDatabase,
    strategy: int,
    symbol: Annotated[str | None, Query(max_length=30)] = None,
    kind: RunKind | None = None,
    page: WantedPage = 1,
) -> RunList:
    with database() as db:
        account = require_account(db, settings)
        found = history.runs(db, account.id, strategy, symbol, kind, page)
        return RunList(
            total=found.total,
            page_size=history.PAGE_SIZE,
            rows=[run_row(row) for row in found.rows],
        )


@private.get("/bot/runs/{run_id}")
def one_run(run_id: int, settings: CurrentSettings, database: CurrentDatabase) -> RunDetail:
    with database() as db:
        account = require_account(db, settings)
        found = history.story(db, account.id, run_id)
        if found is None:
            raise HTTPException(404, "The bot has no run with this number.")
        run = found.run
        return RunDetail(
            id=run.id,
            strategy_id=found.strategy.id,
            strategy=found.strategy.name,
            file=found.strategy.file,
            version=found.version.number,
            run_every=found.version.run_every,
            parameters=found.version.parameters,
            symbol=run.symbol,
            scheduled_at=run.scheduled_at,
            started_at=run.started_at,
            error=run.error,
            market=run.market,
            signals=[_signal(each) for each in found.signals],
        )


def entry_row(entry: Entry) -> EntryRow:
    return EntryRow(
        id=entry.id,
        at=entry.at,
        purpose=entry.purpose,
        side=entry.side,
        strategy_id=entry.strategy_id,
        strategy=entry.strategy,
        symbol=entry.symbol,
        run_id=entry.run_id,
        reason=entry.reason,
        refusal=entry.refusal,
        order=_short(entry.order) if entry.order else None,
        fees=entry.fees,
    )


def run_row(row: FoundRun) -> RunRow:
    return RunRow(
        id=row.run.id,
        scheduled_at=row.run.scheduled_at,
        strategy_id=row.run.strategy_id,
        strategy=row.strategy,
        symbol=row.run.symbol,
        signals=[_signal_row(each) for each in row.signals],
        error=row.run.error,
    )


def _signal_row(row: FoundSignal) -> SignalRow:
    refused = row.decision is not None and not row.decision.approved
    return SignalRow(
        kind=row.signal.kind,
        side=row.side,
        reason=row.signal.reason,
        refusal=row.decision.explanation if row.decision and refused else None,
        order=_short(row.order) if row.order else None,
    )


def _signal(told: SignalStory) -> SignalDetail:
    return SignalDetail(
        kind=told.signal.kind,
        side=told.side,
        reason=told.signal.reason,
        request=told.signal.request,
        indicators=told.signal.indicators,
        decision=_decision(told.decision) if told.decision else None,
        order=_order(told.order) if told.order else None,
        position=_position(told.position, told.opened_by) if told.position else None,
        exits=[_order(each) for each in told.exits],
        closes=[_closed(part) for part in told.closes],
    )


def _short(order: OrderRecord) -> OrderShort:
    executed = order.executed_quantity
    return OrderShort(
        status=order.status,
        status_reason=order.status_reason,
        ended_by=order.ended_by,
        quantity=order.requested_quantity,
        executed_quantity=executed,
        limit_price=order.limit_price,
        stop_price=order.stop_price,
        average_price=order.executed_usdt / executed if executed else None,
        value=order.executed_usdt,
        result=order.realised_pnl,
        finished_at=order.finished_at,
    )


def _order(told: OrderStory) -> OrderDetail:
    order = told.order
    return OrderDetail(
        **_short(order).model_dump(),
        purpose=order.purpose,
        side=order.side,
        client_order_id=order.client_order_id,
        binance_order_id=str(order.binance_order_id) if order.binance_order_id else None,
        then_stop_loss=order.then_stop_loss,
        then_take_profit=order.then_take_profit,
        balance_before=order.balance_before,
        balance_after=order.balance_after,
        sent_at=order.sent_at,
        fees=sum((fill.fee_usdt for fill in told.fills), Decimal(0)),
        steps=[
            Step.model_validate(
                {"at": event.occurred_at, "status": event.to_status, "note": event.note}
            )
            for event in told.events
        ],
        trades=[
            Trade(
                at=fill.occurred_at,
                number=str(fill.binance_trade_id),
                price=fill.price,
                quantity=fill.quantity,
                value=fill.value_usdt,
                fee=fill.fee,
                fee_asset=fill.fee_asset,
                fee_usdt=fill.fee_usdt,
            )
            for fill in told.fills
        ],
    )


def _decision(decision: RiskDecision) -> DecisionDetail:
    return DecisionDetail(
        approved=decision.approved,
        explanation=decision.explanation,
        limiting_rule=decision.limiting_rule,
        checks=[CheckRow.model_validate(check) for check in decision.checks],
    )


def _position(position: Position, opened_by: int | None) -> PositionDetail:
    return PositionDetail(
        id=position.id,
        side=position.side,
        opened_by=opened_by,
        quantity=position.quantity,
        remaining=position.remaining,
        entry_price=position.entry_price,
        entry=position.entry_usdt,
        fees=position.fees_usdt,
        stop_loss=position.stop_loss,
        take_profit=position.take_profit,
        protection=position.protection,
        protection_note=position.protection_note,
        result=position.realised_pnl,
        opened_at=position.opened_at,
        closed_at=position.closed_at,
    )


def _closed(part: ClosedPart) -> ClosedDetail:
    close = part.close
    return ClosedDetail(
        kind=close.kind,
        quantity=close.quantity,
        entry=close.entry_usdt,
        exit=close.exit_usdt,
        fee=close.fee_usdt,
        result=close.realised_pnl,
        closed_at=close.closed_at,
        closed_by=part.closed_by,
    )


def _closed_row(row: ClosedPosition) -> ClosedRow:
    position = row.position
    assert position.closed_at is not None  # noqa: S101
    return ClosedRow(
        id=position.id,
        side=position.side,
        run_id=row.run_id,
        strategy_id=position.strategy_id,
        strategy=row.strategy,
        symbol=position.symbol,
        coin=coin_of(position.symbol),
        opened_at=position.opened_at,
        closed_at=position.closed_at,
        quantity=position.quantity,
        entry_price=position.entry_price,
        exit_price=row.exit_price,
        entry=position.entry_usdt,
        fees=position.fees_usdt,
        result=position.realised_pnl,
        ended_by=row.ended_by,
    )
