"""Compares the bot's records with Binance, and puts right whatever differs.

Runs when the engine starts, around every order, after a problem, and every half minute. New orders
wait until it has succeeded. Binance is always right: the records are what changes.
"""

from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import BigInteger, Select, func, select
from sqlalchemy.orm import Session

from app.binance import endpoints
from app.binance.client import Binance
from app.binance.errors import BinanceProblem, UnexpectedAnswer
from app.core import audit
from app.core.clock import to_milliseconds
from app.core.db import Database
from app.engine.daily import update_daily_risk
from app.engine.market import Market
from app.engine.models import (
    UNFINISHED,
    UNSETTLED,
    BotState,
    CloseKind,
    DailyRisk,
    Fill,
    OrderRecord,
    Position,
    StrategyPair,
    StrategyRecord,
)
from app.engine.state import ENGINE
from app.engine.view import (
    PREFIX,
    OpenOrder,
    OpenShort,
    Overview,
    Pending,
    View,
    overview,
    to_save,
)
from app.execution.booking import Trade, book_fills, close_leftover, close_part
from app.execution.protection import Protector
from app.execution.tracker import (
    Tracker,
    read_balances,
    read_trade,
    switch_off,
    with_fee_worth,
)
from app.portfolio.connection import request_sync
from app.portfolio.models import LedgerEntry, RawRecord, SyncRun, TradingPair, Transaction
from app.portfolio.records import NotUnderstood, number, positive, text
from app.portfolio.streams import ORDERS
from app.risk.limits import Limits
from app.risk.rules import QUOTE, PairRules, coin_of
from app.risk.settings import current_limits
from app.risk.sizing import needed_to_buy_back
from app.strategies.interface import PositionSide

ZERO = Decimal(0)
# Orders can fill while the engine looks. After this many looks it gives up until a second later.
MOST_LOOKS = 8
# How old the list of all open orders may be, when only one pair is looked at again.
ALL_ORDERS_LAST = timedelta(minutes=1)
# How long to wait for the sync program, whose records explain why coins are missing.
HISTORY_TAKES = timedelta(minutes=5)
# The times of records and of this computer never agree completely.
MARGIN = timedelta(minutes=1)


class KeepsChanging(BinanceProblem):
    """Your account changed at every look, so nothing certain can be said about it."""


@dataclass(frozen=True)
class Checked:
    """Your account, after everything in the records was found to be right."""

    view: View
    overview: Overview
    pending: Sequence[Pending]
    today: DailyRisk
    # Pairs with fewer coins than the open longs bought, until it is clear why. They open nothing.
    missing: frozenset[str]
    # The pair of an order that looks like the bot's, but that this copy did not place.
    stranger: str | None


@dataclass(frozen=True)
class WayOut:
    """Something in your history that took coins away."""

    kind: CloseKind
    quantity: Decimal
    # When it was a sale for USDT, its price counts. Otherwise the current one does.
    trade: Trade | None = None


