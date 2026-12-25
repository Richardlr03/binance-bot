"""The sync worker's side of the connection: opens the key and asks Binance what it can do."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx2
from nacl.exceptions import CryptoError
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.binance import endpoints
from app.binance.client import Binance
from app.binance.errors import KeyRefused, UnexpectedAnswer
from app.binance.limits import Pacer
from app.binance.signing import ApiKey, ed25519_key, hmac_key
from app.core import audit
from app.core.db import Database
from app.core.sealing import unseal
from app.core.settings import AccountKind
from app.portfolio.connection import current_credential, request_sync, stop_runs
from app.portfolio.models import BinanceCredential, ExchangeAccount
from app.portfolio.permissions import why_refused

ACTOR = "sync"


@dataclass(frozen=True)
class Connected:
    """A key that was just checked, and the account it belongs to."""

    binance: Binance
    account_id: int


def open_key(private_key: SecretStr, credential: BinanceCredential) -> ApiKey:
    """Raises a `CryptoError` when it was locked with another key than the one on this computer."""
    make = ed25519_key if credential.key_type == "ed25519" else hmac_key
    return make(
        unseal(private_key, credential.sealed_api_key or b""),
        unseal(private_key, credential.sealed_secret or b""),
    )


class KeyChecker:
    def __init__(
        self,
        kind: AccountKind,
        database: Database,
        private_key: SecretStr,
        http: httpx2.Client,
        pacer: Pacer,
        now: Callable[[], datetime],
    ) -> None:
        self._kind = kind
        self._database = database
        self._private_key = private_key
        self._http = http
        self._pacer = pacer
        self._now = now

    def check(self) -> Connected | None:
        """Happens when you connect and before every sync. A key that can do too much is deleted.

        Demo Trading cannot say what a key may do, but there is only virtual money to lose there.
        Problems in reaching Binance are raised, because they say nothing about the key.
        """
        with self._database.begin() as db:
            credential = current_credential(db, self._kind)
            if credential is None or credential.sealed_api_key is None:
                return None
            number, is_new = credential.id, credential.status == "checking"

        try:
            key = open_key(self._private_key, credential)
        except CryptoError:
            self._refuse(
                number, "The stored key cannot be opened on this computer any more. Enter it again."
            )
            return None
        binance = Binance(self._kind, self._http, self._pacer, self._now, key)
        permissions = None
        try:
            if self._kind == "real":
                permissions = binance.get(endpoints.KEY_PERMISSIONS)
                refusal = why_refused(permissions)
                if refusal is not None:
                    self._refuse(number, refusal, permissions)
                    return None
            account = binance.get(endpoints.ACCOUNT, omitZeroBalances="true")
        except KeyRefused as problem:
            self._not_accepted(number, str(problem), is_new=is_new)
            return None
        user_id = account.get("uid") if isinstance(account, dict) else None
        if not isinstance(user_id, int) or isinstance(user_id, bool):
            raise UnexpectedAnswer("Binance did not say which account this key belongs to.")
        return self._accept(number, str(user_id), permissions, binance)

    def _accept(
        self, number: int, user_id: str, permissions: dict[str, Any] | None, binance: Binance
    ) -> Connected | None:
        now = self._now()
        with self._database.begin() as db:
            credential = self._same(db, number)
            if credential is None:
                return None
            is_new = credential.account_id is None
            account = self._account_of(db, user_id) if is_new else _current(db, credential)
            if account is None or account.exchange_user_id != user_id:
                # The history of two accounts must never mix.
                _delete_key(db, credential, now, "This key now belongs to another Binance account.")
                return None
            if is_new:
                account.connected_at, account.disconnected_at = now, None
                db.add(account)
                db.flush()
            if credential.status != "connected":
                event = "Binance connected" if is_new else "The Binance key works again"
                audit.record(
                    db,
                    now,
                    actor=ACTOR,
                    category="binance",
                    event=event,
                    details={"account": self._kind},
                )
            credential.account_id = account.id
            credential.permissions = permissions
            credential.status, credential.status_reason = "connected", None
            credential.checked_at = now
            if is_new:
                request_sync(db, now, account.id, "first")
            return Connected(binance, account.id)

    def _refuse(self, number: int, reason: str, permissions: Any = None) -> None:
        now = self._now()
        with self._database.begin() as db:
            credential = self._same(db, number)
            if credential is not None:
                credential.permissions = permissions if isinstance(permissions, dict) else None
                _delete_key(db, credential, now, reason)

    def _not_accepted(self, number: int, reason: str, *, is_new: bool) -> None:
        """Binance does not know the key. Nothing was shown to be wrong with what it may do."""
        now = self._now()
        with self._database.begin() as db:
            credential = self._same(db, number)
            if credential is None:
                return
            if not is_new:
                # It worked before, so this can pass, for example after a change of address.
                if credential.status != "failing":
                    audit.record(
                        db,
                        now,
                        actor=ACTOR,
                        category="binance",
                        event="Binance no longer accepts the key",
                        severity="error",
                        details={"reason": reason},
                    )
                credential.status, credential.status_reason = "failing", reason
                credential.checked_at = now
            elif credential.key_type == "ed25519":
                # Most likely a typing mistake. The pair of keys is still good.
                credential.sealed_api_key = credential.api_key_last4 = None
                credential.status, credential.status_reason = "preparing", reason
                credential.checked_at = now
            else:
                _delete_key(db, credential, now, reason)

    def _same(self, db: Session, number: int) -> BinanceCredential | None:
        """The key that was checked, unless you removed or replaced it in the meantime."""
        credential = current_credential(db, self._kind, lock=True)
        return credential if credential is not None and credential.id == number else None

    def _account_of(self, db: Session, user_id: str) -> ExchangeAccount:
        """A new key for a known account continues its history."""
        known = db.scalars(
            select(ExchangeAccount).where(
                ExchangeAccount.exchange == "binance",
                ExchangeAccount.kind == self._kind,
                ExchangeAccount.exchange_user_id == user_id,
            )
        ).one_or_none()
        return known or ExchangeAccount(
            exchange="binance", kind=self._kind, exchange_user_id=user_id
        )


def _delete_key(db: Session, credential: BinanceCredential, now: datetime, reason: str) -> None:
    """Only the reason stays, so the page can show it."""
    if credential.account_id is not None:
        stop_runs(db, credential.account_id, now)
        account = db.get_one(ExchangeAccount, credential.account_id)
        account.disconnected_at = now
        credential.account_id = None
    credential.sealed_api_key = credential.sealed_secret = credential.public_key = None
    credential.status, credential.status_reason = "refused", reason
    credential.checked_at = now
    audit.record(
        db,
        now,
        actor=ACTOR,
        category="binance",
        event="Binance key refused and deleted",
        severity="warning",
        details={"reason": reason},
    )


def _current(db: Session, credential: BinanceCredential) -> ExchangeAccount | None:
    return db.get(ExchangeAccount, credential.account_id)
