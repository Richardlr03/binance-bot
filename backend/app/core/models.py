"""Tables for sign-in, the paper/live stamp, the audit log and the running programs.

Other tables arrive in the phase that first uses them. docs/proposal.md lists them all.
"""

from datetime import datetime
from decimal import Decimal
from typing import Any, TypeAliasType, get_args

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    LargeBinary,
    MetaData,
    Numeric,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_N_name)s",
            "pk": "pk_%(table_name)s",
        }
    )
    type_annotation_map = {  # noqa: RUF012 - SQLAlchemy reads this as configuration
        str: Text,
        bytes: LargeBinary,
        datetime: DateTime(timezone=True),
        dict[str, Any]: JSONB,
        # Amounts and prices are never floating point.
        Decimal: Numeric(38, 18),
    }


def one_of(column: str, allowed: TypeAliasType) -> CheckConstraint:
    values = ", ".join(f"'{value}'" for value in get_args(allowed.__value__))
    return CheckConstraint(f"{column} IN ({values})", name=column)


class AppEnvironment(Base):
    """Marks this database as paper or live. A trigger stops the row from ever changing."""

    __tablename__ = "app_environment"
    __table_args__ = (
        CheckConstraint("only_row", name="one_row"),
        CheckConstraint("environment IN ('paper', 'live')", name="known"),
    )

    only_row: Mapped[bool] = mapped_column(primary_key=True, server_default=text("true"))
    environment: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class User(Base):
    """The one person who may sign in."""

    __tablename__ = "users"
    __table_args__ = (Index("one_account", text("(true)"), unique=True),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    username: Mapped[str] = mapped_column(unique=True)
    password_hash: Mapped[str]
    totp_secret_encrypted: Mapped[bytes]
    # The time step of the last code used, so that no code works twice.
    totp_last_step: Mapped[int | None] = mapped_column(BigInteger)
    failed_logins: Mapped[int] = mapped_column(server_default=text("0"))
    locked_until: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class UserSession(Base):
    """A signed-in browser. Only hashes are stored, so a database copy cannot be used to sign in."""

    __tablename__ = "sessions"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[bytes] = mapped_column(unique=True)
    csrf_hash: Mapped[bytes]
    created_at: Mapped[datetime]
    last_seen_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    reauthenticated_at: Mapped[datetime]
    revoked_at: Mapped[datetime | None]
    ip_address: Mapped[str | None]
    user_agent: Mapped[str | None]


class AuditEntry(Base):
    """What happened and who did it. A trigger stops entries from being changed or removed."""

    __tablename__ = "audit_log"
    __table_args__ = (CheckConstraint("severity IN ('info', 'warning', 'error')", name="severity"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(index=True)
    actor: Mapped[str]
    category: Mapped[str]
    severity: Mapped[str]
    event: Mapped[str]
    related_ids: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    details: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))


class Program(Base):
    """Says that a background program is alive, so a page never waits for one that is not."""

    __tablename__ = "programs"

    name: Mapped[str] = mapped_column(primary_key=True)
    started_at: Mapped[datetime]
    seen_at: Mapped[datetime]
    # Why it cannot do its work the usual way.
    problem: Mapped[str | None]
