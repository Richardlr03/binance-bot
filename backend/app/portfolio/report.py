"""What the pages show about your account. It only reads."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.models import Program
from app.core.programs import is_running
from app.core.settings import AccountKind
from app.portfolio.connection import current_account
from app.portfolio.models import (
    Balance,
    ExchangeAccount,
    RawRecord,
    SyncCoverage,
    SyncJob,
    SyncRun,
    Wallet,
)
from app.portfolio.streams import BY_NAME, Stream, streams_of

RETRY_SYNC = timedelta(minutes=10)
MOST_NAMES = 5


@dataclass(frozen=True)
class Holding:
    asset: str
    spot: Decimal
    funding: Decimal
    earn: Decimal
    # The part of Spot that is locked in open orders.
    in_orders: Decimal

    @property
    def total(self) -> Decimal:
        return self.spot + self.funding + self.earn


@dataclass(frozen=True)
class Gap:
    """A period that Binance cannot supply."""

    title: str
    # Set when it is about certain trading pairs only.
    pairs: list[str]
    pair_count: int
    before: datetime
    after: datetime
    reason: str


@dataclass(frozen=True)
class OpenRecord:
    """A record that is not in your history yet, and why."""

    title: str
    occurred_at: datetime
    reason: str
    needs_attention: bool


def holdings(db: Session, account_id: int) -> list[Holding]:
    amounts: dict[str, dict[str, Decimal]] = {}
    in_orders: dict[str, Decimal] = {}
    for row in db.scalars(select(Balance).where(Balance.account_id == account_id)):
        amounts.setdefault(row.asset, {})[row.wallet] = row.free + row.locked
        if row.wallet == "spot":
            in_orders[row.asset] = row.locked
    nothing = Decimal(0)

    def held(asset: str, wallet: Wallet) -> Decimal:
        return amounts[asset].get(wallet, nothing)

    return [
        Holding(
            asset,
            held(asset, "spot"),
            held(asset, "funding"),
            held(asset, "earn"),
            in_orders.get(asset, nothing),
        )
        for asset in sorted(amounts)
    ]


def gaps(db: Session, account_id: int) -> list[Gap]:
    rows = db.scalars(
        select(SyncCoverage)
        .where(SyncCoverage.account_id == account_id, SyncCoverage.status == "unavailable")
        .order_by(SyncCoverage.to_time.desc(), SyncCoverage.stream, SyncCoverage.scope)
    )
    # Several lists can miss the same period for the same reason. That is one gap.
    grouped: dict[tuple[str, str, bool], list[SyncCoverage]] = {}
    for row in rows:
        by_pair = BY_NAME[row.stream].by_pair is not None
        grouped.setdefault((row.stream, row.reason or "", by_pair), []).append(row)
    found = []
    for (name, reason, by_pair), members in grouped.items():
        names = [row.scope for row in members] if by_pair else []
        found.append(
            Gap(
                title=BY_NAME[name].title,
                pairs=names[:MOST_NAMES],
                pair_count=len(names),
                before=max(row.to_time for row in members),
                after=min(row.from_time for row in members),
                reason=reason,
            )
        )
    return found


def open_records(db: Session, account_id: int) -> list[OpenRecord]:
    """Not open orders: those are listed by themselves."""
    rows = db.scalars(
        select(SyncCoverage)
        .where(
            SyncCoverage.account_id == account_id,
            SyncCoverage.status.in_(("waiting", "not understood")),
        )
        .order_by(
            SyncCoverage.status,
            SyncCoverage.from_time.desc(),
            SyncCoverage.stream,
            SyncCoverage.binance_id,
        )
    )
    return [
        OpenRecord(
            title=BY_NAME[row.stream].title,
            occurred_at=row.from_time,
            reason=row.reason or "",
            needs_attention=row.status == "not understood",
        )
        for row in rows
        if not (BY_NAME[row.stream].by_pair and row.status == "waiting")
    ]


@dataclass(frozen=True)
class Progress:
    """One kind of record, as the last or current sync left it."""

    stream: Stream
    status: str
    steps_done: int
    steps_total: int | None
    records: int
    read_at: datetime | None
    error: str | None


@dataclass(frozen=True)
class SyncReport:
    program_is_running: bool
    run: SyncRun | None
    next_at: datetime | None
    progress: list[Progress]
    # Whether Binance tells the app about every change. Empty while nobody listens.
    listener: Program | None


def sync_report(db: Session, kind: AccountKind, now: datetime, every: timedelta) -> SyncReport:
    runs = is_running(db, "sync", now)
    account = current_account(db, kind)
    if account is None:
        return SyncReport(runs, None, None, [], None)
    listener = None
    if account.disconnected_at is None and is_running(db, "listener", now):
        listener = db.get_one(Program, "listener")
    run = last_run(db, account.id)
    next_at = None
    if run is not None and run.finished_at is not None and account.disconnected_at is None:
        next_at = next_sync(run, every)
    return SyncReport(runs, run, next_at, _progress(db, account, run), listener)


def last_run(db: Session, account_id: int) -> SyncRun | None:
    return db.scalars(
        select(SyncRun).where(SyncRun.account_id == account_id).order_by(SyncRun.id.desc()).limit(1)
    ).one_or_none()


def next_sync(last: SyncRun, every: timedelta) -> datetime:
    """When the schedule starts another one. Sooner when the last one could not reach Binance."""
    after = min(RETRY_SYNC, every) if last.status == "failed" else every
    return (last.finished_at or last.requested_at) + after


def _progress(db: Session, account: ExchangeAccount, run: SyncRun | None) -> list[Progress]:
    jobs = {}
    if run is not None:
        jobs = {
            job.stream: job for job in db.scalars(select(SyncJob).where(SyncJob.run_id == run.id))
        }
    counts = {
        stream: count
        for stream, count in db.execute(
            select(RawRecord.stream, func.count())
            .where(RawRecord.account_id == account.id)
            .group_by(RawRecord.stream)
        )
    }
    read_at = {
        stream: finished_at
        for stream, finished_at in db.execute(
            select(SyncJob.stream, func.max(SyncJob.finished_at))
            .join(SyncRun, SyncRun.id == SyncJob.run_id)
            .where(SyncRun.account_id == account.id, SyncJob.status == "finished")
            .group_by(SyncJob.stream)
        )
    }
    found = []
    for stream in streams_of(account.kind):
        job = jobs.get(stream.name)
        found.append(
            Progress(
                stream=stream,
                status=job.status if job else "waiting",
                steps_done=job.steps_done if job else 0,
                steps_total=job.steps_total if job else None,
                records=counts.get(stream.name, 0),
                read_at=read_at.get(stream.name),
                error=job.error if job else None,
            )
        )
    return found
