"""Lists of what happened: your transactions, and the orders that some of them came from."""

from collections import defaultdict
from collections.abc import Collection, Iterable, Sequence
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
    Subquery,
    and_,
    case,
    cast,
    exists,
    func,
    or_,
    select,
    true,
    union_all,
)
from sqlalchemy.orm import Session, aliased

from app.portfolio.coins import MONEY, USDT
from app.portfolio.models import (
    ExchangeAccount,
    LedgerEntry,
    LotDisposal,
    OpenOrder,
    RawRecord,
    Role,
    TradingPair,
    Transaction,
    TransactionType,
)
from app.portfolio.performance import NOTHING
from app.portfolio.results import CLOSING, IS_KNOWN
from app.portfolio.streams import ORDERS

# For questions about a transaction. Adding up its entries is something else, and uses the table.
_ANY_ENTRY = aliased(LedgerEntry)
# Each coin that you had when the history began.
_BEGINNING = aliased(LedgerEntry)
# What was given for something else. Fees are apart.
SIDES = ("received", "given")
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

# A trade is a purchase or a sale. Everything else has the name of its type.
type Kind = Literal["buy", "sell"] | TransactionType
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
class Part:
    """An amount of one coin. Everything of the same kind is added up."""

    asset: str
    # Below zero when it went out.
    amount: Decimal
    wallet: str | None
    role: Role
    # Empty when nothing says what it was worth, and until the figures were worked out.
    usdt_value: Decimal | None


@dataclass(frozen=True)
class Happened:
    id: str
    kind: Kind
    occurred_at: datetime
    # The coin that was bought or sold, or that came or went.
    coin: str | None
    # What one of them was worth, in this money. An order that was filled in parts has an average.
    price: Decimal | None
    price_in: str
    by_hand: bool
    note: str | None
    parts: list[Part]
    # When it sold coins, if it is known what they had cost, and when it closed a short.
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
    kind: Kind | None = None,
    with_fee: bool = False,
) -> Transactions:
    """The newest first."""
    all_rows = _rows(account_id, wanted, kind, with_fee=with_fee)
    columns = all_rows.c
    total, fees, without_value = db.execute(
        select(
            func.count(),
            func.coalesce(func.sum(columns.fees), NOTHING),
            func.coalesce(func.sum(columns.fees_without_value), 0),
        )
    ).one()
    found = db.execute(
        select(all_rows)
        .order_by(columns.at.desc(), columns.last.desc(), columns.beginning)
        .limit(page.size)
        .offset(page.offset)
    ).all()
    return Transactions(total, fees, int(without_value), _with_parts(db, account_id, found))


def _rows(
    account_id: int, wanted: Wanted, kind: Kind | None, *, with_fee: bool = False
) -> Subquery:
    """What the list shows. All trades of an order are one row, because Binance can fill it in many
    parts. And every coin that you began with has its own.
    """
    fees = (
        select(
            LedgerEntry.transaction_id.label("paid_for"),
            (-func.sum(LedgerEntry.usdt_value)).label("value"),
            func.count().filter(LedgerEntry.usdt_value.is_(None)).label("without_value"),
        )
        .where(LedgerEntry.role == "fee")
        .group_by(LedgerEntry.transaction_id)
        .subquery()
    )
    is_trade = Transaction.type == "trade"
    is_purchase = _has_entry(
        _ANY_ENTRY.role == "received", _ANY_ENTRY.asset == TradingPair.base_asset
    )
    # A reward that Binance lists twice is shown once.
    conditions = [Transaction.account_id == account_id, Transaction.duplicate_of.is_(None)]
    if kind in ("buy", "sell"):
        conditions += [is_trade, is_purchase if kind == "buy" else ~is_purchase]
    elif kind is not None:
        conditions.append(Transaction.type == kind)
    if wanted.coin is not None:
        # The list says what a fee was worth, and not in which coin it was paid.
        conditions.append(_has_entry(_ANY_ENTRY.asset == wanted.coin, _ANY_ENTRY.role != "fee"))
    each = (
        select(
            Transaction.id,
            Transaction.occurred_at,
            case(
                (_BEGINNING.id.is_not(None), func.concat("coin ", _BEGINNING.id)),
                (
                    and_(is_trade, Transaction.order_id.is_not(None)),
                    func.concat(Transaction.symbol, " ", Transaction.order_id),
                ),
                else_=func.concat("transaction ", Transaction.id),
            ).label("row"),
            case((~is_trade, Transaction.type), (is_purchase, "buy"), else_="sell").label("kind"),
            Transaction.symbol,
            _BEGINNING.id.label("beginning"),
            (_matches(wanted.search) if wanted.search else true()).label("matches"),
            fees,
        )
        .outerjoin(TradingPair, TradingPair.symbol == Transaction.symbol)
        .outerjoin(
            _BEGINNING,
            and_(Transaction.type == "starting funds", _BEGINNING.transaction_id == Transaction.id),
        )
        .outerjoin(fees, fees.c.paid_for == Transaction.id)
        .where(*conditions)
        .subquery()
    )
    # An order belongs to the day on which it ended. When a part of it matches, all of it does.
    at = func.max(each.c.occurred_at)
    whole: list[ColumnElement[bool]] = [func.bool_or(each.c.matches)]
    if with_fee:
        whole.append(func.count(each.c.paid_for) > 0)
    if wanted.since is not None:
        whole.append(at >= wanted.since)
    if wanted.until is not None:
        whole.append(at < wanted.until)
    return (
        select(
            each.c.row.label("id"),
            each.c.kind,
            each.c.symbol,
            each.c.beginning,
            at.label("at"),
            func.max(each.c.id).label("last"),
            func.array_agg(each.c.id).label("transactions"),
            func.sum(each.c.value).label("fees"),
            func.sum(each.c.without_value).label("fees_without_value"),
        )
        .group_by(each.c.row, each.c.kind, each.c.symbol, each.c.beginning)
        .having(and_(*whole))
        .subquery()
    )


