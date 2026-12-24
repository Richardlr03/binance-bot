"""The sync program, which is the only part of the app that contacts Binance.

It runs next to the web API and takes its work from the database: a key to check, a sync that you
asked for, or the next one on the schedule. After that it works out the figures again. A second
thread keeps the current prices fresh.
"""

import logging
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta

import httpx2
from sqlalchemy import Engine, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import OperationalError

from app.binance.client import new_http
from app.binance.errors import BinanceProblem
from app.binance.limits import Pacer
from app.core.clock import utc_now
from app.core.db import make_database
from app.core.settings import WorkerSettings
from app.portfolio import figures
from app.portfolio.checks import KeyChecker
from app.portfolio.connection import current_account, current_credential, request_sync
from app.portfolio.models import BinanceCredential, Program, SyncJob, SyncRun
from app.portfolio.refresh import Refresher
from app.portfolio.report import last_run, next_sync
from app.portfolio.sync import MISTAKE, Run, RunStopped, carry_out

logger = logging.getLogger(__name__)

NAME = "sync"
# PostgreSQL hands out this lock once, so there are never two sync programs at work.
LOCK = 7_146_302_118
SEEN_EVERY = 10
LOOK_EVERY = 1
PRICES_EVERY = 10
# After a new key could not be checked.
RETRY_CHECK = timedelta(seconds=30)
# After the figures could not be worked out, because of Binance or because of this app.
RETRY_FIGURES = timedelta(minutes=1)
RETRY_AFTER_MISTAKE = timedelta(minutes=10)
MISTAKE_IN_FIGURES = (
    "This app made a mistake while working out your figures. The details are in its log."
)


class AlreadyRunning(Exception):
    """Another sync program is at work. The message says so."""


