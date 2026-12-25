"""Your strategies: which files there are, and what each one may do.

The web API never opens a strategy file. The engine does, and saves what the page needs to know.
"""

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import select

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
from app.engine import manage, report, state
from app.engine.manage import Entered
from app.engine.models import StrategyFile, StrategyStatus
from app.engine.report import StrategyNow
from app.portfolio.connection import current_account
from app.risk.form import show_limit
from app.risk.limits import LimitName
from app.risk.rules import coin_of
from app.strategies.fields import SettingField
from app.strategies.interface import INTERVALS, Interval, PositionSide, SignalKind, next_full

public = APIRouter(prefix="/api")
private = APIRouter(prefix="/api", dependencies=[Depends(require_sign_in)])

type Symbol = Annotated[str, Path(max_length=30)]


class File(BaseModel):
    name: str
    description: str | None
    # What its settings form asks for. Empty when the file cannot be used.
    fields: list[SettingField]
    code_hash: str | None
    error: str | None


class Said(BaseModel):
    kind: SignalKind
    # Of the position that it is about.
    side: PositionSide | None
    reason: str


class LastRun(BaseModel):
    id: int
    scheduled_at: datetime
    # In the order of the strategy. Empty when there was no answer. Then `error` says why.
    signals: list[Said]
    error: str | None


class Pair(BaseModel):
    symbol: str
    coin: str
    enabled: bool
    # Why the bot switched it off.
    reason: str | None
    last_run: LastRun | None


class Strategy(BaseModel):
    id: int
    name: str
    file: str
    status: StrategyStatus
    # Why it cannot run, although it is switched on.
    problem: str | None
    # Its file has changed since you saved the strategy.
    code_changed: bool
    version: int
    saved_at: datetime
    parameters: dict[str, Any]
    run_every: Interval
    # Only while it is really going to run.
    next_run_at: datetime | None
    budget: Exact | None
    # What its open positions were worth when they opened.
    used: Rounded
    open_longs: int
    open_shorts: int
    realised: Rounded
    # Only those that are tighter than the general ones, as in the form.
    risk_limits: dict[LimitName, str]
    pairs: list[Pair]


class Strategies(BaseModel):
    files: list[File]
    strategies: list[Strategy]
    intervals: list[Interval]


class EnteredStrategy(BaseModel):
    name: str = Field(max_length=200)
    parameters: dict[str, bool | int | str | None]
    run_every: str = Field(max_length=10)
    pairs: list[str] = Field(max_length=1000)
    code_hash: str = Field(max_length=100)
    budget: str | None = Field(default=None, max_length=100)
    risk_limits: dict[LimitName, str] = {}

    def entered(self) -> Entered:
        return Entered(
            name=self.name,
            parameters=self.parameters,
            run_every=self.run_every,
            pairs=self.pairs,
            code_hash=self.code_hash,
            budget=self.budget,
            risk_limits={str(name): value for name, value in self.risk_limits.items()},
        )


class NewStrategy(EnteredStrategy):
    file: str = Field(max_length=200)


class ChangedStrategy(EnteredStrategy):
    # Only when it may spend or risk more than before.
    code: SecretStr | None = Field(default=None, max_length=20)


class PairsToTrade(BaseModel):
    symbols: list[str]
    # The most of your coins that shorts can sell. A pair without any is not in it.
    coins_for_shorts: dict[str, Exact]


class Created(BaseModel):
    id: int


class Switch(BaseModel):
    enabled: bool


@private.get("/strategies")
def strategies(settings: CurrentSettings, database: CurrentDatabase, now: Now) -> Strategies:
    with database() as db:
        files = {row.name: row for row in db.scalars(select(StrategyFile))}
        account = current_account(db, settings.binance_account)
        running = state.read_state(db).status == "running"
        return Strategies(
            files=[
                File(
                    name=file.name,
                    description=file.description,
                    fields=[SettingField.model_validate(field) for field in file.fields or []],
                    code_hash=file.code_hash,
                    error=file.error,
                )
                for file in sorted(files.values(), key=lambda file: file.name.lower())
            ],
            strategies=[
                _strategy(found, files.get(found.strategy.file), now if running else None)
                for found in report.strategies(db, account.id if account else None)
            ],
            intervals=list(INTERVALS),
        )


