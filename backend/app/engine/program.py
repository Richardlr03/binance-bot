"""The trading engine as a program. It runs next to the web API and the sync program.

It works in rounds, about one every second. Each round begins with what is most urgent: orders
without a result, then buys without their stop-loss, then the comparison with Binance. Only after
that come new decisions. What to do next is always read from the database, so a restart changes
nothing.
"""

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

import httpx2
from nacl.exceptions import CryptoError
from pydantic import SecretStr
from sqlalchemy import Engine, select
from sqlalchemy.exc import OperationalError

from app.binance.client import Binance, new_http
from app.binance.errors import BinanceProblem, KeyRefused
from app.binance.limits import THE_ENGINE, Pacer
from app.core.clock import utc_now
from app.core.db import make_database
from app.core.programs import keep_showing, only_one, show_that_it_runs
from app.core.settings import WorkerSettings
from app.engine import state
from app.engine.catalog import Catalog, Strategies, due_runs
from app.engine.daily import strategy_days
from app.engine.decide import Decider
from app.engine.market import Market
from app.engine.models import Evaluation, RiskDecision
from app.execution.demo_orders import DemoOrders
from app.execution.protection import Protector
from app.execution.reconcile import Checked, Reconciler
from app.execution.sender import FillNow, Sender
from app.execution.tracker import OrderLost, Tracker, new_id
from app.portfolio.checks import open_key
from app.portfolio.connection import current_credential
from app.portfolio.models import BinanceCredential, ExchangeAccount
from app.risk.settings import current_limits
from app.strategies.process import Stopping, StrategyProcess

logger = logging.getLogger(__name__)

NAME = "engine"
LOCK = 7_146_302_119
LOOK_EVERY = 1.0
FILES_EVERY = timedelta(seconds=5)
CHECK_EVERY = timedelta(seconds=30)
CANDLES_EVERY = timedelta(days=1)
# After a problem. Doubles every time, up to half a minute.
FIRST_PAUSE = timedelta(seconds=1)
LONGEST_PAUSE = timedelta(seconds=30)
PAUSE_AFTER_MISTAKE = timedelta(minutes=1)
# In seconds. A request that takes longer counts as unanswered.
LONGEST_REQUEST = 10
# The pair of the order that Binance checks when you press Start. It is never placed.
TRIED_WITH = "BTCUSDT"

MISTAKE = "This app made a mistake. The details are in the log of the engine."
NOT_CONNECTED = "Binance is not connected."
ONLY_DEMO = "On this computer, the bot only trades in Demo Trading."
NO_LIMITS = "Set your limits on the Risk management page first."
MAY_NOT_TRADE = (
    "Your key may not trade, or Binance does not accept it any more. Make one in Demo Trading that "
    "may also trade, and enter it on the Settings page."
)
STRANGER = (
    "There is an order for {} on Binance that looks like the bot's, but this copy did not place "
    "it. Another copy may be running. Stop that one, or cancel the order on Binance, and then "
    "press Start again."
)


@dataclass(frozen=True)
class Desk:
    """Everything that belongs to one connected account and its key."""

    credential: tuple[int, int, bytes]
    account_id: int
    binance: Binance
    sender: Sender
    market: Market
    tracker: Tracker
    protector: Protector
    reconciler: Reconciler
    decider: Decider