class Reconciler:
    def __init__(
        self,
        database: Database,
        account_id: int,
        user_id: str | None,
        binance: Binance,
        market: Market,
        tracker: Tracker,
        protector: Protector,
        now: Callable[[], datetime],
    ) -> None:
        self._database = database
        self._account_id = account_id
        self._user_id = user_id
        self._binance = binance
        self._market = market
        self._tracker = tracker
        self._protector = protector
        self._now = now
        # When all open orders were last read, and what they were.
        self._all_orders: tuple[datetime, tuple[OpenOrder, ...]] | None = None
        # Since when the history is awaited, for every pair with missing coins.
        self._waiting_since: dict[str, datetime] = {}
        # So that the log says it once, and not every half minute.
        self._warned_about_usdt = False
        # The newest record that was searched for orders of another copy.
        self._searched_until = 0

    def check(self, symbol: str | None = None) -> Checked:
        """With a pair, the open orders of the others are the ones from a moment ago."""
        seen_missing: Mapping[str, Decimal] = {}
        for _ in range(MOST_LOOKS):
            self._tracker.settle_all()
            view = self._look(symbol)
            # If anything is different, everything is read again.
            symbol = None
            if self._settle_what_ended(view):
                continue
            missing = self._missing_coins(view)
            if missing != seen_missing:
                # Most likely a stop-loss is being carried out right now, so it looks again.
                seen_missing = missing
                continue
            if self._explain(missing, view):
                seen_missing = {}
                continue
            if self._protector.place_missing(view, missing):
                continue
            return self._save(view, missing)
        raise KeepsChanging("Your account changed all the time while the bot looked at it.")

    # --- Looking ---

    def _look(self, symbol: str | None) -> View:
        at = self._now()
        account = self._binance.get(endpoints.ACCOUNT, omitZeroBalances="true")
        balances = read_balances(account)
        if self._user_id is not None and str(account.get("uid")) != self._user_id:
            raise UnexpectedAnswer("The key belongs to another Binance account.")
        # After the balances. An order that is carried out in between is then missing here, which
        # is noticed. The other way round it would not be.
        orders = self._orders(symbol)
        with self._database() as db:
            pairs = pairs_that_count(db, self._account_id)
            today = db.get(DailyRisk, (self._account_id, at.date()))
        # Also what stopped counting today, because the day's result needs its price.
        earlier = {coin + QUOTE for coin in (today.amounts if today else {}) if coin != QUOTE}
        return View(at, balances, orders, frozenset(pairs), self._market.prices(pairs | earlier))

    def _orders(self, symbol: str | None) -> tuple[OpenOrder, ...]:
        now = self._now()
        if symbol and self._all_orders and now - self._all_orders[0] < ALL_ORDERS_LAST:
            others = [order for order in self._all_orders[1] if order.symbol != symbol]
            rows = self._binance.get(endpoints.OPEN_ORDERS_OF_PAIR, symbol=symbol)
            self._all_orders = self._all_orders[0], (*others, *self._read_orders(rows))
        else:
            rows = self._binance.get(endpoints.OPEN_ORDERS)
            self._all_orders = now, self._read_orders(rows)
        return self._all_orders[1]

    def _read_orders(self, rows: Any) -> tuple[OpenOrder, ...]:
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise UnexpectedAnswer("Your open orders cannot be read.")
        with self._database() as db:
            names = {str(row.get("symbol")) for row in rows}
            found = select(TradingPair.symbol, TradingPair.base_asset)
            coins = {
                name: coin for name, coin in db.execute(found.where(TradingPair.symbol.in_(names)))
            }
        try:
            return tuple(_read_order(row, coins) for row in rows)
        except NotUnderstood as problem:
            raise UnexpectedAnswer(f"An open order cannot be read: {problem.reason}.") from None

    # --- Orders ---

    def _settle_what_ended(self, view: View) -> bool:
        """Orders that were waiting, and are not there any more or have begun to fill."""
        waiting = {order.client_id for order in view.orders if order.executed == 0}
        ended = [
            group
            for group in self._tracker.unfinished()
            if any(
                order.status == "open" and order.client_order_id not in waiting for order in group
            )
        ]
        for group in ended:
            self._tracker.settle(group)
        return bool(ended)

    def _find_stranger(self, view: View) -> str | None:
        """Every order of this copy is saved before it is sent. So any other one is not its own."""
        with self._database() as db:
            state = db.scalars(select(BotState)).one()
            newest = db.scalar(select(func.max(RawRecord.id))) or 0
            client_id = RawRecord.payload["clientOrderId"].astext
            recent = db.execute(
                select(client_id, RawRecord.scope).where(
                    RawRecord.id > self._searched_until,
                    RawRecord.account_id == self._account_id,
                    RawRecord.stream == ORDERS,
                    client_id.startswith(PREFIX),
                    # Orders from before you pressed Start can belong to an earlier installation.
                    RawRecord.payload["time"].astext.cast(BigInteger)
                    >= to_milliseconds(state.started_at or self._now()),
                )
            )
            pairs = {order.client_id: order.symbol for order in view.orders}
            pairs = {name: symbol for name, symbol in pairs.items() if name.startswith(PREFIX)}
            pairs |= {name: symbol for name, symbol in recent}
            known = select(OrderRecord.client_order_id).where(
                OrderRecord.client_order_id.in_(pairs)
            )
            strangers = pairs.keys() - set(db.scalars(known))
        if strangers:
            return pairs[min(strangers)]
        self._searched_until = newest
        return None

    # --- Coins ---

    def _missing_coins(self, view: View) -> dict[str, Decimal]:
        """How many coins the open longs have too many, for every pair."""
        with self._database() as db:
            bought = coins_of_longs(db, self._account_id)
            # A sale without a result explains why coins are gone.
            unclear = set(
                db.scalars(
                    select(OrderRecord.symbol).where(
                        OrderRecord.account_id == self._account_id,
                        OrderRecord.status.in_(UNSETTLED),
                    )
                )
            )
        return {
            symbol: missing
            for symbol, quantity in bought.items()
            if symbol not in unclear and (missing := quantity - view.owned(coin_of(symbol))) > 0
        }

    def _explain(self, missing: Mapping[str, Decimal], view: View) -> bool:
        """Finds out in your history what happened to the missing coins, and takes them out.

        Returns whether the records changed.
        """
        for symbol in self._waiting_since.keys() - missing.keys():
            del self._waiting_since[symbol]
        ready = [symbol for symbol in missing if self._history_is_up_to_date(symbol)]
        for symbol in ready:
            self._take_out(symbol, missing[symbol], view)
            del self._waiting_since[symbol]
        return bool(ready)

    def _history_is_up_to_date(self, symbol: str) -> bool:
        now = self._now()
        since = self._waiting_since.setdefault(symbol, now)
        if now - since > HISTORY_TAKES:
            return True
        with self._database.begin() as db:
            read = db.scalar(
                select(SyncRun.id)
                .where(
                    SyncRun.account_id == self._account_id,
                    SyncRun.requested_at >= since,
                    SyncRun.status == "finished",
                )
                .limit(1)
            )
            if read is None:
                request_sync(db, now, self._account_id, "event")
        return read is not None

    def _take_out(self, symbol: str, missing: Decimal, view: View) -> None:
        coin, price = coin_of(symbol), view.prices[symbol].bid
        rules = self._market.rules(symbol)
        with self._database() as db:
            state = db.scalars(select(BotState)).one()
            ways = self._ways_out(db, symbol, _enough_until(db, self._account_id, symbol, state))
        ways = [self._with_fee(way, coin) for way in ways]
        with self._tracker.changing() as (db, _):
            for way in [*ways, WayOut("missing", missing)]:
                quantity = min(way.quantity, missing)
                if quantity <= 0:
                    continue
                self._reduce_longs(db, symbol, quantity, way, price, rules)
                missing -= quantity
                audit.record(
                    db,
                    self._now(),
                    actor=ENGINE,
                    category="bot",
                    event="Coins of the bot were gone",
                    severity="error" if way.kind == "missing" else "warning",
                    details={"pair": symbol, "quantity": f"{quantity:f}", "why": _WHY[way.kind]},
                )
                if way.kind == "missing":
                    switch_off(db, self._now(), symbol, NOT_EXPLAINED.format(coin))

    def _with_fee(self, way: WayOut, coin: str) -> WayOut:
        if way.trade is None or not way.trade.fee:
            return way
        asset = way.trade.fee_asset
        worth = way.trade.price if asset == coin else self._market.in_usdt(asset)
        return WayOut(way.kind, way.quantity, with_fee_worth(way.trade, worth))

    def _reduce_longs(
        self,
        db: Session,
        symbol: str,
        quantity: Decimal,
        way: WayOut,
        price: Decimal,
        rules: PairRules,
    ) -> None:
        """The oldest first. But coins in a stop-loss or take-profit cannot have been sold."""
        trade, fill = way.trade, None
        if trade is not None:
            [fill] = book_fills(db, self._account_id, symbol, "sell", [trade])
        longs = db.scalars(
            _open(self._account_id, "long")
            .where(Position.symbol == symbol)
            .order_by(Position.id)
            .with_for_update()
        ).all()
        in_orders = _coins_in_orders(db, self._account_id, symbol)
        for long in longs:
            part = min(quantity, long.remaining - in_orders.get(long.id, ZERO))
            if part <= 0:
                continue
            value, fee, at = part * price, ZERO, self._now()
            if trade is not None:
                value = trade.value * part / trade.quantity
                fee = trade.fee_usdt * part / trade.quantity
                at = max(trade.at, long.opened_at)
            close_part(db, long, part, way.kind, value, fee, at, fill)
            if long.id not in in_orders:
                close_leftover(db, long, rules, price, at)
            quantity -= part

    def _ways_out(self, db: Session, symbol: str, since: datetime) -> list[WayOut]:
        """Everything since then that took some of this coin away, the last one first."""
        rows = db.execute(
            select(LedgerEntry.amount, LedgerEntry.role, Transaction, RawRecord.payload)
            .join(Transaction, Transaction.id == LedgerEntry.transaction_id)
            .outerjoin(RawRecord, RawRecord.id == Transaction.raw_record_id)
            .where(
                Transaction.account_id == self._account_id,
                Transaction.occurred_at >= since - MARGIN,
                LedgerEntry.asset == coin_of(symbol),
                LedgerEntry.role != "moved",
            )
            .order_by(Transaction.occurred_at.desc(), Transaction.id.desc())
        ).all()
        by_bot = {
            (pair, number)
            for pair, number in db.execute(
                select(OrderRecord.symbol, OrderRecord.binance_order_id).where(
                    OrderRecord.account_id == self._account_id,
                    OrderRecord.binance_order_id.in_({row[2].order_id for row in rows}),
                )
            )
        }
        booked = set(
            db.scalars(
                select(Fill.binance_trade_id).where(
                    Fill.account_id == self._account_id, Fill.symbol == symbol
                )
            )
        )
        ways = []
        for transaction in {row[2].id: row[2] for row in rows}.values():
            parts = [row for row in rows if row[2].id == transaction.id]
            net = sum((amount for amount, *_ in parts), ZERO)
            sold = -sum((amount for amount, role, *_ in parts if role != "fee"), ZERO)
            payload = parts[0][3]
            if (transaction.symbol, transaction.order_id) in by_bot:
                # What the bot sold is booked. But a fee can be paid with coins of another long.
                ways.append(WayOut("fees", -net - max(sold, ZERO)))
            elif net >= 0:
                continue
            elif sold > 0 and transaction.symbol == symbol and payload is not None:
                trade = read_trade(payload)
                if trade.number not in booked:
                    ways.append(WayOut("by hand", trade.quantity, trade))
                ways.append(WayOut("fees", -net - trade.quantity))
            else:
                ways.append(WayOut("by hand" if sold > 0 else "fees", -net))
        return ways

    # --- Saving ---

    def _save(self, view: View, missing: Mapping[str, Decimal]) -> Checked:
        stranger = self._find_stranger(view)
        smallest = {symbol: self._market.rules(symbol).smallest_value for symbol in view.pairs}
        with self._database() as db:
            saved = current_limits(db)
            longs = coins_of_longs(db, self._account_id)
            open_shorts = db.scalars(_open(self._account_id, "short")).all()
            unsettled = unsettled_openings(db, self._account_id)
        limits = saved.limits if saved else None
        shorts = [
            OpenShort(
                short.symbol,
                short.remaining,
                self._to_buy_back(limits, short.symbol, short.remaining, short.stop_loss),
            )
            for short in open_shorts
        ]
        pending = [self._as_pending(limits, view, order) for order in unsettled]
        seen = overview(view, longs, shorts, smallest, pending)
        with self._database.begin() as db:
            state = db.scalars(select(BotState).with_for_update()).one()
            since = {
                symbol: _enough_until(db, self._account_id, symbol, state).isoformat()
                for symbol in missing
            }
            state.account = to_save(seen) | {"account_id": self._account_id, "missing": since}
            state.checked_at = view.at
            today = update_daily_risk(db, self._account_id, view, seen, limits)
            self._look_after_shorts(db, view, seen)
            for order in db.scalars(
                select(OrderRecord).where(
                    OrderRecord.account_id == self._account_id,
                    OrderRecord.finished_at.is_not(None),
                    OrderRecord.balance_after.is_(None),
                )
            ):
                order.balance_after = seen.usdt
        return Checked(view, seen, pending, today, frozenset(missing), stranger)

    def _to_buy_back(
        self, limits: Limits | None, symbol: str, coins: Decimal, stop: Decimal | None
    ) -> Decimal:
        # Nothing is ever opened without limits, and no short without a stop-loss.
        assert limits is not None  # noqa: S101
        assert stop is not None  # noqa: S101
        rules, fee = self._market.rules(symbol), self._market.fee(symbol)
        return needed_to_buy_back(limits, rules, coins, stop, fee)

    def _as_pending(self, limits: Limits | None, view: View, order: OrderRecord) -> Pending:
        coins, symbol = order.requested_quantity, order.symbol
        price = order.limit_price or ZERO
        if order.position_side == "long":
            value = takes = coins * price * (1 + self._market.fee(symbol))
        else:
            # It is never sold for less than its limit, but it can be for more.
            value = coins * max(price, view.prices[symbol].bid)
            takes = self._to_buy_back(limits, symbol, coins, order.then_stop_loss)
        return Pending(order.strategy_id, symbol, order.position_side, coins, value, takes)

    def _look_after_shorts(self, db: Session, view: View, seen: Overview) -> None:
        """The bot keeps enough USDT for them. But you can spend it on Binance yourself."""
        there = seen.usdt - view.usdt_in_your_orders()
        if seen.for_shorts > there and not self._warned_about_usdt:
            audit.record(
                db,
                self._now(),
                actor=ENGINE,
                category="bot",
                event="Too little USDT for the open shorts",
                severity="warning",
                details={
                    "needed at their stop-losses": f"{seen.for_shorts:.2f} USDT",
                    "there": f"{there:.2f} USDT",
                },
            )
        self._warned_about_usdt = seen.for_shorts > there


