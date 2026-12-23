"""Keeps this app well below the number of requests that Binance allows.

Every request has a weight, and Binance limits the total weight per minute. This app spreads its
requests out evenly and leaves a good part of each limit unused. Going over a limit repeatedly gets
an internet address banned, for up to three days.
"""

import threading
from collections.abc import Callable

from app.binance.endpoints import BudgetName
from app.binance.errors import SlowDown

BINANCE_ALLOWS: dict[BudgetName, int] = {"trading": 6_000, "wallet": 12_000, "account": 180_000}
# Per minute. Half of "trading" stays free for other programs, such as the trading engine later on.
THIS_APP_USES: dict[BudgetName, int] = {"trading": 3_000, "wallet": 6_000, "account": 135_000}

NEARLY_USED_UP = 0.8
LONGEST_WAIT = 300.0


class Pacer:
    """Shared by everything that asks Binance something. Safe to use from several threads."""

    def __init__(self, monotonic: Callable[[], float], wait: Callable[[float], None]) -> None:
        """`wait` may raise an exception to stop the program."""
        self._monotonic = monotonic
        self._wait = wait
        self._lock = threading.Lock()
        self._next_turn: dict[BudgetName, float] = {}
        self._paused_until = 0.0

    def wait_for_turn(self, budget: BudgetName, weight: int) -> None:
        with self._lock:
            now = self._monotonic()
            if self._paused_until - now > LONGEST_WAIT:
                raise SlowDown(self._paused_until - now)
            turn = max(now, self._next_turn.get(budget, now), self._paused_until)
            self._next_turn[budget] = turn + weight * 60 / THIS_APP_USES[budget]
        # Also when there is nothing to wait for, so that the program can always be stopped here.
        self._wait(turn - now)

    def rest(self, seconds: float) -> None:
        self._wait(seconds)

    def pause(self, seconds: float) -> None:
        """Binance asked for quiet, so nothing is sent for a while."""
        with self._lock:
            self._paused_until = max(self._paused_until, self._monotonic() + seconds)

    def heard(self, budget: BudgetName, used: int) -> None:
        """Binance says how much was used this minute, also by other programs at this address."""
        if used > BINANCE_ALLOWS[budget] * NEARLY_USED_UP:
            with self._lock:
                later = self._monotonic() + 60
                self._next_turn[budget] = max(self._next_turn.get(budget, later), later)
