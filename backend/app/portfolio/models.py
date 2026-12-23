"""Tables for the Binance connection and your history. docs/proposal.md explains them."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal, TypeAliasType, get_args

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Identity, Index, Text, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.models import Base
from app.core.settings import AccountKind

type KeyType = Literal["ed25519", "hmac"]
type KeyStatus = Literal["preparing", "checking", "connected", "failing", "refused"]
type Wallet = Literal["spot", "funding", "earn"]
type Trigger = Literal["first", "manual", "scheduled"]
type RunStatus = Literal["waiting", "running", "finished", "failed", "stopped"]
type CoverageStatus = Literal["complete", "unavailable", "waiting", "not understood"]
type Origin = Literal["binance", "statement", "manual"]
type TransactionType = Literal[
    "trade",
    "convert",
    "dust",
    "deposit",
    "withdrawal",
    "fiat deposit",
    "fiat withdrawal",
    "card purchase",
    "card sale",
    "p2p",
    "pay",
    "reward",
    "earn",
    "transfer",
    "starting funds",
]
# "moved" stays inside the portfolio. "paid in" and "paid out" is money that went past the balance,
# such as a card payment: it cancels out the same amount given or received in the transaction.
type Role = Literal["received", "given", "fee", "moved", "paid in", "paid out"]


def one_of(column: str, allowed: TypeAliasType) -> CheckConstraint:
    values = ", ".join(f"'{value}'" for value in get_args(allowed.__value__))
    return CheckConstraint(f"{column} IN ({values})", name=column)


class ExchangeAccount(Base):
    """One Binance account. Its history stays here after it is disconnected."""

    __tablename__ = "exchange_accounts"
    __table_args__ = (
        one_of("kind", AccountKind),
        CheckConstraint("kind = 'demo' OR history_from IS NULL", name="real_history_is_whole"),
        Index("one_history_per_account", "exchange", "kind", "exchange_user_id", unique=True),
        Index(
            "one_connected_account",
            "kind",
            unique=True,
            postgresql_where=text("disconnected_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    exchange: Mapped[str]
    kind: Mapped[AccountKind] = mapped_column(Text)
    # Binance's own number for the account. It tells two accounts apart, whatever key they use.
    exchange_user_id: Mapped[str | None]
    account_type: Mapped[str | None]
    maker_fee: Mapped[Decimal | None]
    taker_fee: Mapped[Decimal | None]
    # Wallets that this app does not read but that have money in them, with their value in USDT.
    other_wallets: Mapped[dict[str, Any] | None]
    connected_at: Mapped[datetime]
    disconnected_at: Mapped[datetime | None]
    # When the balances were last read. The history is compared with them as of this moment.
    updated_at: Mapped[datetime | None]
    # Only for Demo Trading, which hands out coins without a record. Its history begins at this
    # moment, with what you had then. Empty until the first sync, and after you start again.
    history_from: Mapped[datetime | None]


class BinanceCredential(Base):
    """A stored key. The web API can write the sealed parts, but cannot open them."""

    __tablename__ = "binance_credentials"
    __table_args__ = (
        one_of("account_kind", AccountKind),
        one_of("key_type", KeyType),
        one_of("status", KeyStatus),
        Index("one_credential", "account_kind", unique=True),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    account_kind: Mapped[AccountKind] = mapped_column(Text)
    # Unknown until Binance has said whose key it is.
    account_id: Mapped[int | None] = mapped_column(ForeignKey("exchange_accounts.id"))
    key_type: Mapped[str]
    public_key: Mapped[str | None]
    api_key_last4: Mapped[str | None]
    sealed_api_key: Mapped[bytes | None]
    sealed_secret: Mapped[bytes | None]
    permissions: Mapped[dict[str, Any] | None]
    status: Mapped[str]
    status_reason: Mapped[str | None]
    created_at: Mapped[datetime]
    checked_at: Mapped[datetime | None]


class Balance(Base):
    __tablename__ = "balances"
    __table_args__ = (one_of("wallet", Wallet),)

    account_id: Mapped[int] = mapped_column(ForeignKey("exchange_accounts.id"), primary_key=True)
    wallet: Mapped[str] = mapped_column(primary_key=True)
    asset: Mapped[str] = mapped_column(primary_key=True)
    free: Mapped[Decimal]
    locked: Mapped[Decimal]
    as_of: Mapped[datetime]


class OpenOrder(Base):
    """Orders that were open on Binance when the balances were read."""

    __tablename__ = "open_orders"

    account_id: Mapped[int] = mapped_column(ForeignKey("exchange_accounts.id"), primary_key=True)
    symbol: Mapped[str] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    side: Mapped[str]
    type: Mapped[str]
    price: Mapped[Decimal]
    stop_price: Mapped[Decimal]
    quantity: Mapped[Decimal]
    executed_quantity: Mapped[Decimal]
    placed_at: Mapped[datetime]


class TradingPair(Base):
    """Every pair on Binance's list, also those that no longer trade. Shared by all accounts."""

    __tablename__ = "trading_pairs"

    symbol: Mapped[str] = mapped_column(primary_key=True)
    base_asset: Mapped[str]
    quote_asset: Mapped[str]
    status: Mapped[str]
    updated_at: Mapped[datetime]


