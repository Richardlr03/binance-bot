"""Follows every order until it has ended, whatever happens in between.

What to do next always follows from the records and from Binance's answer, never from what this
program remembers. So the same steps work in the normal case, after a lost answer and after a crash.

A stop-loss and a take-profit that belong together are one group here. Every other order is a group
of its own.
"""

import secrets
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.binance import endpoints
from app.binance.client import Binance
from app.binance.errors import BinanceProblem, RequestRefused, UnexpectedAnswer
from app.core import audit
from app.core.audit import Severity
from app.core.db import Database
from app.engine.market import Market
from app.engine.models import (
    UNFINISHED,
    UNSETTLED,
    BotState,
    CloseKind,
    OrderEvent,
    OrderRecord,
    OrderStatus,
    Position,
    Purpose,
    RiskDecision,
    SignalRecord,
    StrategyPair,
    StrategyRecord,
)
from app.engine.state import ENGINE
from app.engine.view import PREFIX
from app.execution.booking import Trade, book_fills, close_position, open_position
from app.execution.sender import (
    Both,
    FillNow,
    NewOrder,
    Sender,
    StopLoss,
    TakeProfit,
    is_clear_no,
)
from app.portfolio.records import NotUnderstood, moment, positive, spot_balances, text
from app.risk.rules import QUOTE, PairRules
from app.strategies.interface import PositionSide

type Group = Sequence[OrderRecord]

# An order is valid for five seconds. One that Binance does not know after this was never placed.
SURELY_KNOWN = timedelta(seconds=15)
# An order that Binance did know does not disappear, unless Demo Trading was reset.
SURELY_GONE = timedelta(minutes=1)
# After this many refusals, the position is closed instead of protected.
MOST_REFUSALS = 3
# What a long and a short need for their stop-loss and take-profit.
NOT_FREE: Mapping[PositionSide, str] = {
    "long": "Its coins are not free, most likely because of an order of yours on Binance.",
    "short": "There is not enough free USDT to buy it back, most likely because of an order of "
    "yours on Binance.",
}
PRICE_HAS_PASSED = "The price has passed it already."
NEEDS_MORE_USDT = (
    "Binance wanted more free USDT for the stop-loss of a short than there was, so the bot bought "
    "it back at once."
)

WAITS: frozenset[Purpose] = frozenset({"stop-loss", "take-profit"})
_ENDED = {"FILLED", "CANCELED", "REJECTED", "EXPIRED", "EXPIRED_IN_MATCH"}
_KINDS: Mapping[Purpose, CloseKind] = {
    "close": "signal",
    "stop-loss": "stop-loss",
    "take-profit": "take-profit",
    "unprotected": "unprotected",
}
_NO_SUCH_ORDER = -2013
# Binance keeps orders without a trade for 90 days.
_ARCHIVED = -2026


class OrderLost(Exception):
    """Binance does not know an order any more that was open there."""


@dataclass(frozen=True)
class Heard:
    """What Binance says about one order."""

    number: int
    # Of the stop-loss and take-profit together.
    list_number: int | None
    status: str
    executed: Decimal
    row: Mapping[str, Any]

    @property
    def ended(self) -> bool:
        return self.status in _ENDED


def read_balances(account: Any) -> dict[str, tuple[Decimal, Decimal]]:
    """Of the Spot wallet: free, and locked in orders."""
    try:
        return spot_balances(account)
    except (NotUnderstood, AttributeError) as problem:
        raise UnexpectedAnswer(f"Your balances cannot be read: {problem}.") from None


def new_id() -> str:
    return PREFIX + secrets.token_hex(12)


def save_new(db: Session, *orders: OrderRecord) -> None:
    """Before they are sent, so that a crash cannot lose them."""
    db.add_all(orders)
    db.flush()
    for order in orders:
        db.add(OrderEvent(order_id=order.id, to_status=order.status, occurred_at=order.created_at))


def groups_of(orders: Sequence[OrderRecord]) -> list[Group]:
    groups: dict[str, list[OrderRecord]] = {}
    for order in orders:
        groups.setdefault(order.list_client_id or order.client_order_id, []).append(order)
    return list(groups.values())


