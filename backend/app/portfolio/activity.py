"""Lists of what happened: your transactions, and the orders that some of them came from."""

from collections import defaultdict
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import (
    BigInteger,
    ColumnElement,
    Numeric,
    Select,
    String,
    and_,
    case,
    cast,
    exists,
    func,
    or_,
    select,
    union_all,
)
from sqlalchemy.orm import Session, aliased

from app.portfolio.coins import MONEY
from app.portfolio.models import (
    ExchangeAccount,
    LedgerEntry,
    LotDisposal,
    OpenOrder,
    RawRecord,
    TradingPair,
    Transaction,
    TransactionType,
)
from app.portfolio.performance import NOTHING
from app.portfolio.streams import ORDERS

# For questions about a transaction. Adding up its entries is something else, and uses the table.
_ANY_ENTRY = aliased(LedgerEntry)
# Where Binance's records have a number or an address that you may be looking for.
_NAMES_OF_NUMBERS = (
    "id",
    "orderId",
    "txId",
    "address",
    "tranId",
    "transId",
    "quoteId",
    "orderNo",
    "orderNumber",
    "transactionId",
    "purchaseId",
    "redeemId",
    "withdrawOrderId",
)

type OrderState = Literal["open", "filled", "not filled"]
type Side = Literal["BUY", "SELL"]


@dataclass(frozen=True)
class Page:
    number: int = 1
    size: int = 50

    @property
    def offset(self) -> int:
        return (self.number - 1) * self.size


@dataclass(frozen=True)
class Wanted:
    """What to look for. Everything that is empty matches."""

    coin: str | None = None
    since: datetime | None = None
    # Not included any more.
    until: datetime | None = None
    # A coin, a pair, a word from a note, or the whole number or address of a record.
    search: str = ""


# --- Transactions ---


@dataclass(frozen=True)
class Happened:
    transaction: Transaction
    entries: list[LedgerEntry]
    # Only when it sold coins, and when it is known what they had cost.
    profit: Decimal | None


@dataclass(frozen=True)
class Transactions:
    total: int
    # Of all that match, in USDT. Nobody knows what some fees were worth, or not yet.
    fees: Decimal
    fees_without_value: int
    rows: list[Happened]


def transactions(
    db: Session,
    account_id: int,
    wanted: Wanted,
    page: Page,
    *,
    kind: TransactionType | None = None,
    with_fee: bool = False,
) -> Transactions:
    """The newest first."""
    conditions = _matching(account_id, wanted)
    if kind is not None:
        conditions.append(Transaction.type == kind)
    if with_fee:
        conditions.append(_has_entry(_ANY_ENTRY.role == "fee"))
    total = db.scalar(select(func.count()).select_from(Transaction).where(*conditions)) or 0
    fees, without_value = db.execute(
        select(
            func.coalesce(-func.sum(LedgerEntry.usdt_value), NOTHING),
            func.count().filter(LedgerEntry.usdt_value.is_(None)),
        )
        .join(Transaction, Transaction.id == LedgerEntry.transaction_id)
        .where(LedgerEntry.role == "fee", *conditions)
    ).one()
    found = db.scalars(
        select(Transaction)
        .where(*conditions)
        .order_by(Transaction.occurred_at.desc(), Transaction.id.desc())
        .limit(page.size)
        .offset(page.offset)
    ).all()
    numbers = [transaction.id for transaction in found]
    entries: dict[int, list[LedgerEntry]] = defaultdict(list)
    for entry in db.scalars(
        select(LedgerEntry).where(LedgerEntry.transaction_id.in_(numbers)).order_by(LedgerEntry.id)
    ):
        entries[entry.transaction_id].append(entry)
    profits = db.execute(
        select(LotDisposal.transaction_id, _profit())
        .where(_is_sale(account_id), LotDisposal.transaction_id.in_(numbers))
        .group_by(LotDisposal.transaction_id)
    )
    profit_of: dict[int | None, Decimal | None] = {number: gain for number, gain in profits}
    return Transactions(
        total,
        fees,
        without_value,
        [Happened(each, entries[each.id], profit_of.get(each.id)) for each in found],
    )


