"""Keeps the current prices fresh. Part of the sync program.

Binance sends the last price of the pairs that matter by itself, about once a second. Every ten
seconds the app also asks for them in the usual way. That is the check: it brings what a message
left out, and the prices of coins that nobody trades at the moment. While no messages come, it asks
every two seconds instead. docs/decisions/0008-live-prices.md says why.
"""

import logging
import threading
from collections.abc import Callable, Collection, Mapping
from contextlib import AbstractContextManager
from datetime import datetime, timedelta
from decimal import Decimal

import httpx2
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from app.binance.client import Binance
from app.binance.errors import BinanceProblem, SlowDown, Unreachable
from app.binance.limits import Pacer
from app.binance.stream import NextPrice, prices_of
from app.core.db import Database
from app.core.settings import AccountKind
from app.portfolio.connection import current_credential
from app.portfolio.models import Balance
from app.portfolio.price_reader import PriceReader
from app.portfolio.prices import Markets, Route, open_markets, save_current, update_current, worth
from app.portfolio.sync import RunStopped

logger = logging.getLogger(__name__)

NO_TIME = timedelta(0)
LOOK_EVERY = 0.1
# How often to ask while Binance sends prices by itself, and while it does not.
CHECK_EVERY = timedelta(seconds=10)
ASK_EVERY = timedelta(seconds=2)
# Bitcoin is traded all the time. When not even its price comes, the connection is the reason.
HEARTBEAT = "BTCUSDT"
QUIET_AFTER = timedelta(seconds=5)
# Then a new connection is opened.
BROKEN_AFTER = timedelta(seconds=30)
# They all stand in one address, and Binance refuses one that is too long. It took one with 300.
MOST_PAIRS = 200
# Prices that come so close to each other are saved together.
TOGETHER = timedelta(seconds=0.2)
# After the connection ended. Doubles every time, up to a minute, until one has lasted that long.
FIRST_PAUSE = timedelta(seconds=1)
LONGEST_PAUSE = timedelta(minutes=1)

type Listen = Callable[[AccountKind, Collection[str]], AbstractContextManager[NextPrice]]


