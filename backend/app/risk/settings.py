"""Your limits in the database. Every change adds a version, so old decisions keep theirs."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.engine.models import RiskSettings
from app.risk.limits import LIMIT_NAMES, Limits


@dataclass(frozen=True)
class SavedLimits:
    version: int
    limits: Limits
    created_at: datetime


def current_limits(db: Session) -> SavedLimits | None:
    """None until you have set them for the first time."""
    row = db.scalars(select(RiskSettings).order_by(RiskSettings.version.desc()).limit(1)).first()
    if row is None:
        return None
    limits = Limits(
        **{name: getattr(row, name) for name in LIMIT_NAMES},
        default_stop_loss=row.default_stop_loss,
        default_take_profit=row.default_take_profit,
        protected=read_amounts(row.protected_amounts),
    )
    return SavedLimits(row.version, limits, row.created_at)


def save_limits(db: Session, now: datetime, actor: str, limits: Limits) -> int:
    row = RiskSettings(
        **{name: getattr(limits, name) for name in LIMIT_NAMES},
        default_stop_loss=limits.default_stop_loss,
        default_take_profit=limits.default_take_profit,
        protected_amounts={
            coin: f"{amount:f}" for coin, amount in sorted(limits.protected.items()) if amount > 0
        },
        created_at=now,
        created_by=actor,
    )
    db.add(row)
    db.flush()
    return row.version


def read_amounts(saved: Mapping[str, Any]) -> dict[str, Decimal]:
    return {name: Decimal(amount) for name, amount in saved.items()}
