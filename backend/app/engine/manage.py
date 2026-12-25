"""What you can do with your strategies on the page. Works in the database only.

Each of these first waits for an order that is being saved right now. So once a strategy is paused,
it places nothing more.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core import audit
from app.core.forms import WrongValues, read_number
from app.engine.models import (
    UNFINISHED,
    OrderRecord,
    Position,
    StrategyFile,
    StrategyPair,
    StrategyRecord,
    StrategyVersion,
)
from app.engine.state import NotNow, lock_state
from app.portfolio.models import TradingPair
from app.risk.form import LARGEST_AMOUNT, read_own_limits
from app.risk.rules import QUOTE, coin_of
from app.strategies.fields import SettingField, check_values
from app.strategies.interface import Interval

LONGEST_NAME = 60


@dataclass(frozen=True)
class Entered:
    """A strategy as you filled in its form. Nothing of it is checked yet."""

    name: str
    parameters: Mapping[str, object]
    run_every: str
    pairs: Sequence[str]
    # The code that the form was made for. Saving accepts it.
    code_hash: str
    budget: str | None = None
    # In percent, as on the page. Empty ones follow your general limits.
    risk_limits: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class _Settings:
    """What a version of a strategy consists of."""

    parameters: dict[str, Any]
    run_every: Interval
    risk_limits: dict[str, Any]
    budget_usdt: Decimal | None
    code_hash: str


def create(db: Session, now: datetime, actor: str, file: str, entered: Entered) -> StrategyRecord:
    """It is paused at first, so nothing happens until you switch it on."""
    lock_state(db)
    settings = _check(db, file, entered, None)
    strategy = StrategyRecord(
        name=entered.name.strip(), file=file, status="paused", version=1, created_at=now
    )
    db.add(strategy)
    db.flush()
    _save_version(db, now, actor, strategy, settings)
    _set_pairs(db, now, strategy, entered.pairs)
    _record(db, now, actor, strategy, "Strategy created", _shown(settings, entered.pairs))
    return strategy


def change(db: Session, now: datetime, actor: str, strategy_id: int, entered: Entered) -> None:
    """Counts from the next run on. Orders that are open already keep what they were made with."""
    lock_state(db)
    strategy = _find(db, strategy_id)
    settings = _check(db, strategy.file, entered, strategy)
    before = _shown(_settings_of(current_version(db, strategy)), _pairs_of(db, strategy))
    before["name"] = strategy.name
    after = _shown(settings, entered.pairs) | {"name": entered.name.strip()}
    if after == before:
        return
    strategy.name = entered.name.strip()
    if settings != _settings_of(current_version(db, strategy)):
        strategy.version += 1
        # Worked out for the old settings. The engine looks at the new ones within seconds.
        strategy.problem = None
        _save_version(db, now, actor, strategy, settings)
    _set_pairs(db, now, strategy, entered.pairs)
    changes = {
        name: {"before": before.get(name), "after": value}
        for name, value in after.items()
        if value != before.get(name)
    }
    _record(db, now, actor, strategy, "Strategy changed", changes)


def allows_more(db: Session, strategy_id: int, entered: Entered) -> bool:
    """Whether it may spend or risk more than now. That asks for your authenticator code."""
    strategy = _find(db, strategy_id)
    before = _settings_of(current_version(db, strategy))
    after = _check(db, strategy.file, entered, strategy)
    if before.budget_usdt is not None and (
        after.budget_usdt is None or after.budget_usdt > before.budget_usdt
    ):
        return True
    for name, value in before.risk_limits.items():
        if name not in after.risk_limits:
            return True
        old, new = Decimal(value), Decimal(after.risk_limits[name])
        if new < old if name == "min_cash_reserve" else new > old:
            return True
    return False


def activate(db: Session, now: datetime, actor: str, strategy_id: int) -> None:
    lock_state(db)
    strategy = _find(db, strategy_id)
    if strategy.status == "active":
        return
    if strategy.problem is not None:
        raise NotNow(strategy.problem)
    strategy.status, strategy.active_since = "active", now
    _record(db, now, actor, strategy, "Strategy switched on")


def pause(db: Session, now: datetime, actor: str, strategy_id: int) -> None:
    """Its open positions keep their stop-loss and take-profit."""
    lock_state(db)
    strategy = _find(db, strategy_id)
    if strategy.status == "active":
        strategy.status = "paused"
        _record(db, now, actor, strategy, "Strategy paused")


def archive(db: Session, now: datetime, actor: str, strategy_id: int) -> None:
    """What deleting does. Its past orders and results stay."""
    lock_state(db)
    strategy = _find(db, strategy_id)
    if _has_something_open(db, strategy.id):
        raise NotNow(
            "This strategy still has open positions. Pause it if it should stop trading, and "
            "delete it once they are closed."
        )
    strategy.status, strategy.archived_at = "archived", now
    _record(db, now, actor, strategy, "Strategy deleted")


def switch_pair(
    db: Session, now: datetime, actor: str, strategy_id: int, symbol: str, *, enabled: bool
) -> None:
    lock_state(db)
    strategy = _find(db, strategy_id)
    pair = db.get(StrategyPair, (strategy_id, symbol))
    if pair is None:
        raise NotNow("This strategy does not have that pair (any more).")
    if enabled:
        _require_trading(db, [symbol])
    if pair.enabled != enabled:
        pair.enabled, pair.changed_at, pair.reason = enabled, now, None
        event = "Pair switched on" if enabled else "Pair switched off"
        _record(db, now, actor, strategy, event, {"pair": symbol})


def pairs_to_trade(db: Session, *, also_closed: bool = False) -> list[str]:
    """Pairs with USDT that Binance takes orders for."""
    pairs = select(TradingPair.symbol).where(TradingPair.quote_asset == QUOTE)
    if not also_closed:
        pairs = pairs.where(*_TRADING)
    return list(db.scalars(pairs.order_by(TradingPair.symbol)))


def current_version(db: Session, strategy: StrategyRecord) -> StrategyVersion:
    return db.scalars(
        select(StrategyVersion).where(
            StrategyVersion.strategy_id == strategy.id, StrategyVersion.number == strategy.version
        )
    ).one()


# --- Checking ---


def _find(db: Session, strategy_id: int) -> StrategyRecord:
    strategy = db.get(StrategyRecord, strategy_id, with_for_update=True)
    if strategy is None or strategy.status == "archived":
        raise NotNow("This strategy does not exist (any more).")
    return strategy


def _check(
    db: Session, file_name: str, entered: Entered, strategy: StrategyRecord | None
) -> _Settings:
    file = db.get(StrategyFile, file_name)
    if file is None or file.error is not None or file.fields is None or file.code_hash is None:
        raise NotNow(f"The file {file_name}.py cannot be used at the moment.")
    if file.code_hash != entered.code_hash:
        raise NotNow(f"The file {file_name}.py has changed in the meantime. Open the form again.")
    problems = _check_name(db, entered.name.strip(), strategy)
    if entered.run_every not in Interval.__value__.__args__:
        problems["run_every"] = "Choose one of the list."
    budget = _read_budget(entered.budget, problems)
    risk_limits = read_own_limits(entered.risk_limits, problems)
    problems |= _check_pairs(db, entered.pairs, strategy)
    parameters: dict[str, Any] = {}
    try:
        fields = [SettingField.model_validate(row) for row in file.fields]
        parameters = check_values(fields, entered.parameters)
    except WrongValues as wrong:
        problems |= {f"parameters.{name}": why for name, why in wrong.problems.items()}
    if problems:
        raise WrongValues(problems)
    run_every: Any = entered.run_every
    return _Settings(parameters, run_every, risk_limits, budget, file.code_hash)


def _check_name(db: Session, name: str, strategy: StrategyRecord | None) -> dict[str, str]:
    if not name or len(name) > LONGEST_NAME or not name.isprintable():
        return {"name": f"Enter a name of at most {LONGEST_NAME} characters."}
    others = select(StrategyRecord.id).where(
        StrategyRecord.name == name,
        StrategyRecord.archived_at.is_(None),
        StrategyRecord.id != (strategy.id if strategy else 0),
    )
    if db.scalar(others) is not None:
        return {"name": "Another strategy has this name already."}
    return {}


def _read_budget(entered: str | None, problems: dict[str, str]) -> Decimal | None:
    if entered is None or not entered.strip():
        return None
    try:
        budget = read_number(entered)
        if not 0 < budget <= LARGEST_AMOUNT or round(budget, 18) != budget:
            raise ValueError("Enter an amount of more than 0 USDT, or nothing for no budget.")
    except ValueError as error:
        problems["budget"] = str(error)
        return None
    return budget


def _check_pairs(
    db: Session, symbols: Sequence[str], strategy: StrategyRecord | None
) -> dict[str, str]:
    if not symbols:
        return {"pairs": "Choose at least one pair."}
    known = set(_pairs_of(db, strategy)) if strategy else set()
    try:
        # One that it has already may have stopped trading. That is no reason to refuse a change.
        _require_trading(db, sorted(set(symbols) - known))
    except NotNow as problem:
        return {"pairs": str(problem)}
    for symbol in sorted(known - set(symbols)):
        if strategy and _has_something_open(db, strategy.id, symbol):
            return {
                "pairs": f"There is an open position in {coin_of(symbol)}. Switch {symbol} off "
                "instead of removing it, and remove it once that is closed."
            }
    return {}


_TRADING = (
    TradingPair.status == "TRADING",
    TradingPair.rules["isSpotTradingAllowed"].as_boolean(),
)


def _require_trading(db: Session, symbols: Sequence[str]) -> None:
    trading = set(
        db.scalars(
            select(TradingPair.symbol).where(
                TradingPair.symbol.in_(symbols), TradingPair.quote_asset == QUOTE, *_TRADING
            )
        )
    )
    for symbol in symbols:
        if symbol not in trading:
            raise NotNow(f"{symbol} cannot be traded at the moment.")


def _has_something_open(db: Session, strategy_id: int, symbol: str | None = None) -> bool:
    positions = select(Position.id).where(
        Position.strategy_id == strategy_id, Position.closed_at.is_(None)
    )
    orders = select(OrderRecord.id).where(
        OrderRecord.strategy_id == strategy_id, OrderRecord.status.in_(UNFINISHED)
    )
    if symbol is not None:
        positions = positions.where(Position.symbol == symbol)
        orders = orders.where(OrderRecord.symbol == symbol)
    return any(db.scalar(query.limit(1)) is not None for query in (positions, orders))


# --- Saving ---


def _settings_of(version: StrategyVersion) -> _Settings:
    return _Settings(
        version.parameters,
        version.run_every,
        version.risk_limits,
        version.budget_usdt,
        version.code_hash,
    )


def _save_version(
    db: Session, now: datetime, actor: str, strategy: StrategyRecord, settings: _Settings
) -> None:
    db.add(
        StrategyVersion(
            strategy_id=strategy.id,
            number=strategy.version,
            parameters=settings.parameters,
            run_every=settings.run_every,
            risk_limits=settings.risk_limits,
            budget_usdt=settings.budget_usdt,
            code_hash=settings.code_hash,
            created_at=now,
            created_by=actor,
        )
    )


def _pairs_of(db: Session, strategy: StrategyRecord) -> list[str]:
    pairs = select(StrategyPair.symbol).where(StrategyPair.strategy_id == strategy.id)
    return list(db.scalars(pairs.order_by(StrategyPair.symbol)))


def _set_pairs(
    db: Session, now: datetime, strategy: StrategyRecord, symbols: Sequence[str]
) -> None:
    """New ones are switched on. Those that were there already stay as they are."""
    known = set(_pairs_of(db, strategy))
    db.execute(
        delete(StrategyPair).where(
            StrategyPair.strategy_id == strategy.id, StrategyPair.symbol.not_in(symbols)
        )
    )
    for symbol in sorted(set(symbols) - known):
        db.add(StrategyPair(strategy_id=strategy.id, symbol=symbol, enabled=True, changed_at=now))


def _shown(settings: _Settings, pairs: Sequence[str]) -> dict[str, Any]:
    """For the audit log."""
    budget = settings.budget_usdt
    return {
        **{f"setting: {name}": value for name, value in settings.parameters.items()},
        **{f"own limit: {name}": value for name, value in settings.risk_limits.items()},
        "runs every": settings.run_every,
        "budget in USDT": None if budget is None else f"{budget.normalize():f}",
        "code": settings.code_hash[:12],
        "pairs": sorted(set(pairs)),
    }


def _record(
    db: Session,
    now: datetime,
    actor: str,
    strategy: StrategyRecord,
    event: str,
    details: Mapping[str, Any] | None = None,
) -> None:
    audit.record(
        db,
        now,
        actor=actor,
        category="strategy",
        event=event,
        related_ids={"strategy": strategy.id},
        details={"strategy": strategy.name, **(details or {})},
    )