class LivePrices:
    """Asks in one thread and listens in another, so that a slow answer never holds up a message."""

    def __init__(
        self,
        kind: AccountKind,
        database: Database,
        http: httpx2.Client,
        pacer: Pacer,
        now: Callable[[], datetime],
        listen: Listen = prices_of,
    ) -> None:
        self._kind = kind
        self._database = database
        self._http = http
        self._pacer = pacer
        self._now = now
        self._listen = listen
        # Both threads use what follows, and save prices, only while they have this.
        self._lock = threading.Lock()
        # The way from each of your coins to USDT.
        self._routes: Mapping[str, Route] = {}
        # The last price of every pair on the way, whichever thread it came from.
        self._latest: dict[str, Decimal] = {}
        # Those that came by message since the last question. They are newer than its answer.
        self._heard: set[str] = set()
        self._heard_at: datetime | None = None
        # What to listen to. Empty when nothing needs a price.
        self._pairs: tuple[str, ...] = ()
        self._asked_at: datetime | None = None
        self._pause = FIRST_PAUSE
        # A problem that goes on is only logged once.
        self._cannot_ask = False
        self._cannot_listen = False

    # --- Asking ---

    def keep_asking(self, done: threading.Event) -> None:
        """Works until `done` is set."""
        while not done.is_set():
            pause = LOOK_EVERY
            try:
                if self._is_time_to_ask():
                    self.ask()
            except OperationalError:
                logger.warning("The database cannot be reached.")
            except Exception:
                logger.exception("Reading the current prices failed")
                pause = LONGEST_PAUSE.total_seconds()
            done.wait(pause)

    def _is_time_to_ask(self) -> bool:
        now, asked_at, heard_at = self._now(), self._asked_at, self._heard_at
        hears = heard_at is not None and now - heard_at < QUIET_AFTER
        every = CHECK_EVERY if hears or not self._pairs else ASK_EVERY
        # A negative time means that this computer's own clock was corrected.
        return asked_at is None or not NO_TIME <= now - asked_at < every

    def ask_soon(self) -> None:
        """After every sync, because you may have other coins now."""
        self._asked_at = None

    def ask(self) -> None:
        """Reads the prices of all coins that you have now."""
        self._asked_at = self._now()
        connected = self._what_you_have()
        markets, coins = connected or (Markets({}), ())
        routes = markets.best_routes(coins)
        pairs = sorted({leg.symbol for route in routes.values() for leg in route})
        with self._lock:
            self._routes = routes
            self._pairs = tuple(sorted({HEARTBEAT, *pairs[:MOST_PAIRS]})) if pairs else ()
            self._heard = set()
        if connected is None:
            return
        # It never repeats a question by itself, because it asks again soon in any case.
        binance = Binance(self._kind, self._http, self._pacer, self._now, retry_after=())
        try:
            found = PriceReader(binance, markets).latest(pairs)
        except RunStopped:
            # You disconnected, or the program ends.
            return
        except BinanceProblem as problem:
            if not self._cannot_ask:
                logger.warning("The current prices could not be read. %s", problem)
            self._cannot_ask = True
            return
        if self._cannot_ask:
            logger.info("The current prices can be read again")
        self._cannot_ask = False
        with self._lock:
            newer = {pair: self._latest[pair] for pair in self._heard}
            self._latest = found | newer
            prices = {coin: worth(route, self._latest) for coin, route in routes.items()}
            with self._database.begin() as db:
                save_current(db, self._kind, prices, self._now())

    def _what_you_have(self) -> tuple[Markets, Collection[str]] | None:
        with self._database() as db:
            credential = current_credential(db, self._kind)
            if credential is None or credential.account_id is None:
                return None
            mine = Balance.account_id == credential.account_id
            return open_markets(db), db.scalars(select(Balance.asset).where(mine)).all()

    # --- Listening ---

    def keep_listening(self, done: threading.Event) -> None:
        """Works until `done` is set."""
        while not done.is_set():
            pause = NO_TIME
            try:
                if pairs := self._pairs:
                    self._hear_prices(pairs, done)
            except BinanceProblem as problem:
                pause = self._pause_after(problem)
            except OperationalError:
                logger.warning("The database cannot be reached.")
                pause = FIRST_PAUSE
            except Exception:
                logger.exception("Listening to Binance's prices failed")
                pause = LONGEST_PAUSE
            done.wait(max(pause.total_seconds(), LOOK_EVERY))

    def _hear_prices(self, pairs: tuple[str, ...], done: threading.Event) -> None:
        """Until you have other coins, or the connection ends."""
        with self._listen(self._kind, pairs) as next_price:
            began = last = self._now()
            while not done.is_set() and self._pairs == pairs:
                found = self._next_prices(next_price)
                now = self._now()
                if found:
                    self._take(found, now)
                    last = now
                elif now - last > BROKEN_AFTER:
                    raise Unreachable("The connection is open, but no price comes.")
                if now - began > LONGEST_PAUSE:
                    self._pause = FIRST_PAUSE

    def _next_prices(self, next_price: NextPrice) -> dict[str, Decimal]:
        """Empty when none came for a moment."""
        first = next_price(LOOK_EVERY)
        if first is None:
            return {}
        found = dict([first])
        began = self._now()
        while NO_TIME <= self._now() - began < TOGETHER:
            another = next_price(LOOK_EVERY)
            if another is not None:
                found.update([another])
        return found

    def _take(self, found: Mapping[str, Decimal], now: datetime) -> None:
        if self._cannot_listen:
            logger.info("Binance sends prices again")
        self._cannot_listen = False
        with self._lock:
            self._heard_at = now
            self._heard |= found.keys()
            self._latest |= found
            changed = [
                coin
                for coin, route in self._routes.items()
                if any(leg.symbol in found for leg in route)
            ]
            prices = {coin: worth(self._routes[coin], self._latest) for coin in changed}
            # The other pair on its way was not heard of yet, so this waits for the answer.
            known = {coin: price for coin, price in prices.items() if price is not None}
            if known:
                with self._database.begin() as db:
                    update_current(db, self._kind, known, now)

    def _pause_after(self, problem: BinanceProblem) -> timedelta:
        if not self._cannot_listen:
            logger.warning("Binance sends no prices, so the app asks more often. %s", problem)
        self._cannot_listen = True
        # There is no need to wait until it has been quiet for a while.
        self._heard_at = None
        pause = self._pause
        self._pause = min(pause * 2, LONGEST_PAUSE)
        if isinstance(problem, SlowDown):
            return max(timedelta(seconds=problem.seconds), LONGEST_PAUSE)
        return pause
