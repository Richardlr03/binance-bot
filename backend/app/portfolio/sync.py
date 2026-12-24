"""Reads your Binance history into the database.

Every step is saved together with how far the reading got, in one database transaction. So a sync
can stop at any moment, the next one goes on from there, and reading something twice changes
nothing.
"""

import logging
from collections import deque
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.binance.client import Binance
from app.binance.errors import (
    BinanceProblem,
    KeyRefused,
    RequestRefused,
    SlowDown,
    UnexpectedAnswer,
    Unreachable,
)
from app.core import audit
from app.core.db import Database
from app.core.settings import AccountKind
from app.portfolio import figures, ledger
from app.portfolio.compare import compare
from app.portfolio.holdings import (
    pairs_are_fresh,
    read_holdings,
    read_pairs,
    save_holdings,
    save_pairs,
)
from app.portfolio.models import (
    Balance,
    CoverageStatus,
    ExchangeAccount,
    OpenOrder,
    RawRecord,
    RunStatus,
    SyncCoverage,
    SyncJob,
    SyncRun,
    TradingPair,
)
from app.portfolio.periods import read_period, windows
from app.portfolio.records import Found, NotUnderstood, Pairs, Record, moment
from app.portfolio.streams import (
    BY_NAME,
    LAUNCH,
    ORDERS,
    TRADES,
    ByPair,
    Source,
    Stream,
    streams_of,
)

logger = logging.getLogger(__name__)

ACTOR = "sync"
# Read again at every sync, because Binance can still add or finish records for a while.
OVERLAP = timedelta(days=7)
# How often every pair is checked for trades, also the ones you never used.
SWEEP_EVERY = timedelta(days=7)
# How often the pairs that could explain a difference are checked, as long as it stays the same.
SUSPECTS_EVERY = timedelta(days=1)
PAGE = 1000
REFUSALS_IN_A_ROW = 10
MISTAKE = "This app made a mistake while reading these records. The details are in its log."


class RunStopped(Exception):
    """The sync was stopped, for example because you disconnected Binance."""


@dataclass(frozen=True)
class Run:
    id: int
    kind: AccountKind
    account_id: int
    database: Database
    binance: Binance
    # This computer's clock, for when something ran. Records and periods use Binance's clock.
    now: Callable[[], datetime]

    @contextmanager
    def saving(self) -> Iterator[Session]:
        """Saves everything or nothing, and only while this run is still wanted."""
        with self.database.begin() as db:
            # The lock makes disconnecting wait for a save that has already begun.
            status = db.scalar(
                select(SyncRun.status).where(SyncRun.id == self.id).with_for_update(read=True)
            )
            if status != "running":
                raise RunStopped
            yield db


def carry_out(run: Run, watch: Callable[[], None]) -> None:
    """One whole sync. `watch` is called about once a second while it runs."""
    _begin(run, run.now())
    problems: list[str] = []
    try:
        _read_current_state(run)
    except (RequestRefused, UnexpectedAnswer) as problem:
        # The history can still be read, but it cannot be compared with anything.
        problems.append(f"Your balances could not be read. {problem}")

    lanes = [
        [stream for stream in streams_of(run.kind) if stream.budget == budget]
        for budget in ("trading", "wallet", "account")
    ]
    with ThreadPoolExecutor(len(lanes), thread_name_prefix="sync") as pool:
        futures = [pool.submit(_work_through, run, lane) for lane in lanes]
        while wait(futures, timeout=1).not_done:
            watch()
    cut_off = next(filter(None, [future.result() for future in futures]), None)

    if cut_off is None and (suspects := _suspects(run)):
        cut_off = _work_through(run, [BY_NAME[TRADES]], suspects)
        if cut_off is None and (new := _pairs_without_orders(run)):
            cut_off = _work_through(run, [BY_NAME[ORDERS]], new)
    _finish(run, problems, cut_off)


# --- The run and its jobs ---


def _begin(run: Run, now: datetime) -> None:
    with run.database.begin() as db:
        started = db.scalar(
            update(SyncRun)
            .where(SyncRun.id == run.id, SyncRun.status.in_(("waiting", "running")))
            .values(status="running", started_at=func.coalesce(SyncRun.started_at, now))
            .returning(SyncRun.id)
        )
        if started is None:
            raise RunStopped
        statement = insert(SyncJob).values(
            [
                {"run_id": run.id, "stream": stream.name, "status": "waiting"}
                for stream in streams_of(run.kind)
            ]
        )
        # After an interruption every kind gets a turn again. What was read before is not repeated,
        # because sync_coverage knows how far each of them got.
        db.execute(
            statement.on_conflict_do_update(
                index_elements=["run_id", "stream"],
                set_={
                    "status": "waiting",
                    "steps_done": 0,
                    "steps_total": None,
                    "finished_at": None,
                    "error": None,
                },
            )
        )


