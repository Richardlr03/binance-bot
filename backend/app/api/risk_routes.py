"""Your limits, and how much of each one is used."""

from collections.abc import Mapping
from datetime import datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy.orm import Session

from app.api.amounts import Exact, Rounded
from app.api.deps import (
    ConfirmCode,
    CurrentDatabase,
    CurrentSession,
    CurrentSettings,
    Now,
    require_code,
    require_sign_in,
)
from app.core import audit
from app.core.db import one_moment
from app.engine import manage, report, state
from app.portfolio.connection import current_account
from app.risk.form import as_entered, read_limits
from app.risk.rules import coin_of
from app.risk.settings import current_limits, save_limits

public = APIRouter(prefix="/api")
private = APIRouter(prefix="/api", dependencies=[Depends(require_sign_in)])


class EnteredLimits(BaseModel):
    """As in the form: shares in percent, amounts in USDT or coins. All of it is text."""

    allocation_per_trade: str = Field(default="", max_length=100)
    max_per_coin: str = Field(default="", max_length=100)
    max_exposure: str = Field(default="", max_length=100)
    min_cash_reserve: str = Field(default="", max_length=100)
    max_open_positions: str = Field(default="", max_length=100)
    max_daily_loss: str = Field(default="", max_length=100)
    risk_per_trade: str = Field(default="", max_length=100)
    max_slippage: str = Field(default="", max_length=100)
    default_stop_loss: str | None = Field(default=None, max_length=100)
    default_take_profit: str | None = Field(default=None, max_length=100)
    protected: dict[str, str] = Field(default={}, max_length=1000)


class NewLimits(BaseModel):
    limits: EnteredLimits
    # For the first limits, and when something is looser than before.
    code: SecretStr | None = Field(default=None, max_length=20)


class InMoney(BaseModel):
    """What your limits come to at the moment, in USDT."""

    allocation_per_trade: Rounded
    max_per_coin: Rounded
    max_exposure: Rounded
    risk_per_trade: Rounded
    max_daily_loss: Rounded


class CoinUse(BaseModel):
    coin: str
    # With what open orders may still buy of it, and with what open shorts will buy back.
    value: Rounded
    # Of this, what open shorts will buy back.
    shorts: Rounded
    # Worth more than the smallest order on Binance, so it is one of the different coins.
    counts: bool


class Today(BaseModel):
    """Since 00:00 UTC."""

    # Of your whole account, without what you moved in or out.
    result: Rounded
    # Of the bot's longs and shorts alone. Empty while the engine has not looked at them today.
    positions: Rounded | None
    # The worse one of these two at its worst, as a positive number. The daily limit is compared
    # with this.
    worst_loss: Rounded
    limit_hit_at: datetime | None


class BudgetUse(BaseModel):
    strategy_id: int
    strategy: str
    budget: Exact
    used: Rounded


class Risk(BaseModel):
    # Empty until you have set them.
    limits: EnteredLimits | None
    saved_at: datetime | None
    # What follows is from the engine's last look at your account, with the newest prices. This is
    # when those are from.
    at: datetime | None
    # USDT for new positions, and what is kept for buying back the open shorts.
    free: Exact | None
    for_shorts: Rounded | None
    equity: Rounded | None
    exposure: Rounded | None
    in_money: InMoney | None
    coins: list[CoinUse]
    today: Today | None
    budgets: list[BudgetUse]


@private.get("/risk")
def risk(settings: CurrentSettings, database: CurrentDatabase, now: Now) -> Risk:
    with one_moment(database) as db:
        saved = current_limits(db)
        account = current_account(db, settings.binance_account)
        number = account.id if account else 0
        seen = report.last_seen(db, settings.binance_account, state.read_state(db), number)
        today = report.risk_today(db, number, now)
        result = report.account_today(today, seen) if today else Decimal(0)
        open_now = report.open_positions(db, number, seen)
        of_positions = report.result_today(db, number, now, open_now) if today else None
        in_money = report.in_money(saved.limits, seen, today) if saved and seen else None
        return Risk(
            limits=EnteredLimits(**as_entered(saved.limits)) if saved else None,
            saved_at=saved.created_at if saved else None,
            at=seen.at if seen else None,
            free=max(seen.free, Decimal(0)) if seen else None,
            for_shorts=seen.for_shorts if seen else None,
            equity=seen.equity if seen else None,
            exposure=seen.exposure if seen else None,
            in_money=InMoney.model_validate(in_money, from_attributes=True) if in_money else None,
            coins=[
                CoinUse(
                    coin=each.coin, value=each.used, shorts=each.shorts_usdt, counts=each.counts
                )
                for each in sorted(seen.pairs.values(), key=lambda each: -each.used)
                if each.used > 0
            ]
            if seen
            else [],
            today=Today(
                result=result,
                positions=of_positions,
                # The engine looks every half minute, and this moment can be worse.
                worst_loss=max(-today.lowest_pnl, -result, -(of_positions or 0), Decimal(0)),
                limit_hit_at=today.limit_hit_at,
            )
            if today
            else None,
            budgets=[
                BudgetUse(
                    strategy_id=found.strategy.id,
                    strategy=found.strategy.name,
                    budget=found.version.budget_usdt,
                    used=found.used,
                )
                for found in report.strategies(db, number)
                if found.version.budget_usdt is not None
            ],
        )


@private.put("/risk", status_code=204)
def change(
    new: NewLimits,
    signed_in: CurrentSession,
    database: CurrentDatabase,
    now: Now,
    confirm: ConfirmCode,
) -> None:
    """Counts from the next order on. Open positions keep the stop-loss that they opened with."""
    entered = new.limits.model_dump()
    with database() as db:
        limits = read_limits(entered, _coins(db))
        before = current_limits(db)
    if before is None or limits.allows_more_than(before.limits):
        require_code(new.code, confirm)
    with database.begin() as db:
        # So that no order is made with the old limits after this.
        state.lock_state(db)
        before = current_limits(db)
        old = as_entered(before.limits) if before else {}
        changes = _changes(old, as_entered(limits))
        if not changes:
            return
        version = save_limits(db, now, signed_in.username, limits)
        audit.record(
            db,
            now,
            actor=signed_in.username,
            category="risk",
            event="Limits changed" if before else "Limits set",
            related_ids={"limits": version},
            details=changes,
        )


def _coins(db: Session) -> set[str]:
    return {coin_of(symbol) for symbol in manage.pairs_to_trade(db, also_closed=True)}


def _changes(before: Mapping[str, Any], after: Mapping[str, Any]) -> dict[str, Any]:
    return {
        name: {"before": before.get(name), "after": value}
        for name, value in after.items()
        if value != before.get(name)
    }