class Worker:
    def __init__(
        self,
        settings: WorkerSettings,
        engine: Engine,
        *,
        http: httpx2.Client | None = None,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self._kind = settings.binance_account
        self._engine = engine
        self._database = make_database(engine)
        self._now = now
        self._sync_every = settings.sync_every
        self._stopping = threading.Event()
        # Set when the current work must end: you disconnected, or the program stops.
        self._interrupted = threading.Event()
        self._check_again_at: datetime | None = None
        self._figures_again_at: datetime | None = None
        http, pacer = http or new_http(), Pacer(time.monotonic, self._wait)
        self._checker = KeyChecker(
            self._kind, self._database, settings.sealing_private_key, http, pacer, now
        )
        self._refresher = Refresher(self._kind, self._database, http, pacer, now)

    def run(self) -> None:
        """Works until `stop` is called. A database that is away for a moment does not end it."""
        while not self._stopping.is_set():
            try:
                with self._only_one():
                    self._work()
            except OperationalError:
                logger.warning("The database cannot be reached. Trying again in a moment.")
                self._stopping.wait(5)

    def stop(self) -> None:
        """A sync that is running goes on from where it was the next time."""
        self._stopping.set()
        self._interrupted.set()

    def _wait(self, seconds: float) -> None:
        if self._interrupted.wait(seconds):
            raise RunStopped

    @contextmanager
    def _only_one(self) -> Iterator[None]:
        with self._engine.connect() as connection:
            if not connection.scalar(select(func.pg_try_advisory_lock(LOCK))):
                raise AlreadyRunning("The sync program is already running.")
            connection.commit()
            # The lock belongs to the connection, so it must not go back to the pool.
            connection.detach()
            yield

    def _work(self) -> None:
        started_at = self._now()
        self._show_that_it_runs(started_at)
        done = threading.Event()
        helpers = [
            threading.Thread(target=self._keep_showing, args=(started_at, done), daemon=True),
            threading.Thread(target=self._keep_prices_fresh, args=(done,), daemon=True),
        ]
        for helper in helpers:
            helper.start()
        try:
            while not self._stopping.is_set():
                self.do_what_is_due()
                self.work_out_figures()
                self._stopping.wait(LOOK_EVERY)
        finally:
            done.set()
            self._interrupted.set()
            for helper in helpers:
                helper.join()

    def do_what_is_due(self) -> None:
        if not self._stopping.is_set():
            self._interrupted.clear()
        try:
            with self._database.begin() as db:
                credential = current_credential(db, self._kind)
                status = credential.status if credential else None
                account_id = credential.account_id if credential else None
            if status == "checking":
                self._check_new_key()
            elif status in {"connected", "failing"} and account_id is not None:
                run_id = self._next_run(account_id)
                if run_id is not None:
                    self._sync(run_id)
        except RunStopped:
            logger.info("The sync was stopped")

    def _check_new_key(self) -> None:
        now = self._now()
        if self._check_again_at is not None and now < self._check_again_at:
            return
        try:
            self._checker.check()
            self._check_again_at = None
            return
        except BinanceProblem as error:
            problem = str(error)
        except (RunStopped, OperationalError):
            raise
        except Exception:
            logger.exception("Checking the key failed")
            problem = MISTAKE
        self._check_again_at = self._now() + RETRY_CHECK
        with self._database.begin() as db:
            db.execute(
                update(BinanceCredential)
                .where(
                    BinanceCredential.account_kind == self._kind,
                    BinanceCredential.status == "checking",
                )
                .values(status_reason=f"{problem} Trying again in a moment.")
            )

    def _next_run(self, account_id: int) -> int | None:
        """A sync that you asked for or that was interrupted, or else the next on the schedule."""
        with self._database.begin() as db:
            last = last_run(db, account_id)
            if last is not None and last.status in {"waiting", "running"}:
                return last.id
            now = self._now()
            if last is None or last.finished_at is None or now >= next_sync(last, self._sync_every):
                request_sync(db, now, account_id, "scheduled")
        return None

    def _sync(self, run_id: int) -> None:
        try:
            connected = self._checker.check()
            if connected is None:
                with self._database.begin() as db:
                    credential = current_credential(db, self._kind)
                    reason = credential.status_reason if credential else None
                self._fail(run_id, reason or "The key was removed.")
                return
            run = Run(
                run_id,
                self._kind,
                connected.account_id,
                self._database,
                connected.binance,
                self._now,
            )
            carry_out(run, lambda: self._watch(run_id))
        except BinanceProblem as problem:
            self._fail(run_id, str(problem))
        except (RunStopped, OperationalError):
            raise
        except Exception:
            logger.exception("The sync failed")
            self._fail(run_id, MISTAKE)

    def _watch(self, run_id: int) -> None:
        """Ends the sync soon after you disconnect, also while it is waiting for its turn."""
        try:
            with self._database.begin() as db:
                status = db.scalar(select(SyncRun.status).where(SyncRun.id == run_id))
        except OperationalError:
            self._interrupted.set()
            raise
        if status != "running":
            self._interrupted.set()

    def _fail(self, run_id: int, reason: str) -> None:
        now = self._now()
        with self._database.begin() as db:
            failed = db.scalar(
                update(SyncRun)
                .where(SyncRun.id == run_id, SyncRun.status.in_(("waiting", "running")))
                .values(status="failed", finished_at=now, error=reason)
                .returning(SyncRun.id)
            )
            if failed is not None:
                db.execute(
                    update(SyncJob)
                    .where(SyncJob.run_id == run_id, SyncJob.status.in_(("waiting", "running")))
                    .values(status="stopped", finished_at=now)
                )

    def work_out_figures(self) -> None:
        """Only when something has changed. Also after you disconnected, for entries by hand."""
        if self._figures_again_at is not None and self._now() < self._figures_again_at:
            return
        with self._database() as db:
            account = current_account(db, self._kind)
        if account is None:
            return
        try:
            self._refresher.figures(account.id, self._let_others_go_first)
            self._figures_again_at = None
            return
        except RunStopped:
            return
        except BinanceProblem as error:
            problem, pause = str(error), RETRY_FIGURES
        except OperationalError:
            raise
        except Exception:
            logger.exception("Working out the figures failed")
            problem, pause = MISTAKE_IN_FIGURES, RETRY_AFTER_MISTAKE
        self._figures_again_at = self._now() + pause
        with self._database.begin() as db:
            figures.note_problem(db, account.id, problem)

    def _let_others_go_first(self) -> None:
        """Reading old prices can take minutes. A new key or a sync does not wait for that."""
        with self._database() as db:
            credential = current_credential(db, self._kind)
            if credential is None:
                return
            run = last_run(db, credential.account_id) if credential.account_id else None
            if credential.status == "checking" or (run is not None and run.status == "waiting"):
                raise RunStopped

    def refresh_prices(self) -> None:
        with self._database() as db:
            credential = current_credential(db, self._kind)
        if credential is None or credential.account_id is None:
            return
        try:
            self._refresher.prices(credential.account_id)
        except RunStopped:
            pass
        except BinanceProblem as problem:
            logger.warning("The current prices could not be read. %s", problem)

    def _keep_prices_fresh(self, done: threading.Event) -> None:
        while not done.wait(PRICES_EVERY):
            try:
                self.refresh_prices()
            except OperationalError:
                logger.warning("The database cannot be reached.")
            except Exception:
                logger.exception("Reading the current prices failed")

    def _show_that_it_runs(self, started_at: datetime) -> None:
        now = self._now()
        with self._database.begin() as db:
            statement = insert(Program).values(name=NAME, started_at=started_at, seen_at=now)
            db.execute(
                statement.on_conflict_do_update(
                    index_elements=["name"], set_={"started_at": started_at, "seen_at": now}
                )
            )

    def _keep_showing(self, started_at: datetime, done: threading.Event) -> None:
        while not done.wait(SEEN_EVERY):
            try:
                self._show_that_it_runs(started_at)
            except OperationalError:
                logger.warning("The database cannot be reached.")