def _finish(run: Run, problems: list[str], cut_off: str | None) -> None:
    now = run.now()
    with run.saving() as db:
        figures.outdate(db, run.account_id)
        ledger.count_twins_once(db, run.account_id)
        compare(db, run.account_id, now)
        failed = db.scalars(
            select(SyncJob.stream)
            .where(SyncJob.run_id == run.id, SyncJob.status == "failed")
            .order_by(SyncJob.id)
        ).all()
        if cut_off:
            problems = [cut_off]
        elif failed:
            titles = ", ".join(BY_NAME[name].title for name in failed)
            problems.append(f"Some records could not be read: {titles}.")
        status: RunStatus = "failed" if cut_off else "finished"
        error = " ".join(problems) or None
        db.execute(
            update(SyncRun)
            .where(SyncRun.id == run.id)
            .values(status=status, finished_at=now, error=error)
        )
        if error:
            audit.record(
                db,
                now,
                actor=ACTOR,
                category="sync",
                event="Sync stopped early" if cut_off else "Sync finished with problems",
                severity="warning",
                related_ids={"run": run.id},
                details={"reason": error},
            )


def _update_job(db: Session, run: Run, stream: Stream, **values: Any) -> None:
    db.execute(
        update(SyncJob)
        .where(SyncJob.run_id == run.id, SyncJob.stream == stream.name)
        .values(**values)
    )


def _step_done(db: Session, run: Run, stream: Stream, added: int, *, steps: int = 1) -> None:
    _update_job(
        db,
        run,
        stream,
        steps_done=SyncJob.steps_done + steps,
        records_added=SyncJob.records_added + added,
    )


def _end_job(run: Run, stream: Stream, error: str | None) -> None:
    with run.saving() as db:
        status: RunStatus = "failed" if error else "finished"
        _update_job(db, run, stream, status=status, finished_at=run.now(), error=error)


def _work_through(
    run: Run, streams: Sequence[Stream], pairs: Sequence[str] | None = None
) -> str | None:
    """Reads one kind after the other. Returns why it stopped early, if it did."""
    for position, stream in enumerate(streams):
        try:
            _read_stream(run, stream, pairs)
        except (Unreachable, SlowDown) as problem:
            # Nothing else can be read right now either.
            for unread in streams[position:]:
                _end_job(run, unread, str(problem))
            return str(problem)
    return None


def _read_stream(run: Run, stream: Stream, pairs: Sequence[str] | None) -> None:
    now = run.binance.time()
    with run.saving() as db:
        _update_job(db, run, stream, status="running", started_at=run.now())
    try:
        if stream.by_pair is not None:
            symbols = pairs
            if symbols is None:
                with run.saving() as db:
                    symbols = _pairs_to_check(db, run, stream, now)
            is_search = pairs is not None and stream.name == TRADES
            error = _read_pairs(run, stream, stream.by_pair, symbols, is_search=is_search)
        else:
            error = _read_sources(run, stream, now)
    except (RunStopped, Unreachable, SlowDown, OperationalError):
        raise
    except BinanceProblem as problem:
        error = str(problem)
    except Exception:
        logger.exception("Reading %s failed", stream.name)
        error = MISTAKE
    _end_job(run, stream, error)


# --- What you own right now ---


def _read_current_state(run: Run) -> None:
    now = run.now()
    with run.saving() as db:
        fresh = pairs_are_fresh(db, now)
    if not fresh:
        pairs = read_pairs(run.binance)
        with run.saving() as db:
            save_pairs(db, pairs, now)
    with run.saving() as db:
        coins = {coin for pair in ledger.known_pairs(db).values() for coin in pair}
    holdings = read_holdings(run.binance, run.kind, coins)
    with run.saving() as db:
        account = db.get_one(ExchangeAccount, run.account_id)
        if account.kind == "demo" and account.history_from is None:
            ledger.begin_demo(db, account.id, holdings.as_of, holdings.spot, now)
        save_holdings(db, account.id, holdings)


