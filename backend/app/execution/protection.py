"""Puts the stop-loss and take-profit of every open buy on Binance, and keeps them there.

It also does so while the bot is stopped, because the buy was made with them.
"""

from collections.abc import Callable, Collection
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.db import Database
from app.engine.market import Market
from app.engine.models import UNFINISHED, BotState, Buy, OrderRecord, Protection, Purpose
from app.engine.view import View
from app.execution.booking import close_leftover
from app.execution.tracker import (
    COINS_NOT_FREE,
    MOST_REFUSALS,
    Group,
    Tracker,
    give_up_protection,
    new_id,
    note_coins_not_free,
    save_new,
)
from app.risk.rules import PairRules, coin_of
from app.risk.settings import current_limits
from app.risk.sizing import Quote, sale_at_market

ZERO = Decimal(0)
# Between tries to sell a buy that cannot be protected: when nothing filled at the worst price that
# you accept, and when Binance refused the order.
NOT_FILLED_PAUSE = timedelta(seconds=5)
REFUSED_PAUSE = timedelta(minutes=5)


def has_unfinished_order(db: Session, buy: Buy) -> bool:
    """Whether an order for these coins waits on Binance, or has no result yet."""
    about_it = or_(OrderRecord.buy_id == buy.id, OrderRecord.closes.contains([{"buy": buy.id}]))
    unfinished = select(OrderRecord.id).where(OrderRecord.status.in_(UNFINISHED), about_it)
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
        # When to try again to sell a buy that cannot be protected.
        self._sell_again_at: dict[int, datetime] = {}

    def place_missing(self, view: View | None = None, leave_out: Collection[str] = ()) -> bool:
        """Returns whether it sent anything.

        `view` shows whether the coins are free. Without one, the buy was made just now.
        `leave_out` are pairs with fewer coins than they should have.
        """
        sent = False
        used: dict[str, Decimal] = {}
        for buy in self._idle_buys("needed", leave_out):
            rules = self._market.rules(buy.symbol)
            if view is not None:
                coin = coin_of(buy.symbol)
                used[coin] = used.get(coin, ZERO) + rules.round_down(buy.remaining)
                if view.free(coin) < used[coin]:
                    with self._tracker.changing() as (db, _):
                        note_coins_not_free(db, self._now(), db.get_one(Buy, buy.id))
                    continue
            sent |= self._protect(buy.id, rules)
        return sent

    def sell_refused(self, leave_out: Collection[str] = ()) -> bool:
        """Buys that cannot have the stop-loss or take-profit you decided on."""
        return any([self._sell(buy) for buy in self._idle_buys("refused", leave_out)])

    def _idle_buys(self, protection: Protection, leave_out: Collection[str]) -> list[Buy]:
        """Oldest first, without those that have an order already."""
        with self._database() as db:
            found = db.scalars(
                select(Buy)
                .where(
                    Buy.account_id == self._account_id,
                    Buy.closed_at.is_(None),
                    Buy.protection == protection,
                    Buy.symbol.not_in(list(leave_out)),
                )
                .order_by(Buy.id)
            )
            return [buy for buy in found if not has_unfinished_order(db, buy)]

    # --- Placing ---

    def _protect(self, buy_id: int, rules: PairRules) -> bool:
        sent = False
        for _ in range(MOST_REFUSALS):
            group = self._save_protection(buy_id, rules)
            if not group:
                break
            sent = True
            self._tracker.send(group)
            with self._database() as db:
                buy = db.get_one(Buy, buy_id)
            if buy.protection != "needed" or buy.protection_note == COINS_NOT_FREE:
                break
        with self._database() as db:
            buy = db.get_one(Buy, buy_id)
        return (buy.protection == "refused" and self._sell(buy)) or sent

    def _save_protection(self, buy_id: int, rules: PairRules) -> Group:
        """Nothing when there is nothing to place, or not now."""
        now = self._now()
        with self._tracker.changing() as (db, state):
            buy = db.get_one(Buy, buy_id, with_for_update=True)
            if buy.closed_at or buy.protection != "needed" or has_unfinished_order(db, buy):
                return []
            quantity = rules.round_down(buy.remaining)
            lowest = buy.stop_loss or buy.take_profit
            if lowest is None or not rules.can_sell(quantity, lowest):
                give_up_protection(db, now, buy, "What is left of the buy is too small for it.")
                return []
            both = buy.stop_loss is not None and buy.take_profit is not None
            list_id = new_id() if both else None
            group = []
            if buy.stop_loss is not None:
                group.append(_sale(buy, "stop-loss", quantity, state, now, list_id))
                group[-1].stop_price = buy.stop_loss
            if buy.take_profit is not None:
                group.append(_sale(buy, "take-profit", quantity, state, now, list_id))
                group[-1].limit_price = buy.take_profit
            for order in group:
                order.buy_id = buy.id
            save_new(db, *group)
            return group

    # --- Selling ---

    def _sell(self, buy: Buy) -> bool:
        """Tried again until everything is sold. An emergency stop sells nothing."""
        if self._now() < self._sell_again_at.get(buy.id, self._now()):
            return False
        # Before anything can fail, so that a failure waits as well.
        self._sell_again_at[buy.id] = self._now() + NOT_FILLED_PAUSE
        rules = self._market.rules(buy.symbol)
        best = self._market.prices([buy.symbol])[buy.symbol]
        quote = Quote(best.bid, best.ask, age=ZERO, average=ZERO)
        now = self._now()
        with self._tracker.changing() as (db, state):
            buy = db.get_one(Buy, buy.id, with_for_update=True)
            limits = current_limits(db)
            if (
                state.status == "emergency stop"
                or limits is None
                or buy.closed_at
                or buy.protection != "refused"
                or has_unfinished_order(db, buy)
            ):
                return False
            close_leftover(db, buy, rules, best.bid, now)
            if buy.closed_at:
                return False
            order = _sale(buy, "unprotected", rules.round_down(buy.remaining), state, now)
            order.limit_price = sale_at_market(limits.limits, rules, quote)
            save_new(db, order)
        self._tracker.send([order])
        with self._database() as db:
            if db.get_one(OrderRecord, order.id).status == "rejected":
                self._sell_again_at[buy.id] = self._now() + REFUSED_PAUSE
        return True


def _sale(
    buy: Buy,
    purpose: Purpose,
    quantity: Decimal,
    state: BotState,
    now: datetime,
    list_id: str | None = None,
) -> OrderRecord:
    return OrderRecord(
        account_id=buy.account_id,
        strategy_id=buy.strategy_id,
        client_order_id=new_id(),
        list_client_id=list_id,
        symbol=buy.symbol,
        side="sell",
        purpose=purpose,
        closes=[{"buy": buy.id, "quantity": f"{quantity:f}"}],
        requested_quantity=quantity,
        status="sending",
        balance_before=free_now(state),
        created_at=now,
        sent_at=now,
    )


def free_now(state: BotState) -> Decimal | None:
    """USDT that could be spent when the account was last looked at."""
    return Decimal(state.account["free"]) if state.account else None
