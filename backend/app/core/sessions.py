"""Signed-in browsers. They live in the database, so any of them can be ended at once."""

import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256

from sqlalchemy import ColumnElement, select, update
from sqlalchemy.orm import Session

from app.core import audit
from app.core.models import User, UserSession
from app.core.settings import Settings

# "Last seen" is written at most this often, so reading a page does not cost a write each time.
TOUCH_EVERY = timedelta(minutes=1)


@dataclass(frozen=True)
class NewSession:
    token: str
    csrf_token: str
    expires_at: datetime


@dataclass(frozen=True)
class SignedIn:
    session_id: int
    user_id: int
    username: str
    expires_at: datetime
    csrf_hash: bytes

    def csrf_matches(self, token: str) -> bool:
        return hmac.compare_digest(self.csrf_hash, _digest(token))


def start(
    db: Session,
    settings: Settings,
    now: datetime,
    user: User,
    ip_address: str | None,
    user_agent: str | None,
) -> NewSession:
    new = NewSession(
        token=secrets.token_urlsafe(32),
        csrf_token=secrets.token_urlsafe(32),
        expires_at=now + settings.session_max,
    )
    row = UserSession(
        user_id=user.id,
        token_hash=_digest(new.token),
        csrf_hash=_digest(new.csrf_token),
        created_at=now,
        last_seen_at=now,
        expires_at=new.expires_at,
        reauthenticated_at=now,
        ip_address=ip_address,
        user_agent=user_agent[:300] if user_agent else None,
    )
    db.add(row)
    db.flush()
    _record(db, now, user.username, "Signed in", session_id=row.id)
    return new


def find(
    db: Session, settings: Settings, now: datetime, token: str, *, in_use: bool = True
) -> SignedIn | None:
    found = db.execute(
        select(UserSession, User.username)
        .join(User, User.id == UserSession.user_id)
        .where(UserSession.token_hash == _digest(token), *_active(settings, now))
    ).one_or_none()
    if found is None:
        return None
    row, username = found
    if in_use and now - row.last_seen_at >= TOUCH_EVERY:
        row.last_seen_at = now
    return SignedIn(
        session_id=row.id,
        user_id=row.user_id,
        username=username,
        expires_at=row.expires_at,
        csrf_hash=row.csrf_hash,
    )


def note_confirmation(db: Session, now: datetime, signed_in: SignedIn) -> None:
    """The person has just proved again, with a new code, that it is them."""
    db.execute(
        update(UserSession)
        .where(UserSession.id == signed_in.session_id)
        .values(reauthenticated_at=now)
    )


def list_active(db: Session, settings: Settings, now: datetime) -> list[UserSession]:
    return list(
        db.scalars(
            select(UserSession)
            .where(*_active(settings, now))
            .order_by(UserSession.last_seen_at.desc(), UserSession.id.desc())
        )
    )


def end(db: Session, now: datetime, signed_in: SignedIn) -> None:
    db.execute(
        update(UserSession)
        .where(UserSession.id == signed_in.session_id, UserSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    _record(db, now, signed_in.username, "Signed out", session_id=signed_in.session_id)


def end_all(db: Session, now: datetime, actor: str) -> int:
    ended = db.scalars(
        update(UserSession)
        .where(UserSession.revoked_at.is_(None), UserSession.expires_at > now)
        .values(revoked_at=now)
        .returning(UserSession.id)
    ).all()
    _record(db, now, actor, "Signed out everywhere", sessions_ended=len(ended))
    return len(ended)


def _active(settings: Settings, now: datetime) -> tuple[ColumnElement[bool], ...]:
    return (
        UserSession.revoked_at.is_(None),
        UserSession.expires_at > now,
        UserSession.last_seen_at > now - settings.session_idle,
    )


def _record(db: Session, now: datetime, actor: str, event: str, **details: int) -> None:
    audit.record(db, now, actor=actor, category="sign-in", event=event, details=details)


def _digest(token: str) -> bytes:
    # A plain hash is enough: the tokens are 256 random bits, so they cannot be guessed.
    return sha256(token.encode()).digest()