class TradingEngine:
    def __init__(
        self,
        settings: WorkerSettings,
        engine: Engine,
        *,
        http: httpx2.Client | None = None,
        strategies: Strategies | None = None,
        now: Callable[[], datetime] = utc_now,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._kind = settings.binance_account
        self._private_key: SecretStr = settings.sealing_private_key
        self._engine = engine
        self._database = make_database(engine)
        self._now = now
        self._stopping = threading.Event()
        self._http = http or new_http(timeout=LONGEST_REQUEST)
        self._pacer = Pacer(monotonic, self._wait, THE_ENGINE)
        self._strategies = strategies or StrategyProcess(
            settings.strategies_folder, settings.strategy_time_limit, self._stopping
        )
        self._catalog = Catalog(self._database, self._strategies, now)
        self._files_again_at = self._candles_again_at = now()
        self._forget_everything()

    def _forget_everything(self) -> None:
        """What is left is in the database. The next round begins with a complete look."""
        self._desk: Desk | None = None
        self._checked: Checked | None = None
        self._tidied_up = False
        self._pause = FIRST_PAUSE
        self._again_at = self._now()

    # --- The program ---

    def run(self) -> None:
        """Works until `stop` is called. A database that is away for a moment does not end it."""
        try:
            while not self._stopping.is_set():
                try:
                    with only_one(self._engine, LOCK, NAME):
                        self._work()
                except OperationalError:
                    logger.warning("The database cannot be reached. Trying again in a moment.")
                    self._forget_everything()
                    self._stopping.wait(5)
        finally:
            self._strategies.close()

    def stop(self) -> None:
        """The bot itself keeps its state. It goes on when the program is started again."""
        self._stopping.set()

    def _wait(self, seconds: float) -> None:
        if self._stopping.wait(seconds):
            raise Stopping

    def _work(self) -> None:
        started_at = self._now()
        show_that_it_runs(self._database, NAME, started_at, started_at)
        done = threading.Event()
        heart = threading.Thread(
            target=keep_showing,
            args=(self._database, NAME, started_at, self._now, done),
            daemon=True,
        )
        heart.start()
        try:
            while not self._stopping.is_set():
                self.do_one_round()
                self._stopping.wait(LOOK_EVERY)
        except Stopping:
            logger.info("The engine was stopped")
        finally:
            done.set()
            heart.join()

    def do_one_round(self) -> None:
        try:
            if not self._tidied_up:
                self._end_interrupted_runs()
                self._tidied_up = True
            if self._now() >= self._files_again_at:
                self._files_again_at = self._now() + FILES_EVERY
                self._catalog.refresh()
            desk = self._connect()
            if desk is not None and self._now() >= self._again_at:
                self._tend(desk)
                self._pause = FIRST_PAUSE
        except (BinanceProblem, OrderLost) as problem:
            logger.warning("%s", problem)
            self._note_trouble(str(problem), self._pause)
            self._pause = min(self._pause * 2, LONGEST_PAUSE)
        except (Stopping, OperationalError):
            raise
        except Exception:
            logger.exception("The engine made a mistake")
            self._note_trouble(MISTAKE, PAUSE_AFTER_MISTAKE)

    def _note_trouble(self, trouble: str, pause: timedelta) -> None:
        """No new orders until the records were compared with Binance again."""
        self._checked = None
        self._again_at = self._now() + pause
        with self._database.begin() as db:
            state.note_trouble(db, self._now(), trouble)
            if state.read_state(db).status == "starting":
                state.stop(db, self._now(), state.ENGINE, trouble)

    # --- The connection ---

    def _connect(self) -> Desk | None:
        with self._database() as db:
            credential = current_credential(db, self._kind)
        usable = (
            credential is not None
            and credential.status in {"connected", "failing"}
            and credential.account_id is not None
        )
        if self._kind != "demo" or credential is None or not usable:
            self._desk = self._checked = None
            self._cannot_trade(ONLY_DEMO if self._kind != "demo" else NOT_CONNECTED)
            return None
        same = credential.id, credential.account_id, credential.sealed_api_key
        if self._desk is None or self._desk.credential != same:
            self._forget_everything()
            self._desk = self._open(credential)
            if self._desk is None:
                self._cannot_trade(MAY_NOT_TRADE)
        return self._desk

    def _cannot_trade(self, why: str) -> None:
        with self._database() as db:
            bot = state.read_state(db)
        if bot.status in ("starting", "running") or bot.trouble is not None:
            with self._database.begin() as db:
                state.stop(db, self._now(), state.ENGINE, why)
                state.note_trouble(db, self._now(), None)

    def _open(self, credential: BinanceCredential) -> Desk | None:
        try:
            key = open_key(self._private_key, credential)
        except CryptoError:
            return None
        account_id, database, now = credential.account_id, self._database, self._now
        assert account_id is not None  # noqa: S101
        assert credential.sealed_api_key is not None  # noqa: S101
        with database() as db:
            user_id = db.get_one(ExchangeAccount, account_id).exchange_user_id
        # It never repeats a question by itself: the next round does, after a look at the records.
        binance = Binance("demo", self._http, self._pacer, now, key, retry_after=())
        sender = DemoOrders(self._http, self._pacer, key, binance.time)
        market = Market("demo", database, binance, now, self._wait)
        tracker = Tracker(database, account_id, binance, sender, market, now)
        protector = Protector(database, account_id, tracker, market, now)
        reconciler = Reconciler(
            database, account_id, user_id, binance, market, tracker, protector, now
        )
        return Desk(
            (credential.id, account_id, credential.sealed_api_key),
            account_id,
            binance,
            sender,
            market,
            tracker,
            protector,
            reconciler,
            Decider(
                database,
                account_id,
                market,
                tracker,
                protector,
                reconciler,
                sender,
                self._strategies,
                now,
            ),
        )

    # --- One round ---

    def _tend(self, desk: Desk) -> None:
        if desk.tracker.unsettled():
            if desk.tracker.settle_all():
                # Your account is different now, so it is looked at again below.
                self._checked = None
            desk.protector.place_missing()
        desk.protector.sell_refused(self._checked.short if self._checked else ())
        if self._must_check(desk):
            self._check(desk)
        with self._database() as db:
            status = state.read_state(db).status
        if status == "starting":
            self._start(desk)
        elif status == "running":
            self._carry_out_runs(desk)
        if self._now() >= self._candles_again_at:
            desk.market.forget_old_candles()
            self._candles_again_at = self._now() + CANDLES_EVERY

    def _must_check(self, desk: Desk) -> bool:
        if self._checked is None:
            return True
        last = self._checked.view.at
        with self._database() as db:
            event_at = db.get_one(ExchangeAccount, desk.account_id).event_at
        return self._now() - last >= CHECK_EVERY or (event_at is not None and event_at > last)

    def _check(self, desk: Desk) -> Checked:
        checked = self._checked = desk.reconciler.check()
        now = self._now()
        with self._database.begin() as db:
            if checked.stranger is not None:
                state.stop(db, now, state.ENGINE, STRANGER.format(checked.stranger))
            state.note_trouble(db, now, None)
        self._update_results(desk, checked)
        return checked

    def _update_results(self, desk: Desk, checked: Checked) -> None:
        try:
            self._save_strategy_days(desk, checked)
        except BinanceProblem as problem:
            # Nothing depends on them, so trading goes on. The next check tries again.
            logger.warning("The results of the strategies are not up to date. %s", problem)

    def _save_strategy_days(self, desk: Desk, checked: Checked) -> None:
        today = checked.view.at.date()
        with self._database() as db:
            days = strategy_days(db, desk.account_id, today)
        if days is None:
            return
        prices = {}
        for left in days.open_at_end:
            if left.day == today:
                price = checked.view.prices[left.symbol].bid
            else:
                price = desk.market.price_at_end(left.symbol, left.day, today)
            prices[left.symbol, left.day] = price
        with self._database.begin() as db:
            days.save(db, prices)

    # --- Starting ---

    def _start(self, desk: Desk) -> None:
        now = self._now()
        with self._database() as db:
            pressed_at = state.read_state(db).changed_at
            limits = current_limits(db)
        why_not = None
        if now - pressed_at > state.START_WAITS:
            why_not = "The engine was not running when you pressed Start."
        elif limits is None:
            why_not = NO_LIMITS
        else:
            # Your account as it is now, not as it was half a minute ago.
            checked = self._check(desk)
            if checked.stranger is not None:
                return
            why_not = self._why_no_orders(desk)
        with self._database.begin() as db:
            if why_not is None:
                state.started(db, self._now())
            else:
                state.stop(db, self._now(), state.ENGINE, why_not)

    def _why_no_orders(self, desk: Desk) -> str | None:
        """Binance checks an order without placing it. That shows whether the key may trade."""
        rules = desk.market.fresh_rules(TRIED_WITH)
        price = desk.market.prices([TRIED_WITH])[TRIED_WITH].bid
        smallest = max(rules.smallest_quantity, 2 * rules.smallest_value / price)
        quantity = rules.round_down(smallest + rules.step)
        order = FillNow(new_id(), TRIED_WITH, "buy", quantity, rules.price_down(price))
        try:
            desk.sender.try_out(order)
        except KeyRefused:
            return MAY_NOT_TRADE
        except BinanceProblem as problem:
            return str(problem)
        return None

    # --- Runs ---

    def _carry_out_runs(self, desk: Desk) -> None:
        while self._checked is not None and not self._stopping.is_set():
            with self._database() as db:
                bot = state.read_state(db)
                if bot.status != "running" or bot.started_at is None:
                    return
                runs = due_runs(db, desk.binance.time(), bot.started_at)
            if not runs:
                return
            before = self._checked
            self._checked = desk.decider.carry_out(runs[0], before)
            if self._checked is not before:
                # Your account was looked at again, most likely because of an order.
                self._update_results(desk, self._checked)
            if desk.tracker.unsettled() or self._must_check(desk):
                # That is more urgent than the next run, so it comes first in the next round.
                return

    def _end_interrupted_runs(self) -> None:
        """Runs that a crash or a restart cut off. Their orders are followed in any case."""
        with self._database.begin() as db:
            for row in db.scalars(select(Evaluation).where(Evaluation.finished_at.is_(None))):
                decided = select(RiskDecision.id).where(RiskDecision.evaluation_id == row.id)
                row.finished_at = self._now()
                if db.scalar(decided) is None:
                    row.error = "The engine stopped during this run."