class Tracker:
    def __init__(
        self,
        database: Database,
        account_id: int,
        binance: Binance,
        sender: Sender,
        market: Market,
        now: Callable[[], datetime],
    ) -> None:
        self._database = database
        self._account_id = account_id
        self._binance = binance
        self._sender = sender
        self._market = market
        self._now = now

    @contextmanager
    def changing(self) -> Iterator[tuple[Session, BotState]]:
        """For everything that changes orders or positions.

        An emergency stop waits until this is saved. What is saved after it sees it.
        """
        with self._database.begin() as db:
            yield db, db.scalars(select(BotState).with_for_update(read=True)).one()

    def free_usdt(self) -> Decimal:
        """What an order could spend at this moment."""
        account = self._binance.get(endpoints.ACCOUNT, omitZeroBalances="true")
        return read_balances(account).get(QUOTE, (Decimal(0), Decimal(0)))[0]

    # --- Which orders there are ---

    def unsettled(self) -> list[Group]:
        """Those without a clear result."""
        return self._groups(UNSETTLED)

    def unfinished(self) -> list[Group]:
        """Those, and the ones that wait on Binance."""
        return self._groups(UNFINISHED)

    def _groups(self, statuses: Sequence[OrderStatus]) -> list[Group]:
        with self._database() as db:
            found = db.scalars(
                select(OrderRecord)
                .where(OrderRecord.account_id == self._account_id, OrderRecord.status.in_(statuses))
                .order_by(OrderRecord.id)
            )
            groups = groups_of(list(found))
            # Of a pair, the other half belongs to it, whatever its status is.
            return [self._whole(db, group) for group in groups]

    def _whole(self, db: Session, group: Group) -> Group:
        if (list_id := group[0].list_client_id) is None:
            return group
        same = select(OrderRecord).where(OrderRecord.list_client_id == list_id)
        return list(db.scalars(same.order_by(OrderRecord.id)))

    # --- Sending ---

    def send(self, group: Group) -> None:
        """Exactly once, right after `save_new`. Nothing sends the same order again."""
        try:
            answer = self._hand_over(group)
            rows = answer.get("orderReports") if len(group) > 1 else [answer]
            heard = [_read(row) for row in rows] if isinstance(rows, list) else []
        except BinanceProblem as problem:
            if not is_clear_no(problem):
                self._note_unknown(group, problem)
                raise
            self._note_refusal(group, problem)
            if not isinstance(problem, RequestRefused):
                raise
            return
        self._apply(group, {str(one.row.get("clientOrderId")): one for one in heard})

    def _hand_over(self, group: Group) -> dict[str, Any]:
        if len(group) == 1:
            return self._sender.place(_as_new(group[0]))
        parts = [_as_new(order) for order in group]
        [stop_loss] = [part for part in parts if isinstance(part, StopLoss)]
        [take_profit] = [part for part in parts if isinstance(part, TakeProfit)]
        assert group[0].list_client_id is not None  # noqa: S101
        return self._sender.place_both(Both(group[0].list_client_id, stop_loss, take_profit))

    # --- Finding out ---

    def settle_all(self) -> bool:
        """Whether every order has a clear result now."""
        settled, lost = True, None
        for group in self.unsettled():
            try:
                settled &= self.settle(group)
            except OrderLost as problem:
                # The others may still have an answer.
                lost = problem
        if lost is not None:
            raise lost
        return settled

    def settle(self, group: Group) -> bool:
        """Asks Binance what became of these orders, and books them if they have ended."""
        heard = {}
        for order in group:
            if (found := self._ask(order)) is not None:
                heard[order.client_order_id] = found
        if heard:
            return self._apply(group, heard)
        age = self._now() - group[0].sent_at
        if any(order.binance_order_id is not None for order in group):
            if age > SURELY_GONE:
                raise OrderLost(
                    f"Binance does not know the order #{group[0].id} any more, which was open "
                    'there. If you reset Demo Trading, stop the bot and choose "Start again" on '
                    "the Portfolio page."
                )
            return False
        if age < SURELY_KNOWN:
            return False
        self._note_never_placed(group)
        return True

    def _ask(self, order: OrderRecord) -> Heard | None:
        # Once Binance has given it a number, that is safer: IDs can be used again.
        which: dict[str, str | int] = (
            {"origClientOrderId": order.client_order_id}
            if order.binance_order_id is None
            else {"orderId": order.binance_order_id}
        )
        try:
            return _read(self._binance.get(endpoints.ONE_ORDER, symbol=order.symbol, **which))
        except RequestRefused as problem:
            if problem.code == _NO_SUCH_ORDER:
                return None
            if problem.code == _ARCHIVED and order.binance_order_id is not None:
                return Heard(order.binance_order_id, None, "CANCELED", Decimal(0), {})
            raise

    def _apply(self, group: Group, heard: Mapping[str, Heard]) -> bool:
        """Brings the records in line with Binance. False when it has to be asked again."""
        if any(order.client_order_id not in heard for order in group):
            return False
        if group[0].purpose not in WAITS:
            # These never wait. When one seems to, the answer is from a moment too early.
            return all(one.ended for one in heard.values()) and self._finish(group, heard)
        if all(one.ended for one in heard.values()):
            return self._finish(group, heard)
        if any(order.status == "cancelling" for order in group) or _take_profit_began(group, heard):
            # What is left of a take-profit has no stop-loss any more, so it is put back anew.
            self.cancel(group, heard)
            return False
        if any(one.ended or one.executed for one in heard.values()):
            # One of the two is being carried out right now, and the other is about to end.
            return False
        self._note_open(group, heard)
        return True

    def _finish(self, group: Group, heard: Mapping[str, Heard]) -> bool:
        symbol = group[0].symbol
        # Before the transaction, because these may ask Binance.
        rules = self._market.rules(symbol)
        trades = {}
        for order in group:
            one = heard[order.client_order_id]
            found = self._trades(symbol, one, rules) if one.executed else []
            if found is None:
                return False
            trades[order.id] = found
        with self.changing() as (db, _):
            orders = [db.get_one(OrderRecord, order.id, with_for_update=True) for order in group]
            if not any(order.status in UNFINISHED for order in orders):
                return True
            by_bot = any(order.status == "cancelling" for order in orders)
            traded = any(trades.values())
            for order in orders:
                one = heard[order.client_order_id]
                self._book(db, order, one, trades[order.id], rules, by_bot=by_bot, traded=traded)
            if orders[0].purpose in WAITS:
                self._after_waiting(db, orders)
        return True

    def _trades(self, symbol: str, heard: Heard, rules: PairRules) -> list[Trade] | None:
        """None while Binance does not list all of them yet."""
        rows = self._binance.get(endpoints.TRADES_OF_ORDER, symbol=symbol, orderId=heard.number)
        if not isinstance(rows, list):
            raise UnexpectedAnswer("Binance's list of trades cannot be read.")
        worth: dict[str, Decimal] = {}
        trades = []
        for row in rows:
            trade = read_trade(row)
            asset = trade.fee_asset
            if asset == rules.coin:
                worth[asset] = trade.price
            elif trade.fee and asset not in worth:
                worth[asset] = self._market.in_usdt(asset)
            trades.append(with_fee_worth(trade, worth.get(asset, Decimal(0))))
        complete = sum((trade.quantity for trade in trades), Decimal(0)) == heard.executed
        return trades if complete else None

    def _book(
        self,
        db: Session,
        order: OrderRecord,
        heard: Heard,
        trades: list[Trade],
        rules: PairRules,
        *,
        by_bot: bool,
        traded: bool,
    ) -> None:
        now = self._now()
        order.binance_order_id = heard.number
        order.binance_list_id = heard.list_number
        order.executed_quantity = heard.executed
        order.executed_usdt = sum((trade.value for trade in trades), Decimal(0))
        order.finished_at = now
        status = _final_status(order, heard)
        note = None
        if order.purpose in WAITS and status == "cancelled":
            order.ended_by, note = _who_ended_it(heard, by_bot=by_bot, traded=traded)
        if trades:
            fills = book_fills(db, order.account_id, order.symbol, order.side, trades, order)
            if order.purpose == "open":
                open_position(db, order, fills, rules)
            else:
                order.realised_pnl = close_position(db, order, fills, _KINDS[order.purpose], rules)
        self._move(db, order, status, note, heard.row)
        record_order(db, now, order)

    def _after_waiting(self, db: Session, orders: Sequence[OrderRecord]) -> None:
        position = db.get_one(Position, orders[0].position_id, with_for_update=True)
        if position.remaining == 0 or position.protection == "refused":
            return
        if all(order.ended_by == "you" for order in orders):
            position.protection = "removed"
            position.protection_note = (
                "You cancelled it on Binance, so the bot does not put it back."
            )
            _record_protection(
                db, self._now(), position, "You cancelled a stop-loss or take-profit", "warning"
            )
        else:
            position.protection, position.protection_note = "needed", None

    # --- Cancelling ---

    def release(self, position_id: int) -> bool:
        """Cancels the stop-loss and take-profit of this position, because the bot closes it.

        False when that is not certain yet. They are put back for whatever is not closed.
        """
        for group in self.unfinished():
            if group[0].purpose in WAITS and group[0].position_id == position_id:
                self.cancel(group)
        return all(
            self.settle(group) for group in self.unfinished() if group[0].position_id == position_id
        )

    def cancel(self, group: Group, heard: Mapping[str, Heard] | None = None) -> None:
        """Safe to repeat. What became of them is asked afterwards, whatever the answer is."""
        first = heard[group[0].client_order_id] if heard else None
        with self.changing() as (db, _):
            for order in group:
                order = db.get_one(OrderRecord, order.id, with_for_update=True)
                if order.status in UNFINISHED and order.status != "cancelling":
                    self._move(db, order, "cancelling")
            if group[0].position_id is not None:
                position = db.get_one(Position, group[0].position_id, with_for_update=True)
                if position.protection == "placed":
                    position.protection = "needed"
        number = group[0].binance_order_id or (first.number if first else None)
        list_number = group[0].binance_list_id or (first.list_number if first else None)
        try:
            if len(group) > 1 and list_number is not None:
                self._sender.cancel_both(group[0].symbol, list_number)
            elif number is not None:
                self._sender.cancel(group[0].symbol, number)
        except RequestRefused:
            # Most likely it has ended by itself.
            pass

    # --- Noting what happened ---

    def _note_open(self, group: Group, heard: Mapping[str, Heard]) -> None:
        with self.changing() as (db, _):
            for order in group:
                one = heard[order.client_order_id]
                order = db.get_one(OrderRecord, order.id, with_for_update=True)
                order.binance_order_id, order.binance_list_id = one.number, one.list_number
                if order.status != "open":
                    self._move(db, order, "open", None, one.row)
            position = db.get_one(Position, group[0].position_id, with_for_update=True)
            position.protection, position.protection_note = "placed", None
            position.refusals = 0

    def _note_unknown(self, group: Group, problem: BinanceProblem) -> None:
        with self.changing() as (db, _):
            for order in group:
                order = db.get_one(OrderRecord, order.id, with_for_update=True)
                self._move(db, order, "unknown", str(problem))
                record_order(db, self._now(), order)

    def _note_never_placed(self, group: Group) -> None:
        with self.changing() as (db, _):
            for order in group:
                order = db.get_one(OrderRecord, order.id, with_for_update=True)
                order.finished_at = self._now()
                self._move(db, order, "never placed", "It never arrived at Binance.")
                record_order(db, self._now(), order)

    def _note_refusal(self, group: Group, problem: BinanceProblem) -> None:
        with self.changing() as (db, _):
            for order in group:
                order = db.get_one(OrderRecord, order.id, with_for_update=True)
                order.finished_at = self._now()
                self._move(db, order, "rejected", str(problem))
                record_order(db, self._now(), order)
            if group[0].purpose not in WAITS or not isinstance(problem, RequestRefused):
                return
            position = db.get_one(Position, group[0].position_id, with_for_update=True)
            not_free = _balance_is_not_free(problem)
            if not_free and position.side == "long":
                # Selling it would fail for the same reason.
                note_not_free(db, self._now(), position)
                return
            position.refusals += 1
            if _price_has_passed(problem):
                give_up_protection(db, self._now(), position, PRICE_HAS_PASSED)
            elif position.refusals >= MOST_REFUSALS:
                give_up_protection(db, self._now(), position, str(problem))
                if not_free:
                    # Otherwise the next short would end in the same way.
                    switch_off(db, self._now(), position.symbol, NEEDS_MORE_USDT)
            elif not_free:
                note_not_free(db, self._now(), position)

    def _move(
        self,
        db: Session,
        order: OrderRecord,
        status: OrderStatus,
        note: str | None = None,
        payload: Mapping[str, Any] | None = None,
    ) -> None:
        db.add(
            OrderEvent(
                order_id=order.id,
                from_status=order.status,
                to_status=status,
                note=note,
                payload=dict(payload) if payload else None,
                occurred_at=self._now(),
            )
        )
        order.status, order.status_reason = status, note