def _matches(search: str) -> ColumnElement[bool]:
    numbers = [RawRecord.payload[name].astext == search for name in _NAMES_OF_NUMBERS]
    return or_(
        Transaction.symbol.icontains(search, autoescape=True),
        Transaction.note.icontains(search, autoescape=True),
        _has_entry(_ANY_ENTRY.asset.istartswith(search, autoescape=True), _ANY_ENTRY.role != "fee"),
        exists().where(RawRecord.id == Transaction.raw_record_id, or_(*numbers)),
    )


def _has_entry(*conditions: ColumnElement[bool]) -> ColumnElement[bool]:
    """A coin that you began with only has its own entry."""
    is_its_own = or_(_BEGINNING.id.is_(None), _ANY_ENTRY.id == _BEGINNING.id)
    return exists().where(_ANY_ENTRY.transaction_id == Transaction.id, is_its_own, *conditions)


def _with_parts(db: Session, account_id: int, found: Sequence[Any]) -> list[Happened]:
    numbers = [number for row in found for number in row.transactions]
    records = {
        each.id: each for each in db.scalars(select(Transaction).where(Transaction.id.in_(numbers)))
    }
    entries: dict[int, list[LedgerEntry]] = defaultdict(list)
    for entry in db.scalars(
        select(LedgerEntry).where(LedgerEntry.transaction_id.in_(numbers)).order_by(LedgerEntry.id)
    ):
        entries[entry.transaction_id].append(entry)
    gains: dict[int, Decimal | None] = {
        number: gain
        for number, gain in db.execute(
            select(LotDisposal.transaction_id, _profit())
            .where(_closes_a_trade(account_id), LotDisposal.transaction_id.in_(numbers))
            .group_by(LotDisposal.transaction_id)
        )
        if number is not None
    }
    symbols = {row.symbol for row in found}
    pairs = {
        pair.symbol: pair
        for pair in db.scalars(select(TradingPair).where(TradingPair.symbol.in_(symbols)))
    }
    rows = []
    for row in found:
        parts = _add_up(
            entry
            for number in sorted(row.transactions)
            for entry in entries[number]
            if row.beginning in (None, entry.id)
        )
        pair = pairs.get(row.symbol) if row.kind in ("buy", "sell") else None
        coin, price = _of_pair(parts, pair) if pair else _of_coin(parts)
        profits = [gains[number] for number in row.transactions if number in gains]
        known = [profit for profit in profits if profit is not None]
        last = records[row.last]
        rows.append(
            Happened(
                id=row.id,
                kind=row.kind,
                occurred_at=row.at,
                coin=coin,
                price=price,
                price_in=pair.quote_asset if pair else USDT,
                by_hand=last.origin == "manual",
                note=last.note,
                parts=parts,
                profit=sum(known, NOTHING) if known and len(known) == len(profits) else None,
            )
        )
    return rows


