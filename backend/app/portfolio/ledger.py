"""Saves records and what they did to your balances.

Everything here can be repeated safely. A record that was saved before is not saved again, and the
whole ledger can be rebuilt from the saved records.
"""

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import delete, insert, select, text, update
from sqlalchemy.dialects.postgresql import insert as insert_or_skip
from sqlalchemy.orm import Session

from app.core.clock import to_milliseconds
from app.portfolio import figures
from app.portfolio.models import (
    BalanceDifference,
    CoverageStatus,
    ExchangeAccount,
    LedgerEntry,
    RawRecord,
    SyncCoverage,
    TradingPair,
    Transaction,
    TransactionType,
)
from app.portfolio.records import (
    Entry,
    Event,
    Found,
    NotUnderstood,
    Pairs,
    Reading,
    Record,
    Waiting,
)
from app.portfolio.streams import (
    BY_NAME,
    REWARDS_NAME,
    SIMPLE_EARN_NAME,
    STARTING_FUNDS,
    Stream,
)

# Binance can list the same reward in two places, but not with exactly the same time.
SAME_REWARD_WITHIN = timedelta(days=1)
BATCH = 1000


@dataclass(frozen=True)
class _Open:
    """A record that cannot be saved yet, because it is not final or not understood."""

    found: Found
    status: CoverageStatus
    reason: str
    asset: str | None


def known_pairs(db: Session) -> dict[str, tuple[str, str]]:
    rows = db.execute(
        select(TradingPair.symbol, TradingPair.base_asset, TradingPair.quote_asset)
    ).all()
    return {symbol: (base, quote) for symbol, base, quote in rows}


def store(
    db: Session,
    account_id: int,
    stream: Stream,
    scope: str,
    found: Sequence[Found],
    pairs: Pairs,
    now: datetime,
) -> int:
    """Returns how many records were new."""
    final: dict[str, tuple[Found, Event | None]] = {}
    still_open: list[_Open] = []
    for item in found:
        result = _sort_out(stream, item, scope, pairs)
        if isinstance(result, _Open):
            still_open.append(result)
        else:
            final[item.binance_id] = (item, result)

    new = _insert_raw(db, account_id, stream, scope, [item for item, _ in final.values()], now)
    _insert_events(
        db,
        account_id,
        [
            (raw_id, event)
            for binance_id, raw_id in new.items()
            if (event := final[binance_id][1]) is not None
        ],
    )
    known = {name: reading for name, (_, reading) in final.items() if name not in new}
    changed = _changed_since(db, account_id, stream, scope, known, pairs)
    still_open += [
        _Open(
            final[name][0],
            "not understood",
            _about(stream, "was changed by Binance after it was saved"),
            _asset_of(final[name][1]),
        )
        for name in changed
    ]
    _note_open(db, account_id, stream, scope, still_open)
    _forget_open(db, account_id, stream, scope, final.keys() - changed)
    return len(new)


def begin_demo(db: Session, account_id: int, as_of: datetime, spot: Record, now: datetime) -> None:
    """Begins a Demo Trading history with everything that was in Spot at this moment."""
    db.get_one(ExchangeAccount, account_id).history_from = as_of
    db.flush()
    time = to_milliseconds(as_of)
    funds = Found(str(time), {"serverTime": time, "account": spot}, as_of)
    store(db, account_id, STARTING_FUNDS, "", [funds], {}, now)


def end_demo(db: Session, account_id: int) -> None:
    """Ends a Demo Trading history, so that the next sync begins a new one.

    The records of what happened stay, but they do not count any more.
    """
    figures.clear(db, account_id)
    account = db.get_one(ExchangeAccount, account_id)
    account.history_from = account.updated_at = None
    db.flush()
    db.execute(delete(Transaction).where(Transaction.account_id == account_id))
    db.execute(delete(BalanceDifference).where(BalanceDifference.account_id == account_id))