# --- Reading Binance's answers ---


def _read(row: Any) -> Heard:
    try:
        if not isinstance(row, dict) or not isinstance(row.get("orderId"), int):
            raise NotUnderstood('"orderId" is missing')
        list_number = row.get("orderListId")
        return Heard(
            row["orderId"],
            list_number if isinstance(list_number, int) and list_number >= 0 else None,
            text(row, "status"),
            positive(row, "executedQty"),
            row,
        )
    except NotUnderstood as problem:
        raise UnexpectedAnswer(f"Binance's order cannot be read: {problem.reason}.") from None


def read_trade(row: Any) -> Trade:
    """Without what the fee was worth."""
    try:
        if not isinstance(row, dict) or not isinstance(row.get("id"), int):
            raise NotUnderstood('"id" is missing')
        return Trade(
            number=row["id"],
            price=positive(row, "price"),
            quantity=positive(row, "qty"),
            value=positive(row, "quoteQty"),
            fee=positive(row, "commission"),
            fee_asset=text(row, "commissionAsset"),
            fee_usdt=Decimal(0),
            at=moment(row, "time"),
        )
    except NotUnderstood as problem:
        raise UnexpectedAnswer(f"Binance's trade cannot be read: {problem.reason}.") from None


def with_fee_worth(trade: Trade, price: Decimal) -> Trade:
    values = {**vars(trade), "fee_usdt": trade.fee * price}
    return Trade(**values)


