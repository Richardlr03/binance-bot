"""Tables of the trading engine: strategies, decisions, orders and what came of them.

docs/proposal.md lists them, and docs/decisions/0007-trading-engine.md says how they are used.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Identity, Index, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.models import Base, one_of
from app.core.settings import AccountKind
from app.strategies.interface import Interval, PositionSide, SignalKind

# You press Start, which makes it "starting". The engine checks that everything is ready.
type BotStatus = Literal["stopped", "starting", "running", "emergency stop"]
type StrategyStatus = Literal["paused", "active", "archived"]
type Side = Literal["buy", "sell"]
# "unprotected" closes a position because Binance does not accept its stop-loss.
type Purpose = Literal["open", "close", "stop-loss", "take-profit", "unprotected"]
type OrderStatus = Literal[
    # On its way. The result is not known yet, so Binance is asked for it.
    "sending",
    "unknown",
    # Waits on Binance.
    "open",
    "cancelling",
    # Ended, and everything about it is booked.
    "filled",
    "partly filled",
    "not filled",
    "cancelled",
    "rejected",
    "never placed",
]
# Who ended an order that was waiting on Binance.
type EndedBy = Literal["bot", "you", "Binance"]
UNSETTLED: tuple[OrderStatus, ...] = ("sending", "unknown", "cancelling")
UNFINISHED: tuple[OrderStatus, ...] = (*UNSETTLED, "open")
# Whether the stop-loss and take-profit of a position are where they should be.
type Protection = Literal[
    # It has neither.
    "none",
    # Still to be placed.
    "needed",
    "placed",
    # You cancelled them on Binance.
    "removed",
    # Binance does not accept them, so the position is closed.
    "refused",
]
type CloseKind = Literal[
    "signal",
    "stop-loss",
    "take-profit",
    "unprotected",
    "by hand",
    "fees",
    "missing",
    "leftover",
    "reset",
]


def _share(column: str) -> CheckConstraint:
    return CheckConstraint(f"{column} > 0 AND {column} <= 1", name=column)


# --- Strategies ---


class StrategyFile(Base):
    """What the engine found in your strategies folder. The web API never opens those files."""

    __tablename__ = "strategy_files"

    name: Mapped[str] = mapped_column(primary_key=True)
    description: Mapped[str | None]
    # The settings of the strategy. The page makes a form out of them: see strategies/fields.py.
    fields: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    code_hash: Mapped[str | None]
    # Why the file cannot be used.
    error: Mapped[str | None]
    found_at: Mapped[datetime]


class StrategyRecord(Base):
    """A strategy file together with your settings for it. Deleting one only archives it."""

    __tablename__ = "strategies"
    __table_args__ = (
        one_of("status", StrategyStatus),
        CheckConstraint("(status = 'archived') = (archived_at IS NOT NULL)", name="archived"),
        Index(
            "one_strategy_per_name",
            "name",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    name: Mapped[str]
    file: Mapped[str]
    status: Mapped[StrategyStatus] = mapped_column(Text)
    # The number of the version that counts.
    version: Mapped[int]
    created_at: Mapped[datetime]
    # Runs from before this moment are skipped.
    active_since: Mapped[datetime | None]
    # Why its settings do not work with its file. Only the engine can find that out.
    problem: Mapped[str | None]
    archived_at: Mapped[datetime | None]


class StrategyVersion(Base):
    """The settings of a strategy. A trigger stops them from being changed: an edit adds one."""

    __tablename__ = "strategy_versions"
    __table_args__ = (
        one_of("run_every", Interval),
        CheckConstraint("budget_usdt > 0", name="budget"),
        Index("one_version_per_number", "strategy_id", "number", unique=True),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    strategy_id: Mapped[int] = mapped_column(ForeignKey("strategies.id"))
    number: Mapped[int]
    parameters: Mapped[dict[str, Any]]
    # Such as 15m or 1h.
    run_every: Mapped[Interval] = mapped_column(Text)
    # Only limits that are tighter than the general ones.
    risk_limits: Mapped[dict[str, Any]]
    budget_usdt: Mapped[Decimal | None]
    # Exactly this code was accepted. A changed file waits until you accept it too.
    code_hash: Mapped[str]
    created_at: Mapped[datetime]
    created_by: Mapped[str]


class StrategyPair(Base):
    __tablename__ = "strategy_pairs"

    strategy_id: Mapped[int] = mapped_column(ForeignKey("strategies.id"), primary_key=True)
    symbol: Mapped[str] = mapped_column(primary_key=True)
    enabled: Mapped[bool]
    changed_at: Mapped[datetime]
    # Why the bot switched it off.
    reason: Mapped[str | None]


class StrategyMemory(Base):
    """What a strategy wants to know again at its next run."""

    __tablename__ = "strategy_memory"

    account_id: Mapped[int] = mapped_column(ForeignKey("exchange_accounts.id"), primary_key=True)
    strategy_id: Mapped[int] = mapped_column(ForeignKey("strategies.id"), primary_key=True)
    symbol: Mapped[str] = mapped_column(primary_key=True)
    state: Mapped[dict[str, Any]]
    updated_at: Mapped[datetime]


class StrategyDay(Base):
    """The results of one strategy on one day, for each pair, and for longs and shorts apart.

    Worked out again from its positions.
    """

    __tablename__ = "strategy_daily"
    __table_args__ = (one_of("side", PositionSide),)

    account_id: Mapped[int] = mapped_column(ForeignKey("exchange_accounts.id"), primary_key=True)
    strategy_id: Mapped[int] = mapped_column(ForeignKey("strategies.id"), primary_key=True)
    symbol: Mapped[str] = mapped_column(primary_key=True)
    side: Mapped[PositionSide] = mapped_column(Text, primary_key=True)
    day: Mapped[date] = mapped_column(primary_key=True)
    # How many positions.
    opened: Mapped[int]
    closed: Mapped[int]
    realised_pnl: Mapped[Decimal]
    fees_usdt: Mapped[Decimal]
    # Of the open positions, at the end of the day or now: their result, and what the coins of
    # them are worth.
    unrealised_pnl: Mapped[Decimal]
    value_open: Mapped[Decimal]


class CandleRecord(Base):
    """Closed candles, which never change any more."""

    __tablename__ = "candles"
    __table_args__ = (one_of("account_kind", AccountKind), one_of("interval", Interval))

    # Demo Trading has prices of its own.
    account_kind: Mapped[AccountKind] = mapped_column(Text, primary_key=True)
    symbol: Mapped[str] = mapped_column(primary_key=True)
    interval: Mapped[Interval] = mapped_column(Text, primary_key=True)
    open_time: Mapped[datetime] = mapped_column(primary_key=True)
    open: Mapped[Decimal]
    high: Mapped[Decimal]
    low: Mapped[Decimal]
    close: Mapped[Decimal]
    volume: Mapped[Decimal]


# --- The bot and its limits ---


class RiskSettings(Base):
    """Shares are fractions: 0.2 is 20 %. A trigger stops them from being changed."""

    __tablename__ = "risk_settings"
    __table_args__ = (
        _share("allocation_per_trade"),
        _share("max_per_coin"),
        _share("max_exposure"),
        _share("max_daily_loss"),
        _share("risk_per_trade"),
        _share("max_slippage"),
        CheckConstraint("min_cash_reserve >= 0", name="min_cash_reserve"),
        CheckConstraint("max_open_positions > 0", name="max_open_positions"),
        CheckConstraint(
            "default_stop_loss > 0 AND default_stop_loss < 1", name="default_stop_loss"
        ),
        CheckConstraint("default_take_profit > 0", name="default_take_profit"),
    )

    version: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    allocation_per_trade: Mapped[Decimal]
    max_per_coin: Mapped[Decimal]
    max_exposure: Mapped[Decimal]
    # In USDT.
    min_cash_reserve: Mapped[Decimal]
    max_open_positions: Mapped[int]
    max_daily_loss: Mapped[Decimal]
    risk_per_trade: Mapped[Decimal]
    max_slippage: Mapped[Decimal]
    # How far from the price, when a signal does not set its own.
    default_stop_loss: Mapped[Decimal | None]
    default_take_profit: Mapped[Decimal | None]
    # Per coin, how many of your own a short never sells.
    protected_amounts: Mapped[dict[str, Any]]
    created_at: Mapped[datetime]
    created_by: Mapped[str]


class DailyRisk(Base):
    """What you won or lost since the day began, which the daily limit is compared with."""

    __tablename__ = "daily_risk"

    account_id: Mapped[int] = mapped_column(ForeignKey("exchange_accounts.id"), primary_key=True)
    day: Mapped[date] = mapped_column(primary_key=True)
    # Midnight, or when the engine first looked that day.
    opened_at: Mapped[datetime]
    opening_equity: Mapped[Decimal]
    equity: Mapped[Decimal]
    # Everything that changed your equity without being a result, such as a deposit.
    transfers: Mapped[Decimal]
    pnl: Mapped[Decimal]
    # The same for the bot's positions alone. A loss of a short does not show in `pnl`, because
    # your account then only gains less than it would have.
    positions_pnl: Mapped[Decimal]
    # What the positions that were open today had won or lost before the day began. Empty on the
    # day on which the engine began to look at this.
    opening_positions: Mapped[Decimal | None]
    # The worse one of the two, at its worst today. A strategy can have a tighter limit than the
    # general one.
    lowest_pnl: Mapped[Decimal]
    # Nothing more is opened until the next day once this is set.
    limit_hit_at: Mapped[datetime | None]
    # The coins that count and how many there were, to notice what comes in or goes out.
    amounts: Mapped[dict[str, Any]]
    last_fill_id: Mapped[int] = mapped_column(BigInteger)
    updated_at: Mapped[datetime]

    @property
    def base_equity(self) -> Decimal:
        """The daily limit is a share of this: what the day began with, and what you moved since."""
        return max(self.opening_equity + self.transfers, Decimal(0))


class BotState(Base):
    """Always one row. It survives a restart."""

    __tablename__ = "bot_state"
    __table_args__ = (
        one_of("status", BotStatus),
        CheckConstraint("only_row", name="one_row"),
        CheckConstraint("(trouble IS NULL) = (trouble_since IS NULL)", name="trouble"),
    )

    only_row: Mapped[bool] = mapped_column(primary_key=True, server_default=text("true"))
    status: Mapped[BotStatus] = mapped_column(Text)
    # Why it was stopped.
    reason: Mapped[str | None]
    changed_at: Mapped[datetime]
    changed_by: Mapped[str]
    # When you pressed Start.
    started_at: Mapped[datetime | None]
    # Why there are no new orders at the moment, although the bot is running.
    trouble: Mapped[str | None]
    trouble_since: Mapped[datetime | None]
    last_run_at: Mapped[datetime | None]
    # When the records were last compared with Binance.
    checked_at: Mapped[datetime | None]
    # What the engine saw in the account at that moment.
    account: Mapped[dict[str, Any] | None]


# --- Decisions and orders ---


class Evaluation(Base):
    """One run of a strategy for one pair. What it answered are its signals."""

    __tablename__ = "evaluations"
    __table_args__ = (
        # The same moment can never lead to a second answer.
        Index("one_decision_per_run", "strategy_id", "symbol", "scheduled_at", unique=True),
        Index("ix_evaluations_account_id_started_at", "account_id", "started_at"),
        # In most runs there is nothing to do, so the others would take long to find.
        Index("ix_evaluations_failed", "id", postgresql_where=text("error IS NOT NULL")),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("exchange_accounts.id"))
    strategy_id: Mapped[int] = mapped_column(ForeignKey("strategies.id"))
    version_id: Mapped[int] = mapped_column(ForeignKey("strategy_versions.id"))
    symbol: Mapped[str]
    scheduled_at: Mapped[datetime]
    started_at: Mapped[datetime]
    # When all of its signals were decided.
    finished_at: Mapped[datetime | None]
    # What it saw: prices, the last candle, the balance and its open positions.
    market: Mapped[dict[str, Any] | None]
    # Why there was no answer, or why the bot could not carry out all of it.
    error: Mapped[str | None]


class SignalRecord(Base):
    """One thing that a strategy wanted in a run. Several are carried out one after the other."""

    __tablename__ = "signals"
    __table_args__ = (
        one_of("kind", SignalKind),
        Index("one_signal_per_number", "evaluation_id", "number", unique=True),
        Index("ix_signals_acting", "evaluation_id", postgresql_where=text("kind <> 'hold'")),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    evaluation_id: Mapped[int] = mapped_column(ForeignKey("evaluations.id"))
    # 1, 2, 3 in the order of the strategy.
    number: Mapped[int]
    kind: Mapped[SignalKind] = mapped_column(Text)
    reason: Mapped[str]
    # What it asked for: stop-loss and take-profit, or which position to close.
    request: Mapped[dict[str, Any] | None]
    # Values that the strategy wants to show next to it.
    indicators: Mapped[dict[str, Any] | None]


class RiskDecision(Base):
    """The size of an order and every check, also when they ended in a rejection."""

    __tablename__ = "risk_decisions"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    signal_id: Mapped[int] = mapped_column(ForeignKey("signals.id"), unique=True)
    approved: Mapped[bool]
    explanation: Mapped[str]
    quantity: Mapped[Decimal]
    limit_price: Mapped[Decimal | None]
    # The limit that decided the size.
    limiting_rule: Mapped[str | None]
    checks: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    risk_version: Mapped[int] = mapped_column(ForeignKey("risk_settings.version"))
    created_at: Mapped[datetime]


class OrderRecord(Base):
    """An order of the bot. It is saved before it is sent."""

    __tablename__ = "orders"
    __table_args__ = (
        one_of("side", Side),
        one_of("purpose", Purpose),
        one_of("status", OrderStatus),
        one_of("ended_by", EndedBy),
        CheckConstraint("requested_quantity > 0", name="requested"),
        CheckConstraint(
            "executed_quantity >= 0 AND executed_quantity <= requested_quantity", name="executed"
        ),
        Index(
            "one_row_per_binance_order",
            "account_id",
            "symbol",
            "binance_order_id",
            unique=True,
        ),
        Index(
            "ix_orders_unfinished",
            "account_id",
            postgresql_where=text("status IN ('sending', 'unknown', 'cancelling', 'open')"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("exchange_accounts.id"))
    strategy_id: Mapped[int] = mapped_column(ForeignKey("strategies.id"), index=True)
    # Empty for a stop-loss and a take-profit, which follow from the position.
    decision_id: Mapped[int | None] = mapped_column(ForeignKey("risk_decisions.id"), index=True)
    # The position that this order closes or protects. Empty for the order that opens it.
    position_id: Mapped[int | None] = mapped_column(
        ForeignKey("positions.id", use_alter=True), index=True
    )
    client_order_id: Mapped[str] = mapped_column(unique=True)
    # Empty until Binance has said that it knows the order.
    binance_order_id: Mapped[int | None] = mapped_column(BigInteger)
    # A stop-loss and a take-profit that belong together share these two.
    list_client_id: Mapped[str | None]
    binance_list_id: Mapped[int | None] = mapped_column(BigInteger)
    symbol: Mapped[str]
    side: Mapped[Side] = mapped_column(Text)
    purpose: Mapped[Purpose] = mapped_column(Text)
    requested_quantity: Mapped[Decimal]
    limit_price: Mapped[Decimal | None]
    stop_price: Mapped[Decimal | None]
    # What the position gets as soon as it is open.
    then_stop_loss: Mapped[Decimal | None]
    then_take_profit: Mapped[Decimal | None]
    executed_quantity: Mapped[Decimal] = mapped_column(server_default=text("0"))
    executed_usdt: Mapped[Decimal] = mapped_column(server_default=text("0"))
    # Of what it closed.
    realised_pnl: Mapped[Decimal | None]
    status: Mapped[OrderStatus] = mapped_column(Text)
    status_reason: Mapped[str | None]
    ended_by: Mapped[EndedBy | None] = mapped_column(Text)
    # All USDT before it was sent, and after it ended.
    balance_before: Mapped[Decimal | None]
    balance_after: Mapped[Decimal | None]
    created_at: Mapped[datetime]
    sent_at: Mapped[datetime]
    finished_at: Mapped[datetime | None]

    @property
    def position_side(self) -> PositionSide:
        """A long is bought and then sold. A short is sold and then bought back."""
        return "long" if (self.side == "buy") == (self.purpose == "open") else "short"


class OrderEvent(Base):
    """Every step of an order, with what Binance said. A trigger stops changes."""

    __tablename__ = "order_events"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    from_status: Mapped[str | None]
    to_status: Mapped[str]
    note: Mapped[str | None]
    payload: Mapped[dict[str, Any] | None]
    occurred_at: Mapped[datetime]


class Fill(Base):
    """One trade on Binance. Those without an order are yours: they sold coins of the bot."""

    __tablename__ = "fills"
    __table_args__ = (
        one_of("side", Side),
        CheckConstraint("quantity > 0 AND price > 0", name="positive"),
        Index("one_row_per_binance_trade", "account_id", "symbol", "binance_trade_id", unique=True),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("exchange_accounts.id"))
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id"), index=True)
    symbol: Mapped[str]
    side: Mapped[Side] = mapped_column(Text)
    binance_trade_id: Mapped[int] = mapped_column(BigInteger)
    price: Mapped[Decimal]
    quantity: Mapped[Decimal]
    value_usdt: Mapped[Decimal]
    fee: Mapped[Decimal]
    fee_asset: Mapped[str]
    fee_usdt: Mapped[Decimal]
    occurred_at: Mapped[datetime]


def gain(side: PositionSide, entry: Decimal, value: Decimal) -> Decimal:
    """Of coins that were `entry` worth when a position was opened, and are `value` worth now."""
    return value - entry if side == "long" else entry - value


class Position(Base):
    """A long or a short of a strategy, from opening to closing.

    Binance Spot knows no positions, only orders. A long is coins that were bought, to be sold
    later. A short is coins of yours that were sold, to be bought back later.
    """

    __tablename__ = "positions"
    __table_args__ = (
        one_of("side", PositionSide),
        one_of("protection", Protection),
        CheckConstraint("quantity > 0", name="quantity"),
        CheckConstraint("remaining >= 0 AND remaining <= quantity", name="remaining"),
        CheckConstraint("entry_left >= 0 AND entry_left <= entry_usdt", name="entry_left"),
        CheckConstraint("(remaining = 0) = (closed_at IS NOT NULL)", name="closed"),
        # Without one, nothing would limit what it can lose.
        CheckConstraint("side = 'long' OR stop_loss IS NOT NULL", name="short_has_stop_loss"),
        Index(
            "ix_positions_open", "account_id", "symbol", postgresql_where=text("closed_at IS NULL")
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("exchange_accounts.id"))
    strategy_id: Mapped[int] = mapped_column(ForeignKey("strategies.id"), index=True)
    symbol: Mapped[str]
    side: Mapped[PositionSide] = mapped_column(Text)
    # The one that opened it.
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), unique=True)
    # Of a long, the coins that arrived, without a fee that was taken from them. Of a short, the
    # coins that were sold.
    quantity: Mapped[Decimal]
    remaining: Mapped[Decimal]
    # What one coin was bought or sold for, without the fee.
    entry_price: Mapped[Decimal]
    # Of a long, what it cost with the fee. Of a short, what it brought without the fee. Then the
    # same for what is left.
    entry_usdt: Mapped[Decimal]
    entry_left: Mapped[Decimal]
    # Of opening it, and so far of closing it.
    fees_usdt: Mapped[Decimal]
    stop_loss: Mapped[Decimal | None]
    take_profit: Mapped[Decimal | None]
    protection: Mapped[Protection] = mapped_column(Text)
    protection_note: Mapped[str | None]
    # How often Binance refused them in a row.
    refusals: Mapped[int] = mapped_column(server_default=text("0"))
    # So far.
    realised_pnl: Mapped[Decimal] = mapped_column(server_default=text("0"))
    opened_at: Mapped[datetime]
    closed_at: Mapped[datetime | None]

    def unrealised(self, price: Decimal) -> Decimal:
        """What closing the rest at this price would earn, without the fee for that."""
        return gain(self.side, self.entry_left, self.remaining * price)


class PositionClose(Base):
    """A part of a position that was closed, and its result."""

    __tablename__ = "position_closes"
    __table_args__ = (
        one_of("kind", CloseKind),
        CheckConstraint("quantity > 0", name="quantity"),
        # A long earns what it was sold for above its cost. A short earns what it was sold for
        # above the cost of buying it back.
        CheckConstraint(
            "realised_pnl = exit_usdt - entry_usdt - fee_usdt"
            " OR realised_pnl = entry_usdt - exit_usdt - fee_usdt",
            name="result",
        ),
        Index("one_close_per_fill", "position_id", "fill_id", unique=True),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    position_id: Mapped[int] = mapped_column(ForeignKey("positions.id"))
    # Empty when there was no trade, such as for a leftover.
    fill_id: Mapped[int | None] = mapped_column(ForeignKey("fills.id"), index=True)
    kind: Mapped[CloseKind] = mapped_column(Text)
    quantity: Mapped[Decimal]
    # This part of what it was opened for.
    entry_usdt: Mapped[Decimal]
    # What these coins were sold or bought back for, without the fee.
    exit_usdt: Mapped[Decimal]
    fee_usdt: Mapped[Decimal]
    realised_pnl: Mapped[Decimal]
    closed_at: Mapped[datetime]