def _about(stream: Stream, what: str) -> str:
    return f'A record under "{stream.title}" {what}.'


def _asset_of(event: Event | None) -> str | None:
    return event.entries[0].asset if event and event.entries else None


def _sort_out(stream: Stream, found: Found, scope: str, pairs: Pairs) -> Event | _Open | None:
    try:
        reading = _read(stream, found.record, scope, pairs)
    except NotUnderstood as problem:
        reason = _about(stream, f"is not understood ({problem.reason})")
        return _Open(found, "not understood", reason, problem.asset)
    if isinstance(reading, Waiting):
        return _Open(found, "waiting", reading.reason, reading.asset)
    return reading


def _read(stream: Stream, record: Record, scope: str, pairs: Pairs) -> Reading:
    try:
        return stream.read(record, scope, pairs)
    except (AttributeError, LookupError, TypeError, ValueError) as error:
        # For example a list where Binance's documentation promises a number.
        raise NotUnderstood(f"unexpected contents: {type(error).__name__}") from error


def _insert_raw(
    db: Session,
    account_id: int,
    stream: Stream,
    scope: str,
    found: Sequence[Found],
    now: datetime,
) -> dict[str, int]:
    """Skips what is saved already. Returns the row number of each new record."""
    if not found:
        return {}
    rows = [
        {
            "account_id": account_id,
            "stream": stream.name,
            "scope": scope,
            "binance_id": item.binance_id,
            "payload": item.record,
            "origin": "binance",
            "fetched_at": now,
        }
        for item in found
    ]
    statement = (
        insert_or_skip(RawRecord)
        .on_conflict_do_nothing()
        .returning(RawRecord.binance_id, RawRecord.id)
    )
    return {name: raw_id for name, raw_id in db.execute(statement, rows)}


def _those_that_count(
    db: Session, account_id: int, events: Sequence[tuple[int, Event]]
) -> Sequence[tuple[int, Event]]:
    """In Demo Trading, the funds that the history begins with include all that happened before."""
    account = db.get_one(ExchangeAccount, account_id)
    if account.kind == "real":
        return events
    start = account.history_from
    return [item for item in events if start is not None and item[1].occurred_at >= start]


def _insert_events(db: Session, account_id: int, events: Sequence[tuple[int, Event]]) -> None:
    events = _those_that_count(db, account_id, events)
    if not events:
        return
    rows = [
        {
            "account_id": account_id,
            "raw_record_id": raw_id,
            "type": event.type,
            "symbol": event.symbol,
            "order_id": event.order_id,
            "occurred_at": event.occurred_at,
            "origin": "binance",
            "note": event.note,
        }
        for raw_id, event in events
    ]
    statement = insert(Transaction).returning(Transaction.raw_record_id, Transaction.id)
    numbers = {raw_id: number for raw_id, number in db.execute(statement, rows)}
    _insert_entries(
        db, ((numbers[raw_id], entry) for raw_id, event in events for entry in event.entries)
    )


def _insert_entries(db: Session, entries: Iterable[tuple[int, Entry]]) -> None:
    rows = [
        {
            "transaction_id": transaction_id,
            "asset": entry.asset,
            "amount": entry.amount,
            "wallet": entry.wallet,
            "role": entry.role,
        }
        for transaction_id, entry in entries
    ]
    if rows:
        db.execute(insert(LedgerEntry), rows)


def _changed_since(
    db: Session,
    account_id: int,
    stream: Stream,
    scope: str,
    known: Mapping[str, Event | None],
    pairs: Pairs,
) -> set[str]:
    """Saved records are never changed, so a later change on Binance's side must be noticed."""
    if not known:
        return set()
    saved = db.execute(
        select(RawRecord.binance_id, RawRecord.payload).where(
            RawRecord.account_id == account_id,
            RawRecord.stream == stream.name,
            RawRecord.scope == scope,
            RawRecord.binance_id.in_(known),
        )
    )
    changed = set()
    for name, payload in saved:
        try:
            if _read(stream, payload, scope, pairs) == known[name]:
                continue
        except NotUnderstood:
            pass
        changed.add(name)
    return changed


