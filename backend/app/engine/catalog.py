"""Your strategies: which files there are, which strategies can run, and which runs are due."""

from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Protocol

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core import audit
from app.core.db import Database
from app.engine.models import (
    Evaluation,
    StrategyFile,
    StrategyPair,
    StrategyRecord,
    StrategyVersion,
)
from app.engine.state import ENGINE
from app.strategies.files import Sources
from app.strategies.interface import DataNeeded, Snapshot, last_full
from app.strategies.process import FoundFile, StrategyProblem
from app.strategies.wire import Answer

# The last candle is complete at the full interval, and Binance has it a moment later.
AFTER = timedelta(seconds=2)
# A run that could not take place by then is skipped, because its data would be out of date.
TOO_LATE = timedelta(minutes=2)


class Strategies(Protocol):
    """The program that runs your strategies: see strategies/process.py."""

    def sources(self) -> Sources: ...

    def describe(self, name: str, code_hash: str) -> FoundFile: ...

    def needs(self, name: str, code_hash: str, params: dict[str, Any]) -> DataNeeded: ...

    def evaluate(
        self,
        name: str,
        code_hash: str,
        params: dict[str, Any],
        snapshot: Snapshot,
        memory: dict[str, Any],
    ) -> Answer: ...

    def close(self) -> None: ...


@dataclass(frozen=True)
class Run:
    """One strategy, one pair, one moment."""

    strategy_id: int
    name: str
    file: str
    version_id: int
    code_hash: str
    parameters: dict[str, Any]
    risk_limits: dict[str, Any]
    budget: Decimal | None
    symbol: str
    scheduled_at: datetime


class Catalog:
    def __init__(
        self, database: Database, strategies: Strategies, now: Callable[[], datetime]
    ) -> None:
        self._database = database
        self._strategies = strategies
        self._now = now
        # The files as they were when they were last looked at.
        self._sources: Sources | None = None
        # For every strategy, the version and the code that its problem was worked out with.
        self._checked: dict[int, tuple[int, str | None]] = {}

    def refresh(self) -> None:
        self._save_files()
        self._check_strategies()

    def _save_files(self) -> None:
        sources = self._strategies.sources()
        if sources == self._sources:
            return
        with self._database() as db:
            known = {row.name: row for row in db.scalars(select(StrategyFile))}
        found = [FoundFile(name, None, error=why) for name, why in sources.unusable.items()]
        for name in sources.strategies:
            code_hash = sources.code_hash(name)
            row = known.get(name)
            # What went wrong with the same code before can have been solved, such as a library.
            if row is None or row.code_hash != code_hash or row.error is not None:
                found.append(self._strategies.describe(name, code_hash))
        with self._database.begin() as db:
            names = [*sources.strategies, *sources.unusable]
            db.execute(delete(StrategyFile).where(StrategyFile.name.not_in(names)))
            for file in found:
                values = {
                    "description": file.description,
                    "fields": file.fields,
                    "code_hash": file.code_hash,
                    "error": file.error,
                    "found_at": self._now(),
                }
                statement = insert(StrategyFile).values(name=file.name, **values)
                db.execute(statement.on_conflict_do_update(index_elements=["name"], set_=values))
        self._sources = sources

    def _check_strategies(self) -> None:
        """Whether every strategy works with its file and its settings."""
        with self._database() as db:
            files = {row.name: row for row in db.scalars(select(StrategyFile))}
            rows = db.execute(
                select(StrategyRecord, StrategyVersion)
                .join(StrategyVersion, _is_current)
                .where(StrategyRecord.archived_at.is_(None))
            ).all()
        for strategy, version in rows:
            file = files.get(strategy.file)
            state = version.number, file.code_hash if file and not file.error else None
            if self._checked.get(strategy.id) == state:
                continue
            problem = self._problem(strategy, version, file)
            self._checked[strategy.id] = state
            if problem != strategy.problem:
                self._note_problem(strategy.id, problem)

    def _problem(
        self, strategy: StrategyRecord, version: StrategyVersion, file: StrategyFile | None
    ) -> str | None:
        if file is None:
            return f"The file {strategy.file}.py is not in the strategies folder any more."
        if file.error is not None or file.code_hash is None:
            return f"The file {strategy.file}.py cannot be used. {file.error}"
        if file.code_hash != version.code_hash:
            return (
                f"The code of {strategy.file}.py has changed. It does not trade until you accept "
                "the new code."
            )
        try:
            self._strategies.needs(strategy.file, version.code_hash, version.parameters)
        except StrategyProblem as problem:
            return str(problem)
        return None

    def _note_problem(self, strategy_id: int, problem: str | None) -> None:
        now = self._now()
        with self._database.begin() as db:
            strategy = db.get_one(StrategyRecord, strategy_id, with_for_update=True)
            strategy.problem = problem
            if strategy.status == "active":
                audit.record(
                    db,
                    now,
                    actor=ENGINE,
                    category="strategy",
                    event="Strategy cannot run" if problem else "Strategy can run again",
                    severity="error" if problem else "info",
                    related_ids={"strategy": strategy_id},
                    details={"strategy": strategy.name, **({"reason": problem} if problem else {})},
                )


_is_current = (StrategyVersion.strategy_id == StrategyRecord.id) & (
    StrategyVersion.number == StrategyRecord.version
)


def due_runs(db: Session, now: datetime, started_at: datetime) -> list[Run]:
    """`now` is on Binance's clock. Runs from before you pressed Start are never made up for."""
    rows = db.execute(
        select(StrategyRecord, StrategyVersion, StrategyPair)
        .join(StrategyVersion, _is_current)
        .join(StrategyPair, StrategyPair.strategy_id == StrategyRecord.id)
        .where(
            StrategyRecord.status == "active",
            StrategyRecord.problem.is_(None),
            StrategyPair.enabled,
        )
    ).all()
    runs = []
    for strategy, version, pair in rows:
        scheduled_at = last_full(now - AFTER, version.run_every)
        begins = max(started_at, strategy.active_since or started_at, pair.changed_at)
        if scheduled_at < begins or now - scheduled_at > TOO_LATE:
            continue
        runs.append(
            Run(
                strategy_id=strategy.id,
                name=strategy.name,
                file=strategy.file,
                version_id=version.id,
                code_hash=version.code_hash,
                parameters=version.parameters,
                risk_limits=version.risk_limits,
                budget=version.budget_usdt,
                symbol=pair.symbol,
                scheduled_at=scheduled_at,
            )
        )
    done = _done(db, {run.scheduled_at for run in runs})
    return sorted(
        (run for run in runs if (run.strategy_id, run.symbol, run.scheduled_at) not in done),
        key=lambda run: (run.scheduled_at, run.strategy_id, run.symbol),
    )


def _done(db: Session, moments: Collection[datetime]) -> set[tuple[int, str, datetime]]:
    rows = db.execute(
        select(Evaluation.strategy_id, Evaluation.symbol, Evaluation.scheduled_at).where(
            Evaluation.scheduled_at.in_(moments)
        )
    )
    return {(strategy_id, symbol, at) for strategy_id, symbol, at in rows}
