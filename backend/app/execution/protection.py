"""Puts the stop-loss and take-profit of every open position on Binance, and keeps them there.

It also does so while the bot is stopped, because the position was opened with them.
"""

from collections.abc import Callable, Collection
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.db import Database
from app.engine.market import Market
from app.engine.models import UNFINISHED, BotState, OrderRecord, Position, Protection, Purpose
from app.engine.view import View
from app.execution.booking import close_leftover
from app.execution.tracker import (
    MOST_REFUSALS,
    NOT_FREE,
    PRICE_HAS_PASSED,
    Group,
    Tracker,
    give_up_protection,
    new_id,
    note_not_closed,
    note_not_free,
    save_new,
)
from app.risk.rules import QUOTE, PairRules, coin_of
from app.risk.settings import current_limits
from app.risk.sizing import Left, Quote, size_close, to_buy_back

ZERO = Decimal(0)
ONE = Decimal(1)
# Between tries to close a position that cannot be protected: when nothing filled at the worst
# price that you accept, and when Binance refused the order.
NOT_FILLED_PAUSE = timedelta(seconds=5)
REFUSED_PAUSE = timedelta(minutes=5)


def has_unfinished_order(db: Session, position: Position) -> bool:
    """Whether an order for it waits on Binance, or has no result yet."""
    unfinished = select(OrderRecord.id).where(
        OrderRecord.position_id == position.id, OrderRecord.status.in_(UNFINISHED)
    )
    return db.scalar(unfinished.limit(1)) is not None