def _add_up(entries: Iterable[LedgerEntry]) -> list[Part]:
    """One part without a known value makes that of the whole unknown."""
    found: dict[tuple[str, str, str | None], Part] = {}
    for entry in entries:
        key = entry.asset, entry.role, entry.wallet
        amount, value = entry.amount, entry.usdt_value
        if (before := found.get(key)) is not None:
            amount += before.amount
            value = (
                None if value is None or before.usdt_value is None else value + before.usdt_value
            )
        found[key] = Part(entry.asset, amount, entry.wallet, entry.role, value)
    return list(found.values())


def _of_pair(parts: Iterable[Part], pair: TradingPair) -> tuple[str, Decimal | None]:
    """The coin that was bought or sold, and its average price."""
    amounts = {part.asset: abs(part.amount) for part in parts if part.role in SIDES}
    coins, money = (amounts.get(asset) for asset in (pair.base_asset, pair.quote_asset))
    return pair.base_asset, money / coins if coins and money else None


def _of_coin(parts: Sequence[Part]) -> tuple[str | None, Decimal | None]:
    """When one coin became another, it is about the one that is not money. When neither of them is,
    it is about the one that you got. The price was the one on the market."""
    sides = [part for part in parts if part.role in SIDES]
    if not sides:
        # It only went from one of your wallets to another.
        return next((part.asset for part in parts if part.role == "moved"), None), None
    part = min(
        sides, key=lambda part: (part.asset == USDT, part.asset in MONEY, part.role != "received")
    )
    return part.asset, part.usdt_value / part.amount if part.usdt_value is not None else None


def _closes_a_trade(account_id: int) -> ColumnElement[bool]:
    return and_(
        LotDisposal.account_id == account_id,
        LotDisposal.kind.in_(CLOSING),
        LotDisposal.asset.not_in(MONEY),
    )


def _profit() -> ColumnElement[Decimal | None]:
    """Nothing when a part of the coins came from nowhere, because then it is not known."""
    return case((func.bool_and(IS_KNOWN), func.sum(LotDisposal.realised_pnl)))


@dataclass(frozen=True)
class Choices:
    """What there is to choose from in the filters."""

    # How many rows the list has of each. The most frequent first.
    kinds: dict[Kind, int]
    coins: list[str]


def choices(db: Session, account_id: int) -> Choices:
    everything = _rows(account_id, Wanted(), None)
    number = func.count()
    kinds = db.execute(
        select(everything.c.kind, number)
        .group_by(everything.c.kind)
        .order_by(number.desc(), everything.c.kind)
    )
    coins = db.scalars(
        select(LedgerEntry.asset)
        .join(Transaction, Transaction.id == LedgerEntry.transaction_id)
        .where(
            Transaction.account_id == account_id,
            Transaction.duplicate_of.is_(None),
            LedgerEntry.role != "fee",
        )
        .distinct()
        .order_by(LedgerEntry.asset)
    )
    return Choices({kind: count for kind, count in kinds}, list(coins))


# --- Orders ---


@dataclass(frozen=True)
class Order:
    symbol: str
    # The coin that it buys or sells, and what its prices are in. Without them when Binance does not
    # list the pair any more.
    coin: str | None
    price_in: str | None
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
    # For a sale, if it is known what the coins had cost, and for closing a short.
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
        .where(_closes_a_trade(account_id), LotDisposal.order_id.in_(numbers))
        .group_by(LotDisposal.symbol, LotDisposal.order_id)
    )
    profit_of = {(symbol, number): gain for symbol, number, gain in gains}
    symbols = {row.symbol for row in found}
    pairs = {
        pair.symbol: (pair.base_asset, pair.quote_asset)
        for pair in db.scalars(select(TradingPair).where(TradingPair.symbol.in_(symbols)))
    }
    rows = []
    for row in found:
        key = row.symbol, row.order_id
        coins, money, value, fees = traded.get(key, (None, None, None, None))
        coin, price_in = pairs.get(row.symbol, (None, None))
        rows.append(
            Order(
                row.symbol,
                coin,
                price_in,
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