def _as_new(order: OrderRecord) -> NewOrder:
    what = order.client_order_id, order.symbol, order.side, order.requested_quantity
    if order.purpose == "stop-loss":
        assert order.stop_price is not None  # noqa: S101
        return StopLoss(*what, order.stop_price)
    assert order.limit_price is not None  # noqa: S101
    if order.purpose == "take-profit":
        return TakeProfit(*what, order.limit_price)
    return FillNow(*what, order.limit_price)


def _take_profit_began(group: Group, heard: Mapping[str, Heard]) -> bool:
    """It has filled in part and still waits with the rest."""
    return any(
        order.purpose == "take-profit"
        and heard[order.client_order_id].executed > 0
        and not heard[order.client_order_id].ended
        for order in group
    )


def give_up_protection(db: Session, now: datetime, position: Position, why: str) -> None:
    """The bot closes one that cannot have the stop-loss or take-profit you decided on."""
    if position.protection != "needed":
        return
    position.protection = "refused"
    position.protection_note = f"Binance does not accept its stop-loss or take-profit. {why}"
    _record_protection(db, now, position, "A stop-loss or take-profit is not possible", "error")


def note_not_free(db: Session, now: datetime, position: Position) -> None:
    """Placing it is tried again at every check."""
    if position.protection_note != NOT_FREE[position.side]:
        position.protection_note = NOT_FREE[position.side]
        _record_protection(
            db, now, position, "A stop-loss or take-profit cannot be placed", "warning"
        )


