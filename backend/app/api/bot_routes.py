"""The bot as it is now: whether it trades, what it holds, and what happened last."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import ColumnElement, select
from sqlalchemy.orm import Session

from app.api.amounts import Exact, Rounded
from app.api.deps import (
    ConfirmCode,
    CurrentDatabase,
    CurrentSession,
    CurrentSettings,
    Now,
    require_account,
    require_sign_in,
)
from app.api.history_routes import EntryRow, RunRow, entry_row, run_row
from app.core.db import one_moment
from app.core.models import AuditEntry
from app.core.programs import is_running
from app.engine import history, report, state
from app.engine.models import BotStatus, Protection
from app.engine.state import ENGINE
from app.portfolio.connection import current_account
from app.risk.rules import coin_of

public = APIRouter(prefix="/api")
private = APIRouter(prefix="/api", dependencies=[Depends(require_sign_in)])

SHOWN = 8
# So many entries of the log at first, and so many each time you ask for older ones.
LATEST = 12
OLDER = 30


class Code(BaseModel):
    code: SecretStr = Field(max_length=20)


class Money(BaseModel):
    """At the engine's last look at your account, with the newest prices."""

    # When these are from.
    at: datetime
    # USDT that can be spent.
    free: Exact
    equity: Rounded
    # In coins, with what open orders may still buy.
    exposure: Rounded


class OpenBuys(BaseModel):
    count: int
    cost: Rounded
    # Empty while the engine has not looked at your account yet.
    value: Rounded | None


class Bot(BaseModel):
    status: BotStatus
    # Why it was stopped.
    reason: str | None
    changed_at: datetime
    # Your name, or "engine" when it stopped by itself.
    changed_by: str
    started_at: datetime | None
    # Why there are no new orders at the moment, although it is running.
    trouble: str | None
    trouble_since: datetime | None
    program_is_running: bool
    # What has to be done before you can press Start.
    why_not_start: str | None
    last_run_at: datetime | None
    money: Money | None
    buys: OpenBuys
    # Of the buys of all strategies since 00:00 UTC, sold or not.
    result_today: Rounded | None
    # Set when the most that you want to lose in a day was reached.
    loss_limit_hit_at: datetime | None
    signals: list[RunRow]
    orders: list[EntryRow]


class LogEntry(BaseModel):
    id: int
    at: datetime
    actor: str
    severity: Literal["info", "warning", "error"]
    event: str
    # Such as the strategy, the pair and the reason.
    details: dict[str, Any]
    run_id: int | None


class Log(BaseModel):
    entries: list[LogEntry]
    has_more: bool


class HeldCoin(BaseModel):
    symbol: str
    coin: str
    owned: Exact
    price: Exact
    value: Rounded
    # By strategies. The rest is yours.
    bought: Exact
    not_bought: Exact


class OpenBuy(BaseModel):
    id: int
    run_id: int
    strategy_id: int
    strategy: str
    symbol: str
    coin: str
    opened_at: datetime
    quantity: Exact
    remaining: Exact
    # What one coin cost, with the fee.
    paid: Rounded
    price: Exact | None
    # Of what is left.
    cost: Rounded
    value: Rounded | None
    unrealised: Rounded | None
    # Of what was sold already.
    realised: Rounded
    stop_loss: Exact | None
    take_profit: Exact | None
    protection: Protection
    protection_note: str | None


class Positions(BaseModel):
    # When the prices are from.
    at: datetime | None
    buys: list[OpenBuy]
    coins: list[HeldCoin]


@private.get("/bot")
def bot(settings: CurrentSettings, database: CurrentDatabase, now: Now) -> Bot:
    with one_moment(database) as db:
        current = state.read_state(db)
        account = current_account(db, settings.binance_account)
        # Nothing of this exists before Binance was connected for the first time.
        number = account.id if account else 0
        seen = report.last_seen(db, settings.binance_account, current, number)
        buys = report.open_buys(db, number, seen)
        values = [buy.value for buy in buys]
        today = report.risk_today(db, number, now)
        return Bot(
            status=current.status,
            reason=current.reason,
            changed_at=current.changed_at,
            changed_by=current.changed_by,
            started_at=current.started_at,
            trouble=current.trouble,
            trouble_since=current.trouble_since,
            program_is_running=is_running(db, ENGINE, now),
            why_not_start=report.why_not_start(db, settings.binance_account, now),
            last_run_at=current.last_run_at,
            money=Money(at=seen.at, free=seen.free, equity=seen.equity, exposure=seen.exposure)
            if seen
            else None,
            buys=OpenBuys(
                count=len(buys),
                cost=sum((buy.buy.cost_left for buy in buys), Decimal(0)),
                value=sum((value for value in values if value is not None), Decimal(0))
                if None not in values
                else None,
            ),
            result_today=report.result_today(db, number, now, buys),
            loss_limit_hit_at=today.limit_hit_at if today else None,
            signals=[run_row(row) for row in history.last_signals(db, number, SHOWN)],
            orders=[entry_row(row) for row in history.executed(db, number, SHOWN)],
        )