_WHY: Mapping[CloseKind, str] = {
    "by hand": "You sold them yourself.",
    "fees": "They went into fees.",
    "missing": "Nothing in your history explains it, so the bot does not trade this pair now.",
}
NOT_EXPLAINED = "Some {} of the bot is gone, and nothing in your history explains it."


# --- Questions to the records ---


def pairs_that_count(db: Session, account_id: int) -> set[str]:
    """Those that a strategy trades, and those with an open position."""
    enabled = (
        select(StrategyPair.symbol)
        .join(StrategyRecord, StrategyRecord.id == StrategyPair.strategy_id)
        .where(StrategyPair.enabled, StrategyRecord.archived_at.is_(None))
    )
    is_open = select(Position.symbol).where(
        Position.account_id == account_id, Position.closed_at.is_(None)
    )
    return set(db.scalars(enabled.union(is_open)))


def _open(account_id: int, side: PositionSide) -> Select[Position]:
    return select(Position).where(
        Position.account_id == account_id, Position.side == side, Position.closed_at.is_(None)
    )


def coins_of_longs(db: Session, account_id: int) -> dict[str, Decimal]:
    """What is left of the open longs of all strategies, for every pair."""
    coins: dict[str, Decimal] = defaultdict(Decimal)
    for long in db.scalars(_open(account_id, "long")):
        coins[long.symbol] += long.remaining
    return dict(coins)


