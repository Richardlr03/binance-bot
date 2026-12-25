"""Results by day: of your whole account for the daily limit, and of every strategy."""

from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core import audit
from app.engine.models import Buy, BuyClose, DailyRisk, Fill, StrategyDay
from app.engine.state import ENGINE
from app.engine.view import Overview, View
from app.risk.limits import Limits
from app.risk.rules import QUOTE, coin_of
from app.risk.settings import read_amounts

ZERO = Decimal(0)
DAY = timedelta(days=1)


# --- Your whole account ---


def update_daily_risk(
    db: Session, account_id: int, view: View, seen: Overview, limits: Limits | None
) -> DailyRisk:
    """What you won or lost today. `view` has to be from after the last trade that is booked.

    The bot knows what its own trades did to your balances. Every other change is a transfer: it is
    taken out of the result, at the price of this moment.
    """
    day = view.at.date()
    amounts = {QUOTE: seen.usdt} | {each.coin: each.owned for each in seen.positions.values()}
    last_fill = db.scalar(select(func.max(Fill.id)).where(Fill.account_id == account_id)) or 0
    row = db.get(DailyRisk, (account_id, day), with_for_update=True)
    if row is None:
        row = DailyRisk(
            account_id=account_id,
            day=day,
            opened_at=view.at,
            opening_equity=seen.equity,
            transfers=ZERO,
            lowest_pnl=ZERO,
        )
        db.add(row)
    else:
        row.transfers += _transfers(db, row, amounts, view)
    row.equity = seen.equity
    row.pnl = seen.equity - row.opening_equity - row.transfers
    row.lowest_pnl = min(row.lowest_pnl, row.pnl)
    row.amounts = {coin: f"{amount:f}" for coin, amount in sorted(amounts.items())}
    row.last_fill_id, row.updated_at = last_fill, view.at
    if limits is not None and row.limit_hit_at is None:
        allowed = row.base_equity * limits.max_daily_loss
        if allowed > 0 and row.pnl <= -allowed:
            row.limit_hit_at = view.at
            audit.record(
                db,
                view.at,
                actor=ENGINE,
                category="risk",
                event="Daily loss limit reached",
                severity="warning",
                details={"lost": f"{-row.pnl:.2f} USDT", "limit": f"{allowed:.2f} USDT"},
            )
    db.flush()
    return row


def _transfers(db: Session, row: DailyRisk, amounts: Mapping[str, Decimal], view: View) -> Decimal:
    before = read_amounts(row.amounts)
    coins = {*before, *amounts}
    fills = db.scalars(
        select(Fill).where(
            Fill.account_id == row.account_id,
            Fill.id > row.last_fill_id,
            # Those without an order are yours.
            Fill.order_id.is_not(None),
        )
    )
    by_bot, fees_elsewhere = _effects(fills, coins)
    worth = ZERO
    for coin in coins:
        # A coin that starts or stops to count goes in or out as a whole.
        change = amounts.get(coin, ZERO) - before.get(coin, ZERO) - by_bot.get(coin, ZERO)
        if change:
            worth += change * (1 if coin == QUOTE else view.prices[coin + QUOTE].bid)
    # Paid with a coin that is not part of the equity, so the loss would not show otherwise.
    return worth + fees_elsewhere


def _effects(
    fills: Iterable[Fill], coins: Collection[str]
) -> tuple[Mapping[str, Decimal], Decimal]:
    """What the trades did to every coin, and the fees that were paid with other ones."""
    effects: dict[str, Decimal] = defaultdict(Decimal)
    elsewhere = ZERO
    for fill in fills:
        sign = 1 if fill.side == "buy" else -1
        effects[coin_of(fill.symbol)] += sign * fill.quantity
        effects[QUOTE] -= sign * fill.value_usdt
        if fill.fee_asset in coins:
            effects[fill.fee_asset] -= fill.fee
        else:
            elsewhere += fill.fee_usdt
    return effects, elsewhere


# --- Strategies ---


@dataclass
class _Day:
    opened: int = 0
    closed: int = 0
    realised: Decimal = ZERO
    fees: Decimal = ZERO
    unrealised: Decimal = ZERO
    held: Decimal = ZERO