def _matching(account_id: int, wanted: Wanted) -> list[ColumnElement[bool]]:
    # A reward that Binance lists twice is shown once.
    conditions = [Transaction.account_id == account_id, Transaction.duplicate_of.is_(None)]
    if wanted.since is not None:
        conditions.append(Transaction.occurred_at >= wanted.since)
    if wanted.until is not None:
        conditions.append(Transaction.occurred_at < wanted.until)
    if wanted.coin is not None:
        conditions.append(_has_entry(_ANY_ENTRY.asset == wanted.coin))
    if wanted.search:
        numbers = [RawRecord.payload[name].astext == wanted.search for name in _NAMES_OF_NUMBERS]
        has_number = exists().where(RawRecord.id == Transaction.raw_record_id, or_(*numbers))
        conditions.append(
            or_(
                Transaction.symbol.icontains(wanted.search, autoescape=True),
                Transaction.note.icontains(wanted.search, autoescape=True),
                _has_entry(_ANY_ENTRY.asset.istartswith(wanted.search, autoescape=True)),
                has_number,
            )
        )
    return conditions


def _has_entry(condition: ColumnElement[bool]) -> ColumnElement[bool]:
    return exists().where(_ANY_ENTRY.transaction_id == Transaction.id, condition)


def _is_sale(account_id: int) -> ColumnElement[bool]:
    return and_(
        LotDisposal.account_id == account_id,
        LotDisposal.kind == "sale",
        LotDisposal.asset.not_in(MONEY),
    )


def _profit() -> ColumnElement[Decimal | None]:
    """Nothing when a part of the coins came from nowhere, because then it is not known."""
    is_known = func.bool_and(LotDisposal.lot_number.is_not(None))
    return case((is_known, func.sum(LotDisposal.realised_pnl)))


@dataclass(frozen=True)
class Choices:
    """What there is to choose from in the filters."""

    types: dict[TransactionType, int]
    coins: list[str]


def choices(db: Session, account_id: int) -> Choices:
    mine = Transaction.account_id == account_id, Transaction.duplicate_of.is_(None)
    number = func.count()
    types = db.execute(
        select(Transaction.type, number)
        .where(*mine)
        .group_by(Transaction.type)
        .order_by(number.desc(), Transaction.type)
    )
    coins = db.scalars(
        select(LedgerEntry.asset)
        .join(Transaction, Transaction.id == LedgerEntry.transaction_id)
        .where(*mine)
        .distinct()
        .order_by(LedgerEntry.asset)
    )
    return Choices({kind: count for kind, count in types}, list(coins))


# --- Orders ---


@dataclass(frozen=True)
class Order:
    symbol: str
    order_id: int
    side: str
    type: str
    # As Binance calls it.
    status: str
    # Empty for an order that takes the best price it can get.
    price: Decimal | None
    stop_price: Decimal | None
    quantity: Decimal
    executed_quantity: Decimal
    placed_at: datetime
    # From its trades. Empty when it had none.
    average_price: Decimal | None
    value: Decimal | None
    fees: Decimal | None
    # Only for a sale, and when it is known what the coins had cost.
    profit: Decimal | None


@dataclass(frozen=True)
class Orders:
    total: int
    rows: list[Order]


_STATES: dict[OrderState, Collection[str]] = {
    "open": ("NEW", "PARTIALLY_FILLED"),
    "filled": ("FILLED",),
    "not filled": ("CANCELED", "REJECTED", "EXPIRED", "EXPIRED_IN_MATCH"),
}


def orders(
    db: Session,
    account: ExchangeAccount,
    wanted: Wanted,
    page: Page,
    *,
    state: OrderState | None = None,
    side: Side | None = None,
) -> Orders:
    """The newest first. Also those that are still open."""
    all_orders = union_all(_finished_orders(account), _open_orders(account)).subquery()
    columns = all_orders.c
    conditions: list[ColumnElement[bool]] = []
    if state is not None:
        conditions.append(columns.status.in_(_STATES[state]))
    if side is not None:
        conditions.append(columns.side == side)
    if wanted.since is not None:
        conditions.append(columns.placed_at >= wanted.since)
    if wanted.until is not None:
        conditions.append(columns.placed_at < wanted.until)
    if wanted.coin is not None:
        is_part = or_(TradingPair.base_asset == wanted.coin, TradingPair.quote_asset == wanted.coin)
        conditions.append(exists().where(TradingPair.symbol == columns.symbol, is_part))
    if wanted.search:
        conditions.append(
            or_(
                columns.symbol.icontains(wanted.search, autoescape=True),
                cast(columns.order_id, String) == wanted.search,
            )
        )
    total = db.scalar(select(func.count()).select_from(all_orders).where(*conditions)) or 0
    found = db.execute(
        select(all_orders)
        .where(*conditions)
        .order_by(columns.placed_at.desc(), columns.order_id.desc(), columns.symbol)
        .limit(page.size)
        .offset(page.offset)
    ).all()
    return Orders(total, _with_trades(db, account.id, found))


