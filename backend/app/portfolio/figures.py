"""Keeps the figures of an account: loads the history for them, and saves what profit.py works out.

A change of the history only notes that the figures are out of date. The sync program then works
them out again, because that can need prices from Binance. Until then the old ones stay.
"""

from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from itertools import groupby
from typing import Any

from sqlalchemy import TableValuedAlias, column, delete, func, literal, select, update
from sqlalchemy.dialects.postgresql import ARRAY, insert
from sqlalchemy.orm import Session

from app.core.models import Base
from app.engine.models import Fill, Position, PositionClose
from app.portfolio.models import (
    Balance,
    BalanceDifference,
    ExchangeAccount,
    FigureGap,
    Figures,
    LedgerEntry,
    Lot,
    LotDisposal,
    PortfolioSnapshot,
    RawRecord,
    Role,
    SnapshotAsset,
    Transaction,
)
from app.portfolio.profit import Amount, LedgerEvent, PositionTrade, Results
from app.risk.rules import coin_of

RESULTS = (Lot, LotDisposal, PortfolioSnapshot, SnapshotAsset, FigureGap)
DECIMALS = 18


@dataclass(frozen=True)
class History:
    """Everything that the figures of an account are worked out from, except prices."""

    # Which change of the history this includes.
    change: int
    # When the balances were read. Empty before the first sync.
    until: datetime | None
    events: list[LedgerEvent]
    # The coins that need a price now.
    coins: set[str]


def outdate(db: Session, account_id: int) -> None:
    """Do this before changing the history, so that two programs never wait for each other. The
    engine does it after booking the trades of a position, because these count for that position."""
    _keep_account(db, account_id)
    statement = insert(Figures).values(account_id=account_id, wanted=1)
    db.execute(
        statement.on_conflict_do_update(
            index_elements=["account_id"], set_={"wanted": Figures.wanted + 1}
        )
    )


def clear(db: Session, account_id: int) -> None:
    """For when the history begins again. Its old figures do not mean anything any more."""
    outdate(db, account_id)
    for table in RESULTS:
        db.execute(delete(table).where(table.account_id == account_id))
    db.execute(
        update(Figures)
        .where(Figures.account_id == account_id)
        .values(as_of=None, worked_out_at=None, error=None)
    )


def coins_that_count(db: Session, account_id: int) -> set[str]:
    """The coins that you have, and those that open shorts sold and will buy back."""
    owned = db.scalars(select(Balance.asset).where(Balance.account_id == account_id))
    sold = db.scalars(
        select(Position.symbol).where(
            Position.account_id == account_id,
            Position.side == "short",
            Position.closed_at.is_(None),
        )
    )
    return {*owned, *map(coin_of, sold)}


def load_history(db: Session, account_id: int) -> History | None:
    """None when the figures are up to date."""
    state = db.get(Figures, account_id)
    if state is None or state.wanted == state.done:
        return None
    until = db.get_one(ExchangeAccount, account_id).updated_at
    if until is None:
        return History(state.wanted, None, [], set())
    events = [*_transactions(db, account_id, until)]
    # Others were opened before your history started again.
    opened = {trade.position for event in events for trade in event.positions if trade.opened}
    events += [*_ends(db, opened, until), *_differences(db, account_id)]
    # Keeps the order of everything that happened at the same moment.
    events.sort(key=lambda event: event.occurred_at)
    return History(state.wanted, until, events, coins_that_count(db, account_id))


def _transactions(db: Session, account_id: int, until: datetime) -> Iterable[LedgerEvent]:
    """What happened later is left out, because the balances do not include it yet."""
    by_bot = _position_trades(db, account_id)
    rows = db.execute(
        select(
            Transaction.id,
            Transaction.type,
            Transaction.occurred_at,
            Transaction.symbol,
            Transaction.order_id,
            RawRecord.binance_id,
            LedgerEntry.id,
            LedgerEntry.asset,
            LedgerEntry.amount,
            LedgerEntry.role,
        )
        .join(LedgerEntry, LedgerEntry.transaction_id == Transaction.id)
        .outerjoin(RawRecord, RawRecord.id == Transaction.raw_record_id)
        .where(Transaction.account_id == account_id, Transaction.occurred_at <= until)
        .order_by(
            Transaction.occurred_at,
            Transaction.type != "starting funds",
            Transaction.raw_record_id.nulls_last(),
            Transaction.id,
            LedgerEntry.id,
        )
    )
    for transaction, entries in groupby(rows, key=lambda row: tuple(row[:6])):
        number, kind, occurred_at, symbol, order_id, trade = transaction
        amounts = tuple(
            Amount(asset, amount, role, entry_id) for *_, entry_id, asset, amount, role in entries
        )
        positions = tuple(by_bot.get((symbol, trade), ())) if kind == "trade" else ()
        yield LedgerEvent(kind, occurred_at, amounts, number, symbol, order_id, positions)


