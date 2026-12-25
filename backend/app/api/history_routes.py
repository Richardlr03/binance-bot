"""What the bot did, and exactly why: its orders, the signals it refused, and every run."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import AwareDatetime, BaseModel

from app.api.amounts import Exact, Rounded
from app.api.deps import CurrentDatabase, CurrentSettings, require_account, require_sign_in
from app.engine import history
from app.engine.history import ClosedPart, Entry, Kind, OrderStory, Outcome, RunKind, Wanted
from app.engine.history import RunRow as FoundRun
from app.engine.models import (
    Buy,
    CloseKind,
    EndedBy,
    OrderRecord,
    OrderStatus,
    Protection,
    Purpose,
    RiskDecision,
    Side,
    SignalKind,
)
from app.risk.sizing import Unit
from app.strategies.interface import Interval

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
    # Of the buys that it closed.
    result: Rounded | None
    finished_at: datetime | None


class EntryRow(BaseModel):
    at: datetime
    purpose: Purpose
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


class RunRow(BaseModel):
    id: int
    scheduled_at: datetime
    strategy_id: int
    strategy: str
    symbol: str
    # Empty when there was no answer. Then `error` says why.
    signal: SignalKind | None
    reason: str | None
    error: str | None
    refusal: str | None
    order: OrderShort | None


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
    # Free USDT.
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


class BuyDetail(BaseModel):
    quantity: Exact
    remaining: Exact
    # What one coin cost, with the fee.
    price: Rounded
    cost: Rounded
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
    cost: Rounded
    proceeds: Rounded
    fee: Rounded
    result: Rounded
    closed_at: datetime
    # The run that bought it, and the one that sold it, if it was a signal.
    bought_by: int
    sold_by: int | None


class RunDetail(BaseModel):
    """One run, from the signal over every check to what became of it."""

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
    signal: SignalKind | None
    reason: str | None
    error: str | None
    # What the signal asked for, and what the strategy showed and saw. Numbers are text.
    request: dict[str, Any] | None
    indicators: dict[str, Any] | None
    market: dict[str, Any] | None
    decision: DecisionDetail | None
    order: OrderDetail | None
    buy: BuyDetail | None
    exits: list[OrderDetail]
    closes: list[ClosedDetail]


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
            signal=run.signal,
            reason=run.reason,
            error=run.error,
            request=run.request,
            indicators=run.indicators,
            market=run.market,
            decision=_decision(found.decision) if found.decision else None,
            order=_order(found.order) if found.order else None,
            buy=_buy(found.buy) if found.buy else None,
            exits=[_order(each) for each in found.exits],
            closes=[_closed(part) for part in found.closes],
        )


def entry_row(entry: Entry) -> EntryRow:
    return EntryRow(
        at=entry.at,
        purpose=entry.purpose,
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
    refused = row.decision is not None and not row.decision.approved
    return RunRow(
        id=row.run.id,
        scheduled_at=row.run.scheduled_at,
        strategy_id=row.run.strategy_id,
        strategy=row.strategy,
        symbol=row.run.symbol,
        signal=row.run.signal,
        reason=row.run.reason,
        error=row.run.error,
        refusal=row.decision.explanation if row.decision and refused else None,
        order=_short(row.order) if row.order else None,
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


def _buy(buy: Buy) -> BuyDetail:
    return BuyDetail(
        quantity=buy.quantity,
        remaining=buy.remaining,
        price=buy.cost_usdt / buy.quantity,
        cost=buy.cost_usdt,
        fees=buy.fees_usdt,
        stop_loss=buy.stop_loss,
        take_profit=buy.take_profit,
        protection=buy.protection,
        protection_note=buy.protection_note,
        result=buy.realised_pnl,
        opened_at=buy.opened_at,
        closed_at=buy.closed_at,
    )


def _closed(part: ClosedPart) -> ClosedDetail:
    close = part.close
    return ClosedDetail(
        kind=close.kind,
        quantity=close.quantity,
        cost=close.cost_usdt,
        proceeds=close.proceeds_usdt,
        fee=close.fee_usdt,
        result=close.realised_pnl,
        closed_at=close.closed_at,
        bought_by=part.bought_by,
        sold_by=part.sold_by,
    )