@private.post("/bot/start", status_code=202)
def start(
    body: Code,
    signed_in: CurrentSession,
    settings: CurrentSettings,
    database: CurrentDatabase,
    now: Now,
    confirm: ConfirmCode,
) -> None:
    """The engine picks this up within a second, and first checks that everything is ready."""
    with database() as db:
        # Before the code, because every code works only once.
        _require_ready(db, settings, now)
    confirm(body.code.get_secret_value())
    with database.begin() as db:
        _require_ready(db, settings, now)
        state.ask_to_start(db, now, signed_in.username)


def _require_ready(db: Session, settings: CurrentSettings, now: datetime) -> None:
    current = state.read_state(db).status
    if current == "running":
        raise HTTPException(409, "The bot is running already.")
    if current == "emergency stop":
        raise HTTPException(409, "Lift the emergency stop first.")
    if why := report.why_not_start(db, settings.binance_account, now):
        raise HTTPException(409, why)


@private.post("/bot/stop", status_code=204)
def stop(signed_in: CurrentSession, database: CurrentDatabase, now: Now) -> None:
    with database.begin() as db:
        state.stop(db, now, signed_in.username, "You stopped it.")


@private.post("/bot/emergency-stop", status_code=204)
def emergency_stop(signed_in: CurrentSession, database: CurrentDatabase, now: Now) -> None:
    with database.begin() as db:
        state.emergency_stop(db, now, signed_in.username)


@private.post("/bot/emergency-stop/lift", status_code=204)
def lift_emergency_stop(
    body: Code, signed_in: CurrentSession, database: CurrentDatabase, now: Now, confirm: ConfirmCode
) -> None:
    confirm(body.code.get_secret_value())
    with database.begin() as db:
        state.lift_emergency_stop(db, now, signed_in.username)


@private.get("/bot/log")
def log(database: CurrentDatabase, before: Annotated[int | None, Query(ge=1)] = None) -> Log:
    """What the audit log says about the bot, the newest first."""
    wanted: list[ColumnElement[bool]] = [
        AuditEntry.category.in_(("bot", "strategy", "risk", "order"))
    ]
    size = LATEST
    if before is not None:
        wanted.append(AuditEntry.id < before)
        size = OLDER
    with database() as db:
        rows = db.scalars(
            select(AuditEntry).where(*wanted).order_by(AuditEntry.id.desc()).limit(size + 1)
        ).all()
        return Log(
            entries=[
                LogEntry.model_validate(
                    {
                        "id": row.id,
                        "at": row.occurred_at,
                        "actor": row.actor,
                        "severity": row.severity,
                        "event": row.event,
                        "details": row.details,
                        "run_id": row.related_ids.get("evaluation"),
                    }
                )
                for row in rows[:size]
            ],
            has_more=len(rows) > size,
        )


@private.get("/bot/positions")
def positions(settings: CurrentSettings, database: CurrentDatabase) -> Positions:
    with one_moment(database) as db:
        account = require_account(db, settings)
        seen = report.last_seen(db, account.kind, state.read_state(db), account.id)
        coins = [each for each in seen.positions.values() if each.owned > 0] if seen else []
        return Positions(
            at=seen.at if seen else None,
            buys=[
                OpenBuy(
                    id=row.buy.id,
                    run_id=row.run_id,
                    strategy_id=row.buy.strategy_id,
                    strategy=row.strategy,
                    symbol=row.buy.symbol,
                    coin=coin_of(row.buy.symbol),
                    opened_at=row.buy.opened_at,
                    quantity=row.buy.quantity,
                    remaining=row.buy.remaining,
                    paid=row.buy.cost_usdt / row.buy.quantity,
                    price=row.price,
                    cost=row.buy.cost_left,
                    value=row.value,
                    unrealised=row.unrealised,
                    realised=row.buy.realised_pnl,
                    stop_loss=row.buy.stop_loss,
                    take_profit=row.buy.take_profit,
                    protection=row.buy.protection,
                    protection_note=row.buy.protection_note,
                )
                for row in report.open_buys(db, account.id, seen)
            ],
            coins=[
                HeldCoin(
                    symbol=each.symbol,
                    coin=each.coin,
                    owned=each.owned,
                    price=each.price,
                    value=each.value,
                    bought=each.bought,
                    not_bought=max(each.not_bought, Decimal(0)),
                )
                for each in sorted(coins, key=lambda each: -each.value)
            ],
        )