def _note_open(
    db: Session, account_id: int, stream: Stream, scope: str, still_open: Sequence[_Open]
) -> None:
    if not still_open:
        return
    statement = insert_or_skip(SyncCoverage)
    statement = statement.on_conflict_do_update(
        index_elements=["account_id", "stream", "scope", "binance_id"],
        index_where=SyncCoverage.binance_id.is_not(None),
        set_={name: statement.excluded[name] for name in ("status", "reason", "asset")},
    )
    db.execute(
        statement,
        [
            {
                "account_id": account_id,
                "stream": stream.name,
                "scope": scope,
                "binance_id": item.found.binance_id,
                "status": item.status,
                "from_time": item.found.occurred_at,
                "to_time": item.found.occurred_at,
                "reason": item.reason,
                "asset": item.asset,
            }
            for item in still_open
        ],
    )


def _forget_open(
    db: Session, account_id: int, stream: Stream, scope: str, solved: Collection[str]
) -> None:
    if not solved:
        return
    db.execute(
        delete(SyncCoverage).where(
            SyncCoverage.account_id == account_id,
            SyncCoverage.stream == stream.name,
            SyncCoverage.scope == scope,
            SyncCoverage.binance_id.in_(list(solved)),
        )
    )


def count_twins_once(db: Session, account_id: int) -> int:
    """Finds rewards that Binance lists twice, and keeps the amount of only one of them.

    A Simple Earn reward can also be among the general rewards. They are the same when the coin and
    the exact amount agree and the times are close. Each is used for one match only.
    """
    pairs = db.execute(
        text(
            """
            SELECT general.id, earned.id
            FROM transactions general
            JOIN raw_records general_raw ON general_raw.id = general.raw_record_id
            JOIN ledger_entries general_entry ON general_entry.transaction_id = general.id
            JOIN ledger_entries earned_entry
              ON earned_entry.asset = general_entry.asset
             AND earned_entry.amount = general_entry.amount
            JOIN transactions earned ON earned.id = earned_entry.transaction_id
            JOIN raw_records earned_raw ON earned_raw.id = earned.raw_record_id
            WHERE general.account_id = :account_id AND earned.account_id = :account_id
              AND general.type = 'reward' AND earned.type = 'reward'
              AND general_raw.stream = :general AND earned_raw.stream = :earned
              AND earned.occurred_at - general.occurred_at BETWEEN -:within AND :within
              AND NOT EXISTS (SELECT 1 FROM transactions twin WHERE twin.duplicate_of = earned.id)
            ORDER BY greatest(earned.occurred_at - general.occurred_at,
                              general.occurred_at - earned.occurred_at), general.id, earned.id
            """
        ),
        {
            "account_id": account_id,
            "general": REWARDS_NAME,
            "earned": SIMPLE_EARN_NAME,
            "within": SAME_REWARD_WITHIN,
        },
    ).all()
    twins: dict[int, int] = {}
    used: set[int] = set()
    for general, earned in pairs:
        if general not in twins and earned not in used:
            twins[general] = earned
            used.add(earned)
    for general, earned in twins.items():
        db.execute(delete(LedgerEntry).where(LedgerEntry.transaction_id == general))
        db.execute(update(Transaction).where(Transaction.id == general).values(duplicate_of=earned))
    return len(twins)


def _forget_unreadable(db: Session, account_id: int) -> None:
    """Notes of an earlier rebuild about saved records that it could not read.

    They have the time at which the record was fetched. Notes of a sync have the record's own time,
    and stay, because they are about what Binance says now.
    """
    db.execute(
        delete(SyncCoverage).where(
            SyncCoverage.account_id == account_id,
            SyncCoverage.from_time == RawRecord.fetched_at,
            SyncCoverage.binance_id == RawRecord.binance_id,
            SyncCoverage.scope == RawRecord.scope,
            SyncCoverage.stream == RawRecord.stream,
            RawRecord.account_id == account_id,
        )
    )


