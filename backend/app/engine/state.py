"""Whether the bot may trade. It is saved, so it survives a restart.

The dashboard and the engine both change it. Stopping always works at once, also when the engine is
not running. Starting has to wait for the engine, which first checks that everything is ready.
"""

from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import audit
from app.engine.models import BotState, BotStatus

ENGINE = "engine"
# A start that nobody picked up by then is dropped, so that it never takes effect by surprise.
START_WAITS = timedelta(minutes=1)


class NotNow(Exception):
    """The bot is in a state in which this is not possible. The message says why."""


def read_state(db: Session) -> BotState:
    return db.scalars(select(BotState)).one()


def lock_state(db: Session) -> BotState:
    """Waits for an order that is being saved right now, and makes the next one wait."""
    return db.scalars(select(BotState).with_for_update()).one()


def ask_to_start(db: Session, now: datetime, actor: str) -> None:
    state = lock_state(db)
    if state.status == "emergency stop":
        raise NotNow("Lift the emergency stop first.")
    if state.status == "running":
        raise NotNow("The bot is running already.")
    _change(db, state, now, actor, "starting", None)


def started(db: Session, now: datetime) -> bool:
    """False when you changed your mind in the meantime."""
    state = lock_state(db)
    if state.status != "starting":
        return False
    state.started_at = now
    _change(db, state, now, ENGINE, "running", None)
    return True


def stop(db: Session, now: datetime, actor: str, reason: str) -> bool:
    """Runs no strategy and places no new order. Open positions keep their stop-losses."""
    state = lock_state(db)
    if state.status not in ("starting", "running"):
        return False
    _change(db, state, now, actor, "stopped", reason)
    return True


def emergency_stop(db: Session, now: datetime, actor: str) -> None:
    state = lock_state(db)
    if state.status != "emergency stop":
        _change(db, state, now, actor, "emergency stop", "You pressed the emergency stop.")


def lift_emergency_stop(db: Session, now: datetime, actor: str) -> None:
    """The bot stays stopped until you start it again."""
    state = lock_state(db)
    if state.status != "emergency stop":
        raise NotNow("There is no emergency stop to lift.")
    reason = "You lifted the emergency stop."
    _change(db, state, now, actor, "stopped", reason, "Emergency stop lifted")


def note_trouble(db: Session, now: datetime, trouble: str | None) -> None:
    """Why there are no new orders at the moment. None when everything works again."""
    state = lock_state(db)
    # Only when it begins and ends. One problem can have many messages, such as a bad connection.
    if (trouble is None) != (state.trouble is None):
        audit.record(
            db,
            now,
            actor=ENGINE,
            category="bot",
            event="The engine has a problem" if trouble else "The engine works again",
            severity="error" if trouble else "info",
            details={"problem": trouble or state.trouble},
        )
    state.trouble = trouble
    state.trouble_since = (state.trouble_since or now) if trouble else None


_EVENTS: dict[BotStatus, str] = {
    "starting": "Start pressed",
    "running": "Bot started",
    "stopped": "Bot stopped",
    "emergency stop": "Emergency stop",
}


def _change(
    db: Session,
    state: BotState,
    now: datetime,
    actor: str,
    status: BotStatus,
    reason: str | None,
    event: str | None = None,
) -> None:
    before = state.status
    state.status, state.reason = status, reason
    state.changed_at, state.changed_by = now, actor
    by_itself = status == "stopped" and actor == ENGINE
    audit.record(
        db,
        now,
        actor=actor,
        category="bot",
        event=event or _EVENTS[status],
        severity="error" if by_itself else "info",
        details={"before": before, **({"reason": reason} if reason else {})},
    )