# --- Lists that are read period by period ---


@dataclass(frozen=True)
class _Step:
    source: Source
    start: datetime
    end: datetime
    # Where the complete part begins that this step adds to. Empty when it is a second look at a
    # period from before.
    complete_from: datetime | None


def _read_sources(run: Run, stream: Stream, now: datetime) -> str | None:
    """One list that Binance refuses does not keep the others from being read."""
    with run.saving() as db:
        plans = [_plan(db, run, stream, source, now) for source in stream.sources]
        _update_job(db, run, stream, steps_total=sum(len(plan) for plan in plans))
    errors = []
    for plan in plans:
        for position, step in enumerate(plan):
            try:
                period = read_period(run.binance, step.source, step.start, step.end)
            except (Unreachable, SlowDown):
                raise
            except BinanceProblem as problem:
                errors.append(str(problem))
                with run.saving() as db:
                    _step_done(db, run, stream, 0, steps=len(plan) - position)
                break
            with run.saving() as db:
                scope = step.source.scope
                added = ledger.store(db, run.account_id, stream, scope, period.found, {}, now)
                _note_step(db, run, stream, step, period.problem)
                _step_done(db, run, stream, added)
    return _summary(errors)


def _summary(errors: Sequence[str]) -> str | None:
    if len(errors) < 2:
        return errors[0] if errors else None
    return f"{errors[0]} There are {len(errors) - 1} more problems like this."


def _plan(db: Session, run: Run, stream: Stream, source: Source, now: datetime) -> list[_Step]:
    covered = db.execute(
        select(SyncCoverage.from_time, SyncCoverage.to_time)
        .where(*_about(run, stream, source.scope), SyncCoverage.status == "complete")
        .order_by(SyncCoverage.to_time.desc())
        .limit(1)
    ).one_or_none()
    available = source.available_from(now)
    if covered is not None and source.every and now - covered.to_time < source.every:
        return []
    if covered is None or covered.to_time < available:
        # Nothing older can be read any more, for example because there was no sync for months.
        missing_from = LAUNCH if covered is None else covered.to_time
        start = complete_from = available
        if source.why_not_before and missing_from < available:
            _note_period(
                db,
                run,
                stream,
                source.scope,
                "unavailable",
                missing_from,
                available,
                source.why_not_before,
            )
    else:
        complete_from = covered.from_time
        start = max(covered.to_time - OVERLAP, complete_from, available)
    return [
        *_second_look(db, run, stream, source, available, start),
        *(
            _Step(source, first, last, complete_from)
            for first, last in windows(start, now, source.longest)
        ),
    ]


def _second_look(
    db: Session, run: Run, stream: Stream, source: Source, available: datetime, before: datetime
) -> list[_Step]:
    """Periods with records that were not final, or that went wrong, as few as possible."""
    rows = db.execute(
        select(SyncCoverage.from_time, SyncCoverage.to_time)
        .where(
            *_about(run, stream, source.scope),
            SyncCoverage.status.in_(("waiting", "not understood")),
            SyncCoverage.from_time >= available,
            SyncCoverage.to_time < before,
        )
        .order_by(SyncCoverage.from_time)
    )
    found: list[tuple[datetime, datetime]] = []
    for first, last in rows:
        end = max(last, first + timedelta(milliseconds=1))
        if found and end - found[-1][0] <= source.longest:
            found[-1] = (found[-1][0], max(found[-1][1], end))
        else:
            found.append((first, end))
    return [_Step(source, first, last, None) for first, last in found]


def _note_step(db: Session, run: Run, stream: Stream, step: _Step, problem: str | None) -> None:
    scope = step.source.scope
    if step.complete_from is not None:
        _note_period(db, run, stream, scope, "complete", step.complete_from, step.end)
    if problem is not None:
        _note_period(db, run, stream, scope, "not understood", step.start, step.end, problem)
        return
    db.execute(
        delete(SyncCoverage).where(
            *_about(run, stream, scope),
            SyncCoverage.status == "not understood",
            SyncCoverage.binance_id.is_(None),
            SyncCoverage.from_time >= step.start,
            SyncCoverage.to_time <= step.end,
        )
    )


def _about(run: Run, stream: Stream, scope: str) -> tuple[Any, ...]:
    return (
        SyncCoverage.account_id == run.account_id,
        SyncCoverage.stream == stream.name,
        SyncCoverage.scope == scope,
    )