def _finished_orders(account: ExchangeAccount) -> Select[*tuple[Any, ...]]:
    field = RawRecord.payload

    def number(name: str) -> ColumnElement[Decimal]:
        return cast(field[name].astext, Numeric)

    def moment(name: str) -> ColumnElement[datetime]:
        return func.to_timestamp(number(name) / 1000)

    conditions = [RawRecord.account_id == account.id, RawRecord.stream == ORDERS]
    if account.history_from is not None:
        # From before you started again. Those belong to a history that is gone.
        conditions.append(moment("updateTime") >= account.history_from)
    return select(
        RawRecord.scope.label("symbol"),
        cast(field["orderId"].astext, BigInteger).label("order_id"),
        field["side"].astext.label("side"),
        field["type"].astext.label("type"),
        field["status"].astext.label("status"),
        number("price").label("price"),
        number("stopPrice").label("stop_price"),
        number("origQty").label("quantity"),
        number("executedQty").label("executed_quantity"),
        moment("time").label("placed_at"),
    ).where(*conditions)


def _open_orders(account: ExchangeAccount) -> Select[*tuple[Any, ...]]:
    is_finished = exists().where(
        RawRecord.account_id == account.id,
        RawRecord.stream == ORDERS,
        RawRecord.scope == OpenOrder.symbol,
        RawRecord.binance_id == cast(OpenOrder.order_id, String),
    )
    return select(
        OpenOrder.symbol,
        OpenOrder.order_id,
        OpenOrder.side,
        OpenOrder.type,
        case((OpenOrder.executed_quantity > 0, "PARTIALLY_FILLED"), else_="NEW"),
        OpenOrder.price,
        OpenOrder.stop_price,
        OpenOrder.quantity,
        OpenOrder.executed_quantity,
        OpenOrder.placed_at,
    ).where(OpenOrder.account_id == account.id, ~is_finished)


def _with_trades(db: Session, account_id: int, found: Sequence[Any]) -> list[Order]:
    numbers = [row.order_id for row in found]
    is_base, is_fee = LedgerEntry.asset == TradingPair.base_asset, LedgerEntry.role == "fee"
    quantity = func.sum(func.abs(LedgerEntry.amount))
    worth = func.sum(func.abs(LedgerEntry.usdt_value))
    trades = db.execute(
        select(
            Transaction.symbol,
            Transaction.order_id,
            quantity.filter(~is_fee, is_base),
            quantity.filter(~is_fee, ~is_base),
            worth.filter(~is_fee, is_base),
            worth.filter(is_fee),
        )
        .join(LedgerEntry, LedgerEntry.transaction_id == Transaction.id)
        .join(TradingPair, TradingPair.symbol == Transaction.symbol)
        .where(Transaction.account_id == account_id, Transaction.order_id.in_(numbers))
        .group_by(Transaction.symbol, Transaction.order_id)
    )
    traded = {
        (symbol, number): (coins, money, value, fees)
        for symbol, number, coins, money, value, fees in trades
    }
    gains = db.execute(
        select(LotDisposal.symbol, LotDisposal.order_id, _profit())
        .where(_is_sale(account_id), LotDisposal.order_id.in_(numbers))
        .group_by(LotDisposal.symbol, LotDisposal.order_id)
    )
    profit_of = {(symbol, number): gain for symbol, number, gain in gains}
    rows = []
    for row in found:
        key = row.symbol, row.order_id
        coins, money, value, fees = traded.get(key, (None, None, None, None))
        rows.append(
            Order(
                row.symbol,
                row.order_id,
                row.side,
                row.type,
                row.status,
                row.price or None,
                row.stop_price or None,
                row.quantity,
                row.executed_quantity,
                row.placed_at,
                average_price=money / coins if coins and money else None,
                value=value,
                fees=fees,
                profit=profit_of.get(key),
            )
        )
    return rows