def switch_off(db: Session, now: datetime, symbol: str, why: str) -> None:
    """For every strategy, until you switch the pair on again."""
    for pair in db.scalars(select(StrategyPair).where(StrategyPair.symbol == symbol)):
        pair.enabled, pair.changed_at, pair.reason = False, now, why


def note_not_closed(db: Session, now: datetime, position: Position, why: str) -> None:
    """It has no stop-loss, and it cannot be closed either. That is tried again all the time."""
    note = f"Binance does not accept its stop-loss or take-profit, and it is still open. {why}"
    if position.protection_note != note:
        position.protection_note = note
        _record_protection(db, now, position, "A position cannot be closed now", "error")


def _record_protection(
    db: Session, now: datetime, position: Position, event: str, severity: Severity
) -> None:
    audit.record(
        db,
        now,
        actor=ENGINE,
        category="bot",
        event=event,
        severity=severity,
        related_ids={
            "position": position.id,
            "strategy": position.strategy_id,
            "evaluation": _run_of(db, db.get_one(OrderRecord, position.order_id)),
        },
        details={
            "strategy": _name_of(db, position.strategy_id),
            "pair": position.symbol,
            "position": f"{position.side} #{position.id}",
            "reason": position.protection_note,
        },
    )


def _balance_is_not_free(problem: BinanceProblem) -> bool:
    return "insufficient balance" in str(problem).lower()