def _note_period(
    db: Session,
    run: Run,
    stream: Stream,
    scope: str,
    status: CoverageStatus,
    start: datetime,
    end: datetime,
    reason: str | None = None,
    next_id: int | None = None,
) -> None:
    statement = insert(SyncCoverage).values(
        account_id=run.account_id,
        stream=stream.name,
        scope=scope,
        status=status,
        from_time=start,
        to_time=end,
        reason=reason,
        next_id=next_id,
    )
    db.execute(
        statement.on_conflict_do_update(
            index_elements=["account_id", "stream", "scope", "status", "from_time"],
            index_where=SyncCoverage.binance_id.is_(None),
            set_={
                "to_time": func.greatest(SyncCoverage.to_time, statement.excluded.to_time),
                "reason": statement.excluded.reason,
                "next_id": statement.excluded.next_id,
            },
        )
    )


# --- Trades and orders, which are read pair by pair ---


def _listed(db: Session) -> list[TradingPair]:
    """Pairs that are still on Binance's list. The others cannot be asked for."""
    newest = select(func.max(TradingPair.updated_at)).scalar_subquery()
    return list(db.scalars(select(TradingPair).where(TradingPair.updated_at == newest)))


def _last_checked(db: Session, run: Run, stream: Stream) -> dict[str, datetime]:
    rows = db.execute(
        select(SyncCoverage.scope, func.max(SyncCoverage.to_time))
        .where(
            SyncCoverage.account_id == run.account_id,
            SyncCoverage.stream == stream.name,
            SyncCoverage.binance_id.is_(None),
        )
        .group_by(SyncCoverage.scope)
    )
    return {scope: to_time for scope, to_time in rows}


def _pairs_to_check(db: Session, run: Run, stream: Stream, now: datetime) -> list[str]:
    """Always the pairs you use. For trades also every other pair, but only once a week."""
    account_id = run.account_id
    traded = select(RawRecord.scope).where(
        RawRecord.account_id == account_id, RawRecord.stream == TRADES
    )
    ordered = select(OpenOrder.symbol).where(OpenOrder.account_id == account_id)
    unfinished = select(SyncCoverage.scope).where(
        SyncCoverage.account_id == account_id,
        SyncCoverage.stream == stream.name,
        SyncCoverage.binance_id.is_not(None),
    )
    used = {*db.scalars(traded.union(ordered, unfinished))}
    if stream.name == ORDERS:
        return sorted(pair.symbol for pair in _listed(db) if pair.symbol in used)

    listed = _listed(db)
    if not listed:
        raise UnexpectedAnswer("Binance's list of trading pairs has not been read yet.")
    owned = {*db.scalars(select(Balance.asset).where(Balance.account_id == account_id))}
    checked = _last_checked(db, run, stream)
    begins_at = LAUNCH
    if run.kind == "demo":
        # What happened before does not count, so there is nothing to look for at the start.
        begins_at = db.get_one(ExchangeAccount, account_id).history_from or now
    chosen = [
        pair
        for pair in listed
        if pair.symbol in used
        or now - max(checked.get(pair.symbol, LAUNCH), begins_at) >= SWEEP_EVERY
    ]
    # The most useful ones first, because the first time this takes about half an hour.
    chosen.sort(
        key=lambda pair: (
            pair.symbol not in used,
            pair.base_asset not in owned,
            pair.status != "TRADING",
            pair.symbol,
        )
    )
    return [pair.symbol for pair in chosen]


def _suspects(run: Run) -> list[str]:
    """Pairs that can explain why something does not add up, the most likely ones first.

    This finds the first trade on a pair that you never used before. A pair is checked again when
    the difference has changed since the last time, and otherwise once a day.
    """
    now = run.binance.time()
    with run.saving() as db:
        ledger.count_twins_once(db, run.account_id)
        wrong = compare(db, run.account_id, run.now())
        checked = _last_checked(db, run, BY_NAME[TRADES])
        found = []
        for pair in _listed(db):
            coins = wrong.keys() & {pair.base_asset, pair.quote_asset}
            # A coin that you bought and sold again leaves only the other one wrong. Your real
            # account can have old differences that no trade explains, so there it must be both.
            if len(coins) < (1 if run.kind == "demo" else 2):
                continue
            last = checked.get(pair.symbol, LAUNCH)
            if now - last >= SUSPECTS_EVERY or last < max(wrong[coin] for coin in coins):
                found.append((len(coins) < 2, pair.status != "TRADING", pair.symbol))
        return [symbol for *_, symbol in sorted(found)]


