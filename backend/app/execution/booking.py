"""Turns the trades of an order into positions and their results.

Works on the records only, inside one transaction with the new status of the order. So an order is
either booked completely or not at all, and never twice: every trade has one row, by its number.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy.orm import Session

from app.engine.models import CloseKind, Fill, OrderRecord, Position, PositionClose, Side, gain
from app.portfolio import figures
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
    # Your history may have these trades already, without knowing of any position.
    figures.outdate(db, account_id)
    return fills


def open_position(
    db: Session, order: OrderRecord, fills: Sequence[Fill], rules: PairRules
) -> Position:
    """A long is what arrived, and what it cost. A short is what was sold, and what it brought."""
    traded = sum((fill.quantity for fill in fills), ZERO)
    value = sum((fill.value_usdt for fill in fills), ZERO)
    fees = sum((fill.fee_usdt for fill in fills), ZERO)
    if order.position_side == "long":
        arrived = [_arrived(fill, rules) for fill in fills]
        quantity = sum((coins for coins, _ in arrived), ZERO)
        entry = sum((cost for _, cost in arrived), ZERO)
    else:
        quantity, entry = traded, value - fees
    has_exits = order.then_stop_loss is not None or order.then_take_profit is not None
    position = Position(
        account_id=order.account_id,
        strategy_id=order.strategy_id,
        symbol=order.symbol,
        side=order.position_side,
        order_id=order.id,
        quantity=quantity,
        remaining=quantity,
        entry_price=exact(value / traded),
        entry_usdt=entry,
        entry_left=entry,
        fees_usdt=fees,
        realised_pnl=ZERO,
        stop_loss=order.then_stop_loss,
        take_profit=order.then_take_profit,
        protection="needed" if has_exits else "none",
        refusals=0,
        opened_at=max(fill.occurred_at for fill in fills),
    )
    db.add(position)
    db.flush()
    close_leftover(db, position, rules, fills[-1].price, position.opened_at)
    return position


def close_position(
    db: Session, order: OrderRecord, fills: Sequence[Fill], kind: CloseKind, rules: PairRules
) -> Decimal:
    """Books what was sold or bought back to the position of the order. Returns its result.

    A short is bought back with a few coins too many, for the fee and because Binance only takes
    round numbers. Those that are not needed are yours, with their share of what they cost.
    """
    position = db.get_one(Position, order.position_id, with_for_update=True)
    result = ZERO
    for fill in fills:
        if position.side == "long":
            coins, value, fee = fill.quantity, fill.value_usdt, fill.fee_usdt
        else:
            coins, paid = _arrived(fill, rules)
            # Without the fee, whether it was paid in coins or apart.
            value = exact(fill.value_usdt * coins / fill.quantity)
            fee = paid - value
        part = min(coins, position.remaining)
        if part <= 0:
            continue
        if part < coins:
            value, fee = value * part / coins, fee * part / coins
        result += close_part(db, position, part, kind, value, fee, fill.occurred_at, fill)
    close_leftover(db, position, rules, fills[-1].price, fills[-1].occurred_at)
    return result


def close_part(
    db: Session,
    position: Position,
    quantity: Decimal,
    kind: CloseKind,
    value: Decimal,
    fee: Decimal,
    at: datetime,
    fill: Fill | None = None,
) -> Decimal:
    """`value` is what these coins were sold or bought back for, without the fee.

    What the position was opened for is shared out by quantity. The last part gets the rest, so
    nothing is lost.
    """
    everything = quantity == position.remaining
    entry = position.entry_left
    if not everything:
        entry = exact(entry * quantity / position.remaining)
    value, fee = exact(value), exact(fee)
    result = gain(position.side, entry, value) - fee
    db.add(
        PositionClose(
            position_id=position.id,
            fill_id=fill.id if fill is not None else None,
            kind=kind,
            quantity=quantity,
            entry_usdt=entry,
            exit_usdt=value,
            fee_usdt=fee,
            realised_pnl=result,
            closed_at=at,
        )
    )
    position.remaining -= quantity
    position.entry_left -= entry
    position.fees_usdt += fee
    position.realised_pnl += result
    if position.remaining == 0:
        position.closed_at = at
    db.flush()
    return result


def close_leftover(
    db: Session, position: Position, rules: PairRules, price: Decimal, at: datetime
) -> None:
    """Too little to ever be traded again. It leaves for what it was opened for, which is neither a
    gain nor a loss."""
    if position.remaining == 0:
        return
    # A short can buy back one step more than it has to.
    long = position.side == "long"
    coins = position.remaining if long else rules.round_up(position.remaining)
    if not rules.is_enough(coins, price):
        value = position.entry_left
        close_part(db, position, position.remaining, "leftover", value, ZERO, at)


def _arrived(fill: Fill, rules: PairRules) -> tuple[Decimal, Decimal]:
    """The coins of a buy, and what they cost with the fee.

    A fee that was taken from the coins is in this already: there are fewer coins for the same.
    """
    if fill.fee_asset == rules.coin:
        return fill.quantity - fill.fee, fill.value_usdt
    return fill.quantity, fill.value_usdt + fill.fee_usdt
