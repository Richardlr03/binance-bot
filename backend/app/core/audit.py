"""Adds entries to the audit log, in the same transaction as the change they describe."""

from datetime import datetime
from typing import Any, Literal

from sqlalchemy.orm import Session

from app.core.models import AuditEntry

type Severity = Literal["info", "warning", "error"]


def record(
    db: Session,
    now: datetime,
    *,
    actor: str,
    category: str,
    event: str,
    severity: Severity = "info",
    related_ids: dict[str, Any] | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Never pass a password, code, token or key in `details`."""
    db.add(
        AuditEntry(
            occurred_at=now,
            actor=actor,
            category=category,
            severity=severity,
            event=event,
            related_ids=related_ids or {},
            details=details or {},
        )
    )