def _pairs_without_orders(run: Run) -> list[str]:
    """Those with a trade that the search has just found. Their orders were never asked for."""
    orders = BY_NAME[ORDERS]
    with run.saving() as db:
        checked = _last_checked(db, run, orders)
        used = _pairs_to_check(db, run, orders, run.binance.time())
    return [symbol for symbol in used if symbol not in checked]


def _read_pairs(
    run: Run, stream: Stream, how: ByPair, symbols: Sequence[str], *, is_search: bool
) -> str | None:
    """A search ends as soon as nothing is left that these pairs could explain."""
    with run.saving() as db:
        pairs = ledger.known_pairs(db)
        total = func.coalesce(SyncJob.steps_total, 0) + len(symbols)
        _update_job(db, run, stream, steps_total=total)
    left = deque(symbols)
    refusals = 0
    while left:
        symbol = left.popleft()
        try:
            added = _read_pair(run, stream, how, symbol, pairs)
            refusals = 0
        except (RequestRefused, KeyRefused) as problem:
            # The key was checked just before, so this is about the pair. If it is not, stop.
            refusals += 1
            if refusals == REFUSALS_IN_A_ROW:
                raise
            now = run.binance.time()
            with run.saving() as db:
                _note_period(db, run, stream, symbol, "unavailable", LAUNCH, now, str(problem))
                _step_done(db, run, stream, 0)
            continue
        if is_search and added:
            waiting = {*left}
            left = deque(name for name in _suspects(run) if name in waiting)
            with run.saving() as db:
                _step_done(db, run, stream, 0, steps=len(waiting) - len(left))
    return None


def _read_pair(run: Run, stream: Stream, how: ByPair, symbol: str, pairs: Pairs) -> int:
    """Returns how many records were new."""
    now = run.binance.time()
    added = 0
    about = _about(run, stream, symbol)
    with run.saving() as db:
        next_id = db.scalar(
            select(SyncCoverage.next_id).where(*about, SyncCoverage.status == "complete")
        )
        unfinished = {
            name
            for name in db.scalars(select(SyncCoverage.binance_id).where(*about))
            if name is not None
        }
    next_id = how.first if next_id is None else next_id
    # Orders that were still open are read again, together with everything after them.
    start = min([next_id, *(int(name) for name in unfinished)])
    while True:
        found = _numbered_from(run.binance, how, symbol, start)
        unfinished -= {item.binance_id for item in found}
        start = max([start, *(int(item.binance_id) + 1 for item in found)])
        is_last = len(found) < PAGE
        until = now if is_last else found[-1].occurred_at
        with run.saving() as db:
            new = ledger.store(db, run.account_id, stream, symbol, found, pairs, now)
            added += new
            next_id = max(next_id, start)
            _note_period(db, run, stream, symbol, "complete", LAUNCH, until, next_id=next_id)
            if is_last:
                # Orders that were cancelled without a fill disappear after 90 days.
                gone = SyncCoverage.binance_id.in_(unfinished)
                refused = SyncCoverage.status == "unavailable"
                db.execute(delete(SyncCoverage).where(*about, gone | refused))
            _step_done(db, run, stream, new, steps=1 if is_last else 0)
        if is_last:
            return added


def _numbered_from(binance: Binance, how: ByPair, symbol: str, start: int) -> list[Found]:
    """Up to a page of records, beginning with this number."""
    rows = binance.get(how.endpoint, symbol=symbol, limit=PAGE, **{how.from_number: start})
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise UnexpectedAnswer(f"Binance's answer to {how.endpoint.path} has no list of records.")
    found = [_numbered(how, row) for row in rows]
    if any(int(item.binance_id) < start for item in found):
        raise UnexpectedAnswer(f"{how.endpoint.path} did not go on where it was asked to.")
    return found


def _numbered(how: ByPair, row: Record) -> Found:
    number = row.get(how.number)
    if not isinstance(number, int) or isinstance(number, bool):
        raise UnexpectedAnswer(f"A record from {how.endpoint.path} has no number.")
    try:
        return Found(str(number), row, moment(row, "time"))
    except NotUnderstood as problem:
        raise UnexpectedAnswer(f"{how.endpoint.path}: {problem}.") from None
