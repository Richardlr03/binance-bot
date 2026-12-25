"""Turns the trades of an order into buys and their results.

Works on the records only, inside one transaction with the new status of the order. So an order is
either booked completely or not at all, and never twice: every trade has one row, by its number.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy.orm import Session

from app.engine.models import Buy, BuyClose, CloseKind, Fill, OrderRecord, Side
from app.risk.rules import PairRules

ZERO = Decimal(0)
# The database keeps this many decimals.
DECIMALS = 18


def exact(amount: Decimal) -> Decimal:
    return round(amount, DECIMALS)


@dataclass(frozen=True)
class Trade:
    """One trade, as Binance lists it."""

    number: int
    price: Decimal
    quantity: Decimal
    value: Decimal
    fee: Decimal
    fee_asset: str
    # What the fee was worth.
    fee_usdt: Decimal
    at: datetime


def book_fills(
    db: Session,
    account_id: int,
    symbol: str,
    side: Side,
    trades: Sequence[Trade],
    order: OrderRecord | None = None,
) -> list[Fill]:
    fills = [
        Fill(
            account_id=account_id,
            order_id=order.id if order is not None else None,
            symbol=symbol,
            side=side,
            binance_trade_id=trade.number,
            price=trade.price,
            quantity=trade.quantity,
            value_usdt=trade.value,
            fee=trade.fee,
            fee_asset=trade.fee_asset,
            fee_usdt=exact(trade.fee_usdt),
            occurred_at=trade.at,
        )
        for trade in trades
    ]
    db.add_all(fills)
    # A trade that is there already stops the whole transaction here.
    db.flush()
    return fills


def open_buy(db: Session, order: OrderRecord, fills: Sequence[Fill], rules: PairRules) -> Buy:
    """What arrived, and what it cost with its fee."""
    in_coins = [fill for fill in fills if fill.fee_asset == rules.coin]
    paid_apart = [fill for fill in fills if fill.fee_asset != rules.coin]
    quantity = sum((fill.quantity for fill in fills), ZERO)
    quantity -= sum((fill.fee for fill in in_coins), ZERO)
    # A fee that was taken from the coins is in this already: there are fewer coins for it.
    cost = sum((fill.value_usdt for fill in fills), ZERO)
    cost += sum((fill.fee_usdt for fill in paid_apart), ZERO)
    has_exits = order.then_stop_loss is not None or order.then_take_profit is not None
    buy = Buy(
        account_id=order.account_id,
        strategy_id=order.strategy_id,
        symbol=order.symbol,
        order_id=order.id,
        quantity=quantity,
        remaining=quantity,
        cost_usdt=cost,
        cost_left=cost,
        fees_usdt=sum((fill.fee_usdt for fill in fills), ZERO),
        realised_pnl=ZERO,
        stop_loss=order.then_stop_loss,
        take_profit=order.then_take_profit,
        protection="needed" if has_exits else "none",
        refusals=0,
        opened_at=max(fill.occurred_at for fill in fills),
    )
    db.add(buy)
    db.flush()
    close_leftover(db, buy, rules, fills[-1].price, buy.opened_at)
    return buy


def close_buys(
    db: Session, order: OrderRecord, fills: Sequence[Fill], kind: CloseKind, rules: PairRules
) -> Decimal:
    """Hands out what was sold to the buys that the order was for. Returns their result.

    What is left after that came from coins that no strategy bought.
    """
    plan = [(part["buy"], Decimal(part["quantity"])) for part in order.closes]
    buys = {number: db.get_one(Buy, number, with_for_update=True) for number, _ in plan}
    result = ZERO
    for fill in fills:
        left, value, fee = fill.quantity, fill.value_usdt, fill.fee_usdt
        for position, (number, planned) in enumerate(plan):
            buy = buys[number]
            quantity = min(left, planned, buy.remaining)
            if quantity <= 0:
                continue
            all_of_it = quantity == left
            part_value = value if all_of_it else exact(value * quantity / left)
            part_fee = fee if all_of_it else exact(fee * quantity / left)
            result += close_part(
                db, buy, quantity, kind, part_value, part_fee, fill.occurred_at, fill
            )
            left, value, fee = left - quantity, value - part_value, fee - part_fee
            plan[position] = (number, planned - quantity)
    for buy in buys.values():
        close_leftover(db, buy, rules, fills[-1].price, fills[-1].occurred_at)
    return result


def close_part(
    db: Session,
    buy: Buy,
    quantity: Decimal,
    kind: CloseKind,
    proceeds: Decimal,
    fee: Decimal,
    at: datetime,
    fill: Fill | None = None,
) -> Decimal:
    """The cost is shared out by quantity. The last part gets the rest, so nothing is lost."""
    everything = quantity == buy.remaining
    cost = buy.cost_left if everything else exact(buy.cost_left * quantity / buy.remaining)
    proceeds, fee = exact(proceeds), exact(fee)
    result = proceeds - fee - cost
    db.add(
        BuyClose(
            buy_id=buy.id,
            fill_id=fill.id if fill is not None else None,
            kind=kind,
            quantity=quantity,
            cost_usdt=cost,
            proceeds_usdt=proceeds,
            fee_usdt=fee,
            realised_pnl=result,
            closed_at=at,
        )
    )
    buy.remaining -= quantity
    buy.cost_left -= cost
    buy.fees_usdt += fee
    buy.realised_pnl += result
    if buy.remaining == 0:
        buy.closed_at = at
    db.flush()
    return result


def close_leftover(db: Session, buy: Buy, rules: PairRules, price: Decimal, at: datetime) -> None:
    """Too little to ever be sold. It leaves at its cost, which is neither a gain nor a loss."""
    if buy.remaining > 0 and not rules.can_sell(buy.remaining, price):
        close_part(db, buy, buy.remaining, "leftover", buy.cost_left, ZERO, at)
