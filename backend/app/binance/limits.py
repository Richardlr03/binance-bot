"""Keeps this app well below the number of requests that Binance allows.

Every request has a weight, and Binance limits the total weight per minute. The sync program spreads
its requests out evenly. The trading engine may use a part of its share at once, because a decision
needs prices that are fresh. Together they stay below the limit. Going over one repeatedly gets an
internet address banned, for up to three days.
"""

import threading
from collections.abc import Callable
from dataclasses import dataclass

from app.binance.endpoints import BudgetName
from app.binance.errors import SlowDown

BINANCE_ALLOWS: dict[BudgetName, int] = {"trading": 6_000, "wallet": 12_000, "account": 180_000}


@dataclass(frozen=True)
class Share:
    """What one program may use."""

    # Per minute, spread out evenly.
    steady: dict[BudgetName, int]
    # On top of that, how much may go at once after a quiet moment.
    at_once: int = 0
    # Goes quiet for a minute when this part of Binance's limit is used up, by whichever program.
    # The sync does so first, because orders are more urgent than history.
    steps_back_at: float = 0.8


THE_SYNC = Share({"trading": 3_000, "wallet": 6_000, "account": 135_000})
THE_ENGINE = Share({"trading": 2_000}, at_once=1_000, steps_back_at=0.95)

LONGEST_WAIT = 300.0


class Pacer:
    """Shared by everything in one program that asks Binance something. Safe to use from threads."""

    def __init__(
        self,
        monotonic: Callable[[], float],
        wait: Callable[[float], None],
        share: Share = THE_SYNC,
    ) -> None:
        """`wait` may raise an exception to stop the program."""
        self._monotonic = monotonic
        self._wait = wait
        self._share = share
        self._lock = threading.Lock()
        self._next_turn: dict[BudgetName, float] = {}
        self._paused_until = 0.0

    def wait_for_turn(self, budget: BudgetName, weight: int) -> None:
        with self._lock:
            now = self._monotonic()
            if self._paused_until - now > LONGEST_WAIT:
                raise SlowDown(self._paused_until - now)
            early = self._next_turn.get(budget, now) - self._head_start(budget)
            turn = max(now, early, self._paused_until)
            self._count(budget, turn, weight)
        # Also when there is nothing to wait for, so that the program can always be stopped here.
        self._wait(turn - now)

    def now_or_never(self, budget: BudgetName, weight: int) -> None:
        """For an order, whose price would be out of date after waiting."""
        with self._lock:
            now = self._monotonic()
            if self._paused_until > now:
                raise SlowDown(self._paused_until - now)
            self._count(budget, now, weight)

    def _head_start(self, budget: BudgetName) -> float:
        """How long before its turn a request may go."""
        return self._share.at_once * 60 / self._share.steady[budget]

    def _count(self, budget: BudgetName, turn: float, weight: int) -> None:
        begins = max(turn, self._next_turn.get(budget, turn))
        self._next_turn[budget] = begins + weight * 60 / self._share.steady[budget]

    def rest(self, seconds: float) -> None:
        self._wait(seconds)

    def pause(self, seconds: float) -> None:
        """Binance asked for quiet, so nothing is sent for a while."""
        with self._lock:
            self._paused_until = max(self._paused_until, self._monotonic() + seconds)

    def heard(self, budget: BudgetName, used: int) -> None:
        """Binance says how much was used this minute, also by other programs at this address."""
        if used > BINANCE_ALLOWS[budget] * self._share.steps_back_at:
            with self._lock:
                later = self._monotonic() + 60 + self._head_start(budget)
                self._next_turn[budget] = max(self._next_turn.get(budget, later), later)