def _position_trades(
    db: Session, account_id: int
) -> Mapping[tuple[str, str], Sequence[PositionTrade]]:
    """What the trades of the bot did with its positions, by the pair and Binance's number of the
    trade. Also your own trades that sold the coins of a long."""
    found: dict[tuple[str, str], list[PositionTrade]] = defaultdict(list)
    trade = Fill.symbol, Fill.binance_trade_id, Position.id
    mine = Fill.account_id == account_id
    opened = (
        select(*trade, Fill.quantity).join(Position, Position.order_id == Fill.order_id).where(mine)
    )
    closed = (
        select(*trade, PositionClose.quantity)
        .join(PositionClose, PositionClose.fill_id == Fill.id)
        .join(Position, Position.id == PositionClose.position_id)
        .where(mine)
    )
    for query, is_opening in ((opened, True), (closed, False)):
        for symbol, number, position, quantity in db.execute(query):
            found[symbol, str(number)].append(PositionTrade(position, is_opening, quantity))
    return found


def _ends(db: Session, positions: Collection[int], until: datetime) -> Iterable[LedgerEvent]:
    """After its last trade, a position can have a rest that is too small for another one."""
    rows = db.execute(
        select(Position.id, Position.symbol, Position.closed_at)
        .where(Position.id.in_(positions), Position.closed_at <= until)
        .order_by(Position.id)
    )
    for number, symbol, closed_at in rows:
        if closed_at is not None:
            ended = PositionTrade(number, opened=False, quantity=Decimal(0))
            yield LedgerEvent("position closed", closed_at, (), symbol=symbol, positions=(ended,))


def _differences(db: Session, account_id: int) -> Iterable[LedgerEvent]:
    """Also the coins that add up. profit.py needs them when a record in between is missing."""
    rows = db.execute(
        select(BalanceDifference.asset, BalanceDifference.difference, BalanceDifference.since)
        .where(BalanceDifference.account_id == account_id)
        .order_by(BalanceDifference.asset)
    )
    for asset, difference, since in rows:
        role: Role = "received" if difference > 0 else "given"
        yield LedgerEvent("difference", since, (Amount(asset, difference, role),))


def note_progress(db: Session, account_id: int, done: int, total: int) -> None:
    db.execute(
        update(Figures)
        .where(Figures.account_id == account_id)
        .values(prices_done=done, prices_total=total)
    )


def note_problem(db: Session, account_id: int, reason: str) -> None:
    db.execute(update(Figures).where(Figures.account_id == account_id).values(error=reason))


def save(db: Session, account_id: int, history: History, results: Results, now: datetime) -> bool:
    """Replaces the figures. False when the history was changed again in the meantime."""
    _keep_account(db, account_id)
    state = db.get_one(Figures, account_id, with_for_update=True, populate_existing=True)
    if state.wanted != history.change:
        return False
    _save_values(db, account_id, results)
    for table, rows in _rows(results).items():
        _replace(db, table, account_id, rows)
    state.done = history.change
    state.as_of, state.worked_out_at = history.until, now
    state.prices_done, state.prices_total, state.error = 0, None, None
    return True


def _keep_account(db: Session, account_id: int) -> None:
    """Always comes before a lock on the figures. A rebuild locks both of them in this order too."""
    db.execute(
        select(ExchangeAccount.id)
        .where(ExchangeAccount.id == account_id)
        .with_for_update(read=True, key_share=True)
    )


def _save_values(db: Session, account_id: int, results: Results) -> None:
    saved = db.execute(
        select(LedgerEntry.id, LedgerEntry.usdt_value, LedgerEntry.price_source)
        .join(Transaction, Transaction.id == LedgerEntry.transaction_id)
        .where(Transaction.account_id == account_id)
    ).all()
    changed = []
    for number, old_value, old_source in saved:
        value, source = results.values.get(number, (None, None))
        if (_rounded(value), source) != (old_value, old_source):
            changed.append((number, _rounded(value), source))
    if changed:
        new = _as_table(LedgerEntry, ["id", "usdt_value", "price_source"], changed)
        db.execute(
            update(LedgerEntry)
            .where(LedgerEntry.id == new.c.id)
            .values(usdt_value=new.c.usdt_value, price_source=new.c.price_source)
            .execution_options(synchronize_session=False)
        )