def _price_has_passed(problem: BinanceProblem) -> bool:
    """The stop-loss or take-profit would be carried out at once."""
    said = str(problem).lower()
    return any(
        words in said
        for words in (
            "would trigger immediately",
            "would immediately match",
            "relationship of the prices",
        )
    )


def _final_status(order: OrderRecord, heard: Heard) -> OrderStatus:
    if heard.executed >= order.requested_quantity:
        return "filled"
    if heard.executed > 0:
        return "partly filled"
    return "cancelled" if order.purpose in WAITS else "not filled"


def _who_ended_it(heard: Heard, *, by_bot: bool, traded: bool) -> tuple[Any, str]:
    if traded:
        return "Binance", "The other one of the two was carried out."
    if by_bot:
        return "bot", "The bot cancelled it."
    if heard.status == "CANCELED":
        return "you", "You cancelled it on Binance."
    return "Binance", f"Binance ended it ({heard.status})."


# --- The audit log ---


_RESULTS: Mapping[OrderStatus, tuple[str, Severity]] = {
    "unknown": ("Order without a clear answer", "warning"),
    "filled": ("Order filled", "info"),
    "partly filled": ("Order partly filled", "info"),
    "not filled": ("Order not filled", "info"),
    "cancelled": ("Order cancelled", "info"),
    "rejected": ("Order rejected by Binance", "warning"),
    "never placed": ("Order never placed", "warning"),
}


_PURPOSES: Mapping[Purpose, str] = {
    "open": "open a {}",
    "close": "close a {}",
    "stop-loss": "stop-loss of a {}",
    "take-profit": "take-profit of a {}",
    "unprotected": "close a {} without a stop-loss",
}


def record_order(db: Session, now: datetime, order: OrderRecord) -> None:
    event, severity = _RESULTS[order.status]
    details = {
        "strategy": _name_of(db, order.strategy_id),
        "pair": order.symbol,
        "purpose": _PURPOSES[order.purpose].format(order.position_side),
        "quantity": f"{order.executed_quantity:f}",
        "asked for": f"{order.requested_quantity:f}",
        "USDT": f"{order.executed_usdt:f}",
        "reason": order.status_reason,
    }
    audit.record(
        db,
        now,
        actor=ENGINE,
        category="order",
        event=event,
        severity=severity,
        related_ids={
            "order": order.id,
            "strategy": order.strategy_id,
            "evaluation": _run_of(db, order),
        },
        details={name: value for name, value in details.items() if value is not None},
    )


def _run_of(db: Session, order: OrderRecord) -> int | None:
    """The run that led to an order. For a stop-loss, that is the one that opened the position."""
    if order.decision_id is None:
        order = db.get_one(OrderRecord, db.get_one(Position, order.position_id).order_id)
    return db.scalar(
        select(SignalRecord.evaluation_id)
        .join(RiskDecision, RiskDecision.signal_id == SignalRecord.id)
        .where(RiskDecision.id == order.decision_id)
    )


def _name_of(db: Session, strategy_id: int) -> str:
    return db.get_one(StrategyRecord, strategy_id).name
