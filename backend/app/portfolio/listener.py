"""Notices within seconds when something happens in your account. Part of the sync program.

Binance sends a message for every order, trade and transfer in Spot. A message only asks for the
usual sync, which then reads what happened. The trading engine looks at your account as well. While
no messages come, your balances are compared every ten seconds instead.
"""

import logging
import threading
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import httpx2
from nacl.exceptions import CryptoError
from pydantic import SecretStr
from sqlalchemy import update
from sqlalchemy.exc import OperationalError

from app.binance import endpoints
from app.binance.client import Binance
from app.binance.errors import BinanceProblem, SlowDown, Unreachable
from app.binance.limits import Pacer
from app.binance.signing import ApiKey
from app.binance.stream import Hear, listening
from app.core.db import Database
from app.core.programs import show_that_it_runs
from app.core.settings import AccountKind
from app.portfolio.checks import open_key
from app.portfolio.connection import current_credential, request_sync
from app.portfolio.models import ExchangeAccount
from app.portfolio.report import last_run
from app.portfolio.sync import RunStopped

logger = logging.getLogger(__name__)

NAME = "listener"
LOOK_EVERY = 1.0
SHOW_EVERY = timedelta(seconds=10)
COMPARE_EVERY = timedelta(seconds=10)
# One order has several messages, so the sync waits a moment for the last one.
SYNC_AFTER = timedelta(seconds=1)
# After the connection ended. Doubles every time, up to a minute.
FIRST_PAUSE = timedelta(seconds=1)
LONGEST_PAUSE = timedelta(minutes=1)
# After a clear no, such as to a key that may not listen.
PAUSE_AFTER_NO = timedelta(minutes=10)

type Listen = Callable[[AccountKind, ApiKey, datetime], AbstractContextManager[Hear]]


@dataclass(frozen=True)
class _Connection:
    """Whose account it is. Anything that changes here ends the work with it."""

    credential: tuple[int, str, bytes]
    account_id: int
    key: ApiKey
    binance: Binance


class Listener:
    def __init__(
        self,
        kind: AccountKind,
        database: Database,
        private_key: SecretStr,
        http: httpx2.Client,
        pacer: Pacer,
        now: Callable[[], datetime],
        listen: Listen = listening,
    ) -> None:
        self._kind = kind
        self._database = database
        self._private_key = private_key
        self._http = http
        self._pacer = pacer
        self._now = now
        self._listen = listen
        self._pause = FIRST_PAUSE
        # When to ask for a sync, once something has happened.
        self._sync_at: datetime | None = None
        self._compare_at = now()
        self._balances: Any = None
        # What the page shows: since when it works like this, and what does not work.
        self._shown: tuple[datetime, str | None] = now(), None
        self._show_at = now()

    def run(self, done: threading.Event) -> None:
        """Works until `done` is set."""
        while not done.is_set():
            pause = LOOK_EVERY
            try:
                if (connection := self._connect()) is not None:
                    self._work(connection, done)
            except RunStopped:
                # You disconnected, or the program ends.
                pass
            except OperationalError:
                logger.warning("The database cannot be reached.")
            except Exception:
                logger.exception("Listening to Binance failed")
                pause = LONGEST_PAUSE.total_seconds()
            done.wait(pause)

    def _connect(self) -> _Connection | None:
        with self._database() as db:
            found = current_credential(db, self._kind)
        if (
            found is None
            or found.status not in {"connected", "failing"}
            or found.account_id is None
            or found.sealed_api_key is None
        ):
            return None
        try:
            key = open_key(self._private_key, found)
        except CryptoError:
            return None
        # It never repeats a question by itself, because it asks again soon in any case.
        binance = Binance(self._kind, self._http, self._pacer, self._now, key, retry_after=())
        return _Connection(
            (found.id, found.status, found.sealed_api_key), found.account_id, key, binance
        )

    def _still_the_same(self, connection: _Connection) -> bool:
        with self._database() as db:
            found = current_credential(db, self._kind)
        return found is not None and connection.credential == (
            found.id,
            found.status,
            found.sealed_api_key,
        )

    def _work(self, connection: _Connection, done: threading.Event) -> None:
        try:
            self._hear_messages(connection, done)
            return
        except BinanceProblem as problem:
            logger.warning("No messages from Binance. %s", problem)
            self._show(str(problem))
            pause = self._pause
            if isinstance(problem, SlowDown):
                pause = timedelta(seconds=max(problem.seconds, 60))
            elif not isinstance(problem, Unreachable):
                pause = PAUSE_AFTER_NO
            self._pause = min(self._pause * 2, LONGEST_PAUSE)
        self._compare_balances(connection, self._now() + pause, done)

    def _hear_messages(self, connection: _Connection, done: threading.Event) -> None:
        at = connection.binance.time()
        with self._listen(self._kind, connection.key, at) as hear:
            logger.info("Listening to Binance's messages")
            self._show(None)
            # Something may have happened while nobody listened.
            self._note_news(connection)
            while not done.is_set() and self._still_the_same(connection):
                if hear(LOOK_EVERY):
                    self._pause = FIRST_PAUSE
                    self._note_news(connection)
                self._ask_for_sync(connection)
                self._show(None)

    def _compare_balances(
        self, connection: _Connection, until: datetime, done: threading.Event
    ) -> None:
        while self._now() < until and self._still_the_same(connection):
            if self._now() >= self._compare_at:
                self._compare_at = self._now() + COMPARE_EVERY
                self._look_for_change(connection)
            self._ask_for_sync(connection)
            self._show(self._shown[1])
            if done.wait(LOOK_EVERY):
                return

    def _look_for_change(self, connection: _Connection) -> None:
        try:
            account = connection.binance.get(endpoints.ACCOUNT, omitZeroBalances="true")
        except BinanceProblem as problem:
            logger.warning("Your balances could not be compared. %s", problem)
            return
        balances = account.get("balances") if isinstance(account, dict) else None
        if balances != self._balances:
            self._balances = balances
            self._note_news(connection)

    def _note_news(self, connection: _Connection) -> None:
        """The trading engine looks for this time every second."""
        now = self._now()
        with self._database.begin() as db:
            db.execute(
                update(ExchangeAccount)
                .where(ExchangeAccount.id == connection.account_id)
                .values(event_at=now)
            )
        self._sync_at = self._sync_at or now + SYNC_AFTER

    def _ask_for_sync(self, connection: _Connection) -> None:
        now = self._now()
        if self._sync_at is None or now < self._sync_at:
            return
        with self._database.begin() as db:
            last = last_run(db, connection.account_id)
            if last is not None and last.status == "running":
                # It may have passed this kind of record already, so another one comes after it.
                return
            request_sync(db, now, connection.account_id, "event")
        self._sync_at = None

    def _show(self, problem: str | None) -> None:
        now, (since, shown) = self._now(), self._shown
        if problem == shown and now < self._show_at:
            return
        if (problem is None) != (shown is None):
            since = now
        self._shown, self._show_at = (since, problem), now + SHOW_EVERY
        show_that_it_runs(self._database, NAME, since, now, problem)