class Protector:
    def __init__(
        self,
        database: Database,
        account_id: int,
        tracker: Tracker,
        market: Market,
        now: Callable[[], datetime],
    ) -> None:
        self._database = database
        self._account_id = account_id
        self._tracker = tracker
        self._market = market
        self._now = now
        # When to try again to close a position that cannot be protected.
        self._close_again_at: dict[int, datetime] = {}

    def place_missing(self, view: View | None = None, leave_out: Collection[str] = ()) -> bool:
        """Returns whether it sent anything.

        `view` shows whether the coins and the USDT for them are free. Without one, only positions
        that were opened just now are looked at. `leave_out` are pairs with fewer coins than the
        longs should have.
        """
        sent = False
        used: dict[str, Decimal] = {}
        for position in self._idle("needed", leave_out):
            rules = self._market.rules(position.symbol)
            if view is None:
                if position.protection_note in NOT_FREE.values():
                    continue
            elif _must_be_bought_back(position, view):
                sent |= self._give_up(position)
                continue
            else:
                asset, needed = self._takes(position, rules)
                needed += used.get(asset, ZERO)
                if view.free(asset) < needed:
                    with self._tracker.changing() as (db, _):
                        position = db.get_one(Position, position.id, with_for_update=True)
                        note_not_free(db, self._now(), position)
                    continue
                used[asset] = needed
            sent |= self._protect(position, rules)
        return sent

    def close_refused(self, leave_out: Collection[str] = ()) -> bool:
        """Positions that cannot have the stop-loss or take-profit you decided on."""
        return any([self._close(position) for position in self._idle("refused", leave_out)])

    def _idle(self, protection: Protection, leave_out: Collection[str]) -> list[Position]:
        """Oldest first, without those that have an order already."""
        with self._database() as db:
            found = db.scalars(
                select(Position)
                .where(
                    Position.account_id == self._account_id,
                    Position.closed_at.is_(None),
                    Position.protection == protection,
                    or_(Position.side == "short", Position.symbol.not_in(list(leave_out))),
                )
                .order_by(Position.id)
            )
            return [position for position in found if not has_unfinished_order(db, position)]

    def _fee(self, position: Position) -> Decimal:
        """Only a short needs it. So a long never waits for an answer about it."""
        return self._market.fee(position.symbol) if position.side == "short" else ZERO

    def _takes(self, position: Position, rules: PairRules) -> tuple[str, Decimal]:
        """What Binance may lock for its stop-loss and take-profit."""
        quantity = _all_of_it(position, rules, self._fee(position))
        if position.side == "long":
            return coin_of(position.symbol), quantity
        return QUOTE, quantity * (position.stop_loss or ZERO)

    def _give_up(self, position: Position) -> bool:
        with self._tracker.changing() as (db, _):
            position = db.get_one(Position, position.id, with_for_update=True)
            give_up_protection(db, self._now(), position, PRICE_HAS_PASSED)
        return self._close(position)

    # --- Placing ---

    def _protect(self, position: Position, rules: PairRules) -> bool:
        sent, position_id, fee = False, position.id, self._fee(position)
        for _ in range(MOST_REFUSALS):
            group = self._save_protection(position_id, rules, fee)
            if not group:
                break
            sent = True
            self._tracker.send(group)
            with self._database() as db:
                position = db.get_one(Position, position_id)
            if position.protection != "needed" or position.protection_note in NOT_FREE.values():
                break
        with self._database() as db:
            position = db.get_one(Position, position_id)
        return (position.protection == "refused" and self._close(position)) or sent

    def _save_protection(self, position_id: int, rules: PairRules, fee: Decimal) -> Group:
        """Nothing when there is nothing to place, or not now."""
        now = self._now()
        with self._tracker.changing() as (db, state):
            position = db.get_one(Position, position_id, with_for_update=True)
            if (
                position.closed_at
                or position.protection != "needed"
                or has_unfinished_order(db, position)
            ):
                return []
            quantity = _all_of_it(position, rules, fee)
            stop, take = position.stop_loss, position.take_profit
            prices = [price for price in (stop, take) if price is not None]
            if not prices or not rules.is_enough(quantity, min(prices)):
                give_up_protection(db, now, position, "What is left of it is too small.")
                return []
            list_id = new_id() if len(prices) == 2 else None
            group = []
            if stop is not None:
                group.append(_closing(position, "stop-loss", quantity, state, now, list_id))
                group[-1].stop_price = stop
            if take is not None:
                group.append(_closing(position, "take-profit", quantity, state, now, list_id))
                group[-1].limit_price = take
            save_new(db, *group)
            return group

    # --- Closing ---

    def _close(self, position: Position) -> bool:
        """Tried again until everything is closed. An emergency stop closes nothing."""
        if self._now() < self._close_again_at.get(position.id, self._now()):
            return False
        # Before anything can fail, so that a failure waits as well.
        self._close_again_at[position.id] = self._now() + NOT_FILLED_PAUSE
        symbol, short = position.symbol, position.side == "short"
        rules, fee = self._market.rules(symbol), self._fee(position)
        free = self._tracker.free_usdt() if short else ZERO
        best = self._market.prices([symbol])[symbol]
        quote = Quote(best.bid, best.ask, age=ZERO, average=ZERO)
        now = self._now()
        with self._tracker.changing() as (db, state):
            position = db.get_one(Position, position.id, with_for_update=True)
            limits = current_limits(db)
            if (
                state.status == "emergency stop"
                or limits is None
                or position.closed_at
                or position.protection != "refused"
                or has_unfinished_order(db, position)
            ):
                return False
            if not short:
                close_leftover(db, position, rules, best.bid, now)
                if position.closed_at:
                    return False
            left = Left(position.side, position.remaining)
            decision = size_close(limits.limits, rules, quote, left, ONE, fee, free)
            if not decision.approved:
                too_little = short and decision.limiting_rule == "USDT to buy it back"
                note_not_closed(
                    db, now, position, NOT_FREE["short"] if too_little else decision.explanation
                )
                return False
            order = _closing(position, "unprotected", decision.quantity, state, now)
            order.limit_price = decision.price
            save_new(db, order)
        self._tracker.send([order])
        with self._database() as db:
            if db.get_one(OrderRecord, order.id).status == "rejected":
                self._close_again_at[position.id] = self._now() + REFUSED_PAUSE
        return True


def _must_be_bought_back(position: Position, view: View) -> bool:
    """The price has reached the stop-loss of a short that has none on Binance. Even without enough
    USDT for all of it, the bot buys back as much as it can."""
    ask = view.prices[position.symbol].ask
    return position.side == "short" and position.stop_loss is not None and ask >= position.stop_loss


def _all_of_it(position: Position, rules: PairRules, fee: Decimal) -> Decimal:
    """How many coins an order for the whole position trades."""
    if position.side == "long":
        return rules.round_down(position.remaining)
    return to_buy_back(rules, position.remaining, fee)


def _closing(
    position: Position,
    purpose: Purpose,
    quantity: Decimal,
    state: BotState,
    now: datetime,
    list_id: str | None = None,
) -> OrderRecord:
    return OrderRecord(
        account_id=position.account_id,
        strategy_id=position.strategy_id,
        position_id=position.id,
        client_order_id=new_id(),
        list_client_id=list_id,
        symbol=position.symbol,
        side="sell" if position.side == "long" else "buy",
        purpose=purpose,
        requested_quantity=quantity,
        status="sending",
        balance_before=usdt_now(state),
        created_at=now,
        sent_at=now,
    )


def usdt_now(state: BotState) -> Decimal | None:
    """All USDT, when the account was last looked at."""
    return Decimal(state.account["usdt"]) if state.account else None
