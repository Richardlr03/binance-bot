"""The web API's side of the connection. It can store your key, but it cannot open it again.

The sync worker does the rest: it opens the key, checks it with Binance and reads your history.
Demo Trading and your real account each have their own key here, so they never get mixed up.
"""

import re
from datetime import datetime

from pydantic import SecretStr
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.binance.signing import new_ed25519_pair
from app.core import audit
from app.core.sealing import seal
from app.core.settings import AccountKind, Settings
from app.portfolio import ledger
from app.portfolio.models import (
    BinanceCredential,
    ExchangeAccount,
    SyncJob,
    SyncRun,
    Trigger,
)


class ConnectionProblem(Exception):
    """Something that you can solve. The message says how."""


def current_credential(
    db: Session, kind: AccountKind, *, lock: bool = False
) -> BinanceCredential | None:
    query = select(BinanceCredential).where(BinanceCredential.account_kind == kind)
    return db.scalars(query.with_for_update() if lock else query).one_or_none()


def current_account(db: Session, kind: AccountKind) -> ExchangeAccount | None:
    """The connected account, or else the one that was connected last: its history stays."""
    return db.scalars(
        select(ExchangeAccount)
        .where(ExchangeAccount.kind == kind)
        .order_by(ExchangeAccount.disconnected_at.desc().nulls_first(), ExchangeAccount.id.desc())
        .limit(1)
    ).one_or_none()


def new_key_pair(db: Session, settings: Settings, now: datetime, *, actor: str) -> str:
    """Makes a pair of keys and returns the public half, which you give to Binance."""
    _make_room(db, settings.binance_account)
    private, public = new_ed25519_pair()
    db.add(
        BinanceCredential(
            account_kind=settings.binance_account,
            key_type="ed25519",
            public_key=public,
            sealed_secret=seal(settings.sealing_public_key, private),
            status="preparing",
            created_at=now,
        )
    )
    _record(db, now, actor, settings.binance_account, "New key pair made")
    return public


def check_format(
    api_key: SecretStr, secret: SecretStr | None
) -> tuple[SecretStr, SecretStr | None]:
    """Without the spaces that can come along when copying. Catches most copying mistakes."""
    return _cleaned(api_key, "API key"), _cleaned(secret, "secret key") if secret else None


def store_key(
    db: Session,
    settings: Settings,
    now: datetime,
    api_key: SecretStr,
    secret: SecretStr | None,
    *,
    actor: str,
) -> None:
    """Expects keys from `check_format`. Without a secret, the API key belongs to the pair that
    was made here."""
    kind = settings.binance_account
    if secret is None:
        credential = current_credential(db, kind, lock=True)
        if credential is None or credential.status != "preparing":
            raise ConnectionProblem("Make a key pair first, and give its public half to Binance.")
    else:
        _make_room(db, kind)
        credential = BinanceCredential(
            account_kind=kind,
            key_type="hmac",
            sealed_secret=seal(settings.sealing_public_key, secret),
            created_at=now,
        )
        db.add(credential)
    credential.sealed_api_key = seal(settings.sealing_public_key, api_key)
    credential.api_key_last4 = api_key.get_secret_value()[-4:]
    credential.status = "checking"
    credential.status_reason = None
    db.flush()
    _record(db, now, actor, kind, "Binance key entered")


def disconnect(db: Session, kind: AccountKind, now: datetime, *, actor: str) -> bool:
    """Deletes the key and stops a running sync. The history stays."""
    credential = current_credential(db, kind, lock=True)
    if credential is None:
        return False
    if credential.account_id is not None:
        stop_runs(db, credential.account_id, now)
        db.execute(
            update(ExchangeAccount)
            .where(ExchangeAccount.id == credential.account_id)
            .values(disconnected_at=now)
        )
    db.delete(credential)
    db.flush()
    _record(db, now, actor, kind, "Binance disconnected")
    return True


def start_again(db: Session, kind: AccountKind, now: datetime, *, actor: str) -> None:
    """For after you reset your virtual funds: a new history, which the next sync begins."""
    if kind != "demo":
        raise ConnectionProblem("Only a history in Demo Trading can start again.")
    credential = current_credential(db, kind, lock=True)
    if credential is None or credential.account_id is None:
        raise ConnectionProblem("Binance is not connected.")
    # A sync that is running now has read the balance already, and still belongs to the old one.
    stop_runs(db, credential.account_id, now)
    ledger.end_demo(db, credential.account_id)
    request_sync(db, now, credential.account_id, "manual")
    _record(db, now, actor, kind, "Demo Trading history started again")


def stop_runs(db: Session, account_id: int, now: datetime) -> None:
    stopped = db.scalars(
        update(SyncRun)
        .where(SyncRun.account_id == account_id, SyncRun.status.in_(("waiting", "running")))
        .values(status="stopped", finished_at=now)
        .returning(SyncRun.id)
    ).all()
    db.execute(
        update(SyncJob)
        .where(SyncJob.run_id.in_(stopped), SyncJob.status.in_(("waiting", "running")))
        .values(status="stopped", finished_at=now)
    )


def request_sync(db: Session, now: datetime, account_id: int, trigger: Trigger) -> bool:
    """False when a sync is already waiting or running, so that there is never a second one."""
    created = db.scalar(
        insert(SyncRun)
        .values(account_id=account_id, trigger=trigger, status="waiting", requested_at=now)
        .on_conflict_do_nothing()
        .returning(SyncRun.id)
    )
    return created is not None


def _make_room(db: Session, kind: AccountKind) -> None:
    """A key that is in use must be disconnected first. One that never worked is replaced."""
    credential = current_credential(db, kind, lock=True)
    if credential is None:
        return
    if credential.status in {"connected", "failing"}:
        raise ConnectionProblem("Disconnect the current key first.")
    if credential.status == "checking":
        raise ConnectionProblem("The last key is still being checked. Wait a moment.")
    db.execute(delete(BinanceCredential).where(BinanceCredential.id == credential.id))
    db.expunge(credential)


def _record(db: Session, now: datetime, actor: str, kind: AccountKind, event: str) -> None:
    audit.record(db, now, actor=actor, category="binance", event=event, details={"account": kind})


def _cleaned(entered: SecretStr, name: str) -> SecretStr:
    value = entered.get_secret_value().strip()
    if not re.fullmatch(r"[A-Za-z0-9]{16,256}", value):
        raise ConnectionProblem(f"That is not a Binance {name}. Copy it again, without spaces.")
    return SecretStr(value)