def rebuild(db: Session, account_id: int) -> int:
    """Makes the ledger again from the saved records, for example after a reader was corrected.

    Entries made by hand stay as they are.
    """
    # Keeps a sync that is running from saving anything until this is done.
    db.execute(select(ExchangeAccount.id).where(ExchangeAccount.id == account_id).with_for_update())
    figures.outdate(db, account_id)
    _forget_unreadable(db, account_id)
    of_binance = (Transaction.account_id == account_id) & (Transaction.origin == "binance")
    db.execute(update(Transaction).where(of_binance).values(duplicate_of=None))
    db.execute(delete(Transaction).where(of_binance))
    pairs = known_pairs(db)
    done = 0
    last = 0
    while True:
        batch = db.scalars(
            select(RawRecord)
            .where(RawRecord.account_id == account_id, RawRecord.id > last)
            .order_by(RawRecord.id)
            .limit(BATCH)
        ).all()
        if not batch:
            break
        events: list[tuple[int, Event]] = []
        for raw in batch:
            stream = BY_NAME[raw.stream]
            # With this time, _forget_unreadable recognises the note that it may lead to.
            found = Found(raw.binance_id, raw.payload, raw.fetched_at)
            result = _sort_out(stream, found, raw.scope, pairs)
            if isinstance(result, _Open):
                _note_open(db, account_id, stream, raw.scope, [result])
            elif result is not None:
                events.append((raw.id, result))
        _insert_events(db, account_id, events)
        done += len(batch)
        last = batch[-1].id
        db.expunge_all()
    count_twins_once(db, account_id)
    return done


@dataclass(frozen=True)
class ByHand:
    """Something you add yourself, because Binance cannot supply the record."""

    type: TransactionType
    occurred_at: datetime
    received: tuple[str, Decimal] | None = None
    given: tuple[str, Decimal] | None = None
    note: str | None = None


def add_by_hand(db: Session, account_id: int, new: ByHand) -> int:
    figures.outdate(db, account_id)
    transaction = Transaction(
        account_id=account_id,
        type=new.type,
        occurred_at=new.occurred_at,
        origin="manual",
        note=new.note,
    )
    db.add(transaction)
    db.flush()
    entries = []
    if new.received:
        entries.append(Entry(new.received[0], new.received[1], None, "received"))
    if new.given:
        entries.append(Entry(new.given[0], -new.given[1], None, "given"))
    _insert_entries(db, ((transaction.id, entry) for entry in entries))
    return transaction.id


def remove_by_hand(db: Session, account_id: int, transaction_id: int) -> bool:
    """Only entries made by hand can be removed."""
    figures.outdate(db, account_id)
    removed = db.scalar(
        delete(Transaction)
        .where(
            Transaction.id == transaction_id,
            Transaction.account_id == account_id,
            Transaction.origin == "manual",
        )
        .returning(Transaction.id)
    )
    return removed is not None


def list_by_hand(db: Session, account_id: int) -> list[tuple[Transaction, list[LedgerEntry]]]:
    """The newest first."""
    rows = db.execute(
        select(Transaction, LedgerEntry)
        .join(LedgerEntry, LedgerEntry.transaction_id == Transaction.id)
        .where(Transaction.account_id == account_id, Transaction.origin == "manual")
        .order_by(Transaction.occurred_at.desc(), Transaction.id.desc(), LedgerEntry.id)
    )
    found: dict[int, tuple[Transaction, list[LedgerEntry]]] = {}
    for transaction, entry in rows:
        found.setdefault(transaction.id, (transaction, []))[1].append(entry)
    return list(found.values())
