"""For after you reset your virtual funds in Demo Trading, which takes everything of the bot away.

Binance keeps no order and no coin over a reset. So the open positions end here too, for what they
were opened for: they are neither a gain nor a loss. Past orders and results stay.
"""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core import audit
from app.engine.models import (
    UNFINISHED,
    DailyRisk,
    OrderEvent,
    OrderRecord,
    Position,
    StrategyMemory,
)
from app.engine.state import NotNow, lock_state
from app.execution.booking import close_part

RESET = "You reset your virtual funds."


def start_again(db: Session, now: datetime, actor: str, account_id: int) -> None:
    """Call this in the same transaction in which your history starts again."""
    state = lock_state(db)
    if state.status in ("starting", "running"):
        raise NotNow("Stop the bot first. Then your history can start again.")
    orders = db.scalars(
        select(OrderRecord).where(
            OrderRecord.account_id == account_id, OrderRecord.status.in_(UNFINISHED)
        )
    ).all()
    for order in orders:
        db.add(
            OrderEvent(
                order_id=order.id,
                from_status=order.status,
                to_status="cancelled",
                note=RESET,
                occurred_at=now,
            )
        )
        order.status, order.status_reason, order.ended_by = "cancelled", RESET, "Binance"
        order.finished_at = now
    positions = db.scalars(
        select(Position).where(Position.account_id == account_id, Position.closed_at.is_(None))
    ).all()
    for position in positions:
        value = position.entry_left
        close_part(db, position, position.remaining, "reset", value, Decimal(0), now)
    # The day begins once more, with the new funds.
    today = DailyRisk.day == now.date()
    db.execute(delete(DailyRisk).where(DailyRisk.account_id == account_id, today))
    db.execute(delete(StrategyMemory).where(StrategyMemory.account_id == account_id))
    state.account = state.checked_at = None
    audit.record(
        db,
        now,
        actor=actor,
        category="bot",
        event="The bot starts again with nothing open",
        details={"orders": len(orders), "positions": len(positions)},
    )