def _rows(results: Results) -> Mapping[type[Base], list[dict[str, Any]]]:
    return {
        Lot: [
            {
                "number": lot.number,
                "asset": lot.asset,
                "transaction_id": lot.transaction_id,
                "acquired_at": lot.acquired_at,
                "quantity": lot.quantity,
                "cost_usdt": lot.cost,
                "remaining": lot.remaining,
            }
            for lot in results.lots
        ],
        LotDisposal: [
            {
                "number": number,
                "lot_number": disposal.lot.number if disposal.lot else None,
                "transaction_id": disposal.transaction_id,
                "kind": disposal.kind,
                "asset": disposal.asset,
                "symbol": disposal.symbol,
                "order_id": disposal.order_id,
                "occurred_at": disposal.occurred_at,
                "quantity": disposal.quantity,
                "proceeds_usdt": disposal.proceeds,
                "fee_usdt": disposal.fee,
                "cost_usdt": disposal.cost,
                "realised_pnl": disposal.gain,
                "held_seconds": None
                if disposal.held is None
                else int(disposal.held.total_seconds()),
            }
            for number, disposal in enumerate(results.disposals, 1)
        ],
        PortfolioSnapshot: [
            {
                "day": day.day,
                "value": day.value,
                "put_in": day.totals.put_in,
                "taken_out": day.totals.taken_out,
                "realised": day.totals.realised,
                "unrealised": day.unrealised,
                "rewards": day.totals.rewards,
                "withdrawn_gains": day.totals.withdrawn_gains,
                "withdrawal_fees": day.totals.withdrawal_fees,
                "trading_fees": day.totals.trading_fees,
                "trades": day.totals.trades,
                "growth_index": day.growth_index,
                "complete": day.complete,
            }
            for day in results.days
        ],
        SnapshotAsset: [
            {
                "day": day.day,
                "asset": asset,
                "quantity": holding.quantity,
                "price": holding.price,
                "value": holding.value,
                "cost": holding.cost,
                "in_shorts": holding.in_shorts,
                "shorts_entry": holding.shorts_entry,
            }
            for day in results.days
            for asset, holding in day.holdings.items()
        ],
        FigureGap: [
            {
                "kind": gap.kind,
                "asset": gap.asset,
                "from_day": gap.from_day,
                "to_day": gap.to_day,
                "quantity": gap.quantity,
            }
            for gap in results.gaps
        ],
    }


def _replace(
    db: Session, table: type[Base], account_id: int, rows: Sequence[dict[str, Any]]
) -> None:
    """Writes only what is different from before, which is little after most syncs."""
    columns = table.__table__.columns
    keys = [column.name for column in table.__table__.primary_key if column.name != "account_id"]
    others = [column.name for column in columns if column.name not in {"account_id", *keys}]
    names, size = [*keys, *others], len(keys)
    of_account = columns["account_id"] == account_id

    before = db.execute(select(*(columns[name] for name in names)).where(of_account))
    saved = {tuple(row[:size]): tuple(row) for row in before}
    changed = []
    for row in rows:
        values = tuple(_rounded(row[name]) for name in names)
        if saved.pop(values[:size], None) != values:
            changed.append(values)
    if saved:
        gone = _as_table(table, keys, list(saved))
        same = [columns[name] == gone.c[name] for name in keys]
        db.execute(delete(table).where(of_account, *same))
    if changed:
        new = _as_table(table, names, changed)
        statement = insert(table).from_select(
            ["account_id", *names], select(literal(account_id), *(new.c[name] for name in names))
        )
        db.execute(
            statement.on_conflict_do_update(
                index_elements=["account_id", *keys],
                set_={name: statement.excluded[name] for name in others},
            )
        )


def _as_table(
    like: type[Base], names: Sequence[str], rows: Sequence[tuple[Any, ...]]
) -> TableValuedAlias:
    """Sends all rows at once, one list for each column. That is much faster than row by row."""
    types = [like.__table__.columns[name].type for name in names]
    lists = [
        literal(list(values), ARRAY(of_type))
        for values, of_type in zip(zip(*rows, strict=True), types, strict=True)
    ]
    as_columns = [column(name, of_type) for name, of_type in zip(names, types, strict=True)]
    return func.unnest(*lists).table_valued(*as_columns, name="new").render_derived()


def _rounded(value: Any) -> Any:
    return round(value, DECIMALS) if isinstance(value, Decimal) else value