@private.post("/strategies", status_code=201)
def create(
    new: NewStrategy, signed_in: CurrentSession, database: CurrentDatabase, now: Now
) -> Created:
    with database.begin() as db:
        made = manage.create(db, now, signed_in.username, new.file, new.entered())
        return Created(id=made.id)


@private.put("/strategies/{strategy_id}", status_code=204)
def change(
    strategy_id: int,
    changed: ChangedStrategy,
    signed_in: CurrentSession,
    database: CurrentDatabase,
    now: Now,
    confirm: ConfirmCode,
) -> None:
    entered = changed.entered()
    with database() as db:
        # This also finds mistakes in the form, so that they do not use up a code.
        allows_more = manage.allows_more(db, strategy_id, entered)
    if allows_more:
        require_code(changed.code, confirm)
    with database.begin() as db:
        manage.change(db, now, signed_in.username, strategy_id, entered)


@private.post("/strategies/{strategy_id}/switch", status_code=204)
def switch(
    strategy_id: int,
    body: Switch,
    signed_in: CurrentSession,
    database: CurrentDatabase,
    now: Now,
) -> None:
    action = manage.activate if body.enabled else manage.pause
    with database.begin() as db:
        action(db, now, signed_in.username, strategy_id)


@private.post("/strategies/{strategy_id}/pairs/{symbol}/switch", status_code=204)
def switch_pair(
    strategy_id: int,
    symbol: Symbol,
    body: Switch,
    signed_in: CurrentSession,
    database: CurrentDatabase,
    now: Now,
) -> None:
    with database.begin() as db:
        manage.switch_pair(db, now, signed_in.username, strategy_id, symbol, enabled=body.enabled)


@private.delete("/strategies/{strategy_id}", status_code=204)
def delete(
    strategy_id: int, signed_in: CurrentSession, database: CurrentDatabase, now: Now
) -> None:
    """Its past orders and results stay."""
    with database.begin() as db:
        manage.archive(db, now, signed_in.username, strategy_id)


@private.get("/pairs")
def pairs(settings: CurrentSettings, database: CurrentDatabase) -> PairsToTrade:
    """Those that a strategy can trade now."""
    with database() as db:
        account = current_account(db, settings.binance_account)
        return PairsToTrade(
            symbols=manage.pairs_to_trade(db),
            coins_for_shorts=report.coins_for_shorts(db, account.id) if account else {},
        )


def _strategy(found: StrategyNow, file: StrategyFile | None, runs_at: datetime | None) -> Strategy:
    strategy, version = found.strategy, found.version
    will_run = (
        strategy.status == "active"
        and strategy.problem is None
        and any(each.pair.enabled for each in found.pairs)
    )
    return Strategy(
        id=strategy.id,
        name=strategy.name,
        file=strategy.file,
        status=strategy.status,
        problem=strategy.problem,
        code_changed=file is not None
        and file.code_hash is not None
        and file.code_hash != version.code_hash,
        version=version.number,
        saved_at=version.created_at,
        parameters=version.parameters,
        run_every=version.run_every,
        next_run_at=next_full(runs_at, version.run_every) if runs_at and will_run else None,
        budget=version.budget_usdt,
        used=found.used,
        open_longs=found.open_longs,
        open_shorts=found.open_shorts,
        realised=found.realised,
        risk_limits={
            name: show_limit(name, version.risk_limits[name])
            for name in LimitName.__value__.__args__
            if name in version.risk_limits
        },
        pairs=[
            Pair(
                symbol=each.pair.symbol,
                coin=coin_of(each.pair.symbol),
                enabled=each.pair.enabled,
                reason=each.pair.reason,
                last_run=_last_run(each.last_run) if each.last_run else None,
            )
            for each in found.pairs
        ],
    )


def _last_run(last: report.LastRun) -> LastRun:
    return LastRun(
        id=last.run.id,
        scheduled_at=last.run.scheduled_at,
        signals=[
            Said(kind=signal.kind, side=side, reason=signal.reason) for signal, side in last.signals
        ],
        error=last.run.error,
    )