class SyncRun(Base):
    """One sync, from reading the balances to checking the history against them."""

    __tablename__ = "sync_runs"
    __table_args__ = (
        one_of("trigger", Trigger),
        one_of("status", RunStatus),
        Index(
            "one_unfinished_run",
            "account_id",
            unique=True,
            postgresql_where=text("status IN ('waiting', 'running')"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("exchange_accounts.id"), index=True)
    trigger: Mapped[str]
    status: Mapped[str]
    requested_at: Mapped[datetime]
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    error: Mapped[str | None]


class SyncJob(Base):
    """One kind of record within a sync."""

    __tablename__ = "sync_jobs"
    __table_args__ = (
        one_of("status", RunStatus),
        Index("one_job_per_stream", "run_id", "stream", unique=True),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("sync_runs.id", ondelete="CASCADE"))
    stream: Mapped[str]
    status: Mapped[str]
    # Counted in requests to make, or in pairs to look at. The total is unknown until it starts.
    steps_done: Mapped[int] = mapped_column(server_default=text("0"))
    steps_total: Mapped[int | None]
    records_added: Mapped[int] = mapped_column(server_default=text("0"))
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    error: Mapped[str | None]


class SyncCoverage(Base):
    """What has been read, what Binance cannot supply, and which records need another look.

    A period is `from_time` up to, but not including, `to_time`. Rows about a single record have
    its `binance_id`. `scope` is a part of the stream, such as one trading pair.
    """

    __tablename__ = "sync_coverage"
    __table_args__ = (
        one_of("status", CoverageStatus),
        CheckConstraint("status = 'complete' OR reason IS NOT NULL", name="reason_given"),
        Index(
            "one_row_per_period",
            "account_id",
            "stream",
            "scope",
            "status",
            "from_time",
            unique=True,
            postgresql_where=text("binance_id IS NULL"),
        ),
        Index(
            "one_row_per_record",
            "account_id",
            "stream",
            "scope",
            "binance_id",
            unique=True,
            postgresql_where=text("binance_id IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("exchange_accounts.id"))
    stream: Mapped[str]
    scope: Mapped[str]
    status: Mapped[str]
    from_time: Mapped[datetime]
    to_time: Mapped[datetime]
    # Trades and orders are read by number instead of by time. This is where to go on.
    next_id: Mapped[int | None] = mapped_column(BigInteger)
    binance_id: Mapped[str | None]
    asset: Mapped[str | None]
    reason: Mapped[str | None]


class RawRecord(Base):
    """Exactly what Binance sent. A trigger stops it from ever being changed or removed."""

    __tablename__ = "raw_records"
    __table_args__ = (
        one_of("origin", Origin),
        Index(
            "one_row_per_binance_id",
            "account_id",
            "stream",
            "scope",
            "binance_id",
            unique=True,
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("exchange_accounts.id"))
    stream: Mapped[str]
    scope: Mapped[str]
    binance_id: Mapped[str]
    payload: Mapped[dict[str, Any]]
    origin: Mapped[str]
    fetched_at: Mapped[datetime]


class Transaction(Base):
    """Something that happened, such as a trade or a deposit. What it did is in its entries."""

    __tablename__ = "transactions"
    __table_args__ = (
        one_of("type", TransactionType),
        one_of("origin", Origin),
        Index("ix_transactions_account_id_occurred_at", "account_id", "occurred_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("exchange_accounts.id"))
    # Empty for an entry made by hand.
    raw_record_id: Mapped[int | None] = mapped_column(ForeignKey("raw_records.id"), unique=True)
    type: Mapped[str]
    symbol: Mapped[str | None]
    occurred_at: Mapped[datetime]
    origin: Mapped[str]
    note: Mapped[str | None]
    # Binance lists some rewards in two places. The second one points here and has no entries.
    duplicate_of: Mapped[int | None] = mapped_column(ForeignKey("transactions.id"), unique=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class LedgerEntry(Base):
    """A signed amount of one coin. What you own of a coin is the sum of its entries."""

    __tablename__ = "ledger_entries"
    __table_args__ = (
        one_of("wallet", Wallet),
        one_of("role", Role),
        CheckConstraint("amount <> 0", name="not_zero"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    transaction_id: Mapped[int] = mapped_column(
        ForeignKey("transactions.id", ondelete="CASCADE"), index=True
    )
    asset: Mapped[str]
    amount: Mapped[Decimal]
    # Empty when Binance does not say which wallet it was.
    wallet: Mapped[str | None]
    role: Mapped[str]


class BalanceDifference(Base):
    """For every coin, whether the history adds up to what Binance says you own."""

    __tablename__ = "balance_differences"
    __table_args__ = (
        CheckConstraint("difference = binance_amount - ledger_amount", name="subtracted"),
        CheckConstraint(
            "explanation IS NOT NULL OR (difference = 0 AND below_zero_on IS NULL)",
            name="explained",
        ),
    )

    account_id: Mapped[int] = mapped_column(ForeignKey("exchange_accounts.id"), primary_key=True)
    asset: Mapped[str] = mapped_column(primary_key=True)
    ledger_amount: Mapped[Decimal]
    binance_amount: Mapped[Decimal]
    difference: Mapped[Decimal]
    # The first day that ends with less than nothing, which means something that came in is missing.
    below_zero_on: Mapped[date | None]
    explanation: Mapped[str | None]
    checked_at: Mapped[datetime]
    # On Binance's clock: the first balances that showed this same difference.
    since: Mapped[datetime]


class Program(Base):
    """Says that a background program is alive, so a page never waits for one that is not."""

    __tablename__ = "programs"

    name: Mapped[str] = mapped_column(primary_key=True)
    started_at: Mapped[datetime]
    seen_at: Mapped[datetime]