@dataclass(frozen=True)
class OpenAtEnd:
    """What was left of a buy when a day ended."""

    strategy_id: int
    symbol: str
    day: date
    quantity: Decimal
    cost: Decimal


@dataclass
class StrategyDays:
    """Works out some days again, from the buys and what became of them."""

    account_id: int
    first: date
    last: date
    days: dict[tuple[int, str, date], _Day] = field(default_factory=lambda: defaultdict(_Day))
    open_at_end: list[OpenAtEnd] = field(default_factory=list)

    def save(self, db: Session, prices: Mapping[tuple[str, date], Decimal]) -> None:
        """`prices` are from the end of each day, and for today from now."""
        for left in self.open_at_end:
            day = self.days[left.strategy_id, left.symbol, left.day]
            value = left.quantity * prices[left.symbol, left.day]
            day.held += value
            day.unrealised += value - left.cost
        db.execute(
            delete(StrategyDay).where(
                StrategyDay.account_id == self.account_id,
                StrategyDay.day.between(self.first, self.last),
            )
        )
        db.add_all(
            StrategyDay(
                account_id=self.account_id,
                strategy_id=strategy_id,
                symbol=symbol,
                day=day,
                opened_buys=found.opened,
                closed_buys=found.closed,
                realised_pnl=found.realised,
                fees_usdt=found.fees,
                unrealised_pnl=found.unrealised,
                value_held=found.held,
            )
            for (strategy_id, symbol, day), found in self.days.items()
        )


def strategy_days(db: Session, account_id: int, today: date) -> StrategyDays | None:
    """Everything since the last time, and always yesterday, because a trade can be booked late."""
    mine = Buy.account_id == account_id
    first_buy = db.scalar(select(func.min(Buy.opened_at)).where(mine))
    if first_buy is None:
        return None
    done = select(func.max(StrategyDay.day)).where(StrategyDay.account_id == account_id)
    first = max(min(db.scalar(done) or first_buy.date(), today - DAY), first_buy.date())
    begins, ends = _midnight(first), _midnight(today + DAY)
    result = StrategyDays(account_id, first, today)
    buys = db.scalars(
        select(Buy).where(
            mine, Buy.opened_at < ends, Buy.closed_at.is_(None) | (Buy.closed_at >= begins)
        )
    ).all()
    numbers = [buy.id for buy in buys]
    closes: dict[int, list[BuyClose]] = defaultdict(list)
    for close in db.scalars(select(BuyClose).where(BuyClose.buy_id.in_(numbers))):
        closes[close.buy_id].append(close)
    fees_of_order = select(Fill.order_id, func.sum(Fill.fee_usdt)).group_by(Fill.order_id)
    orders = [buy.order_id for buy in buys]
    buying_fees = {
        order_id: fee
        for order_id, fee in db.execute(fees_of_order.where(Fill.order_id.in_(orders)))
    }
    for buy in buys:
        _add(result, buy, closes[buy.id], buying_fees.get(buy.order_id, ZERO))
    return result


def _add(result: StrategyDays, buy: Buy, closes: list[BuyClose], buying_fee: Decimal) -> None:
    def on(day: date) -> _Day:
        return result.days[buy.strategy_id, buy.symbol, day]

    if buy.opened_at.date() >= result.first:
        on(buy.opened_at.date()).opened += 1
        on(buy.opened_at.date()).fees += buying_fee
    for close in closes:
        if close.closed_at.date() >= result.first:
            on(close.closed_at.date()).realised += close.realised_pnl
            on(close.closed_at.date()).fees += close.fee_usdt
    if buy.closed_at is not None:
        on(buy.closed_at.date()).closed += 1
    day = max(result.first, buy.opened_at.date())
    while day <= result.last:
        gone = [close for close in closes if close.closed_at.date() <= day]
        quantity = buy.quantity - sum((close.quantity for close in gone), ZERO)
        if quantity > 0:
            cost = buy.cost_usdt - sum((close.cost_usdt for close in gone), ZERO)
            result.open_at_end.append(OpenAtEnd(buy.strategy_id, buy.symbol, day, quantity, cost))
        day += DAY


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time(0), UTC)