def unsettled_openings(db: Session, account_id: int) -> Sequence[OrderRecord]:
    """Orders that open a position, and that nobody knows the result of yet."""
    return db.scalars(
        select(OrderRecord).where(
            OrderRecord.account_id == account_id,
            OrderRecord.purpose == "open",
            OrderRecord.status.in_(UNSETTLED),
        )
    ).all()


def _coins_in_orders(db: Session, account_id: int, symbol: str) -> dict[int, Decimal]:
    """How much of each long waits on Binance in its stop-loss or take-profit."""
    orders = db.scalars(
        select(OrderRecord).where(
            OrderRecord.account_id == account_id,
            OrderRecord.symbol == symbol,
            OrderRecord.side == "sell",
            OrderRecord.position_id.is_not(None),
            OrderRecord.status.in_(UNFINISHED),
        )
    )
    return {order.position_id: order.requested_quantity for order in orders if order.position_id}


def _enough_until(db: Session, account_id: int, symbol: str, state: BotState) -> datetime:
    """The last time that all coins of the open longs were there."""
    longs = _open(account_id, "long").where(Position.symbol == symbol)
    opened_at = [long.opened_at for long in db.scalars(longs)]
    oldest = min(opened_at, default=state.changed_at)
    saved = state.account or {}
    if saved.get("account_id") != account_id:
        return oldest
    known = datetime.fromisoformat(saved["missing"].get(symbol) or saved["at"])
    return max(known, oldest)


def _read_order(row: Mapping[str, Any], coins: Mapping[str, str]) -> OpenOrder:
    symbol, order_id, list_id = text(row, "symbol"), row.get("orderId"), row.get("orderListId")
    if not isinstance(order_id, int):
        raise NotUnderstood('"orderId" is missing')
    quantity, executed = positive(row, "origQty"), positive(row, "executedQty")
    return OpenOrder(
        number=order_id,
        client_id=str(row.get("clientOrderId") or ""),
        list_number=list_id if isinstance(list_id, int) and list_id >= 0 else None,
        symbol=symbol,
        coin=coins.get(symbol, coin_of(symbol)),
        side="buy" if text(row, "side") == "BUY" else "sell",
        kind=text(row, "type"),
        price=number(row, "price"),
        executed=executed,
        left=quantity - executed,
    )
