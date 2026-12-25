"""You and your bot, for tests: an account at the test exchange and strategies that follow a script.

Everything else is the real thing: the engine, its checks, its records and the way it sends orders.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.core.db import Database
from app.core.models import AuditEntry
from app.core.programs import show_that_it_runs
from app.core.settings import WorkerSettings
from app.engine import manage, state
from app.engine.catalog import Strategies
from app.engine.models import (
    BotState,
    Buy,
    BuyClose,
    DailyRisk,
    Evaluation,
    OrderRecord,
    RiskDecision,
    StrategyDay,
    StrategyRecord,
)
from app.engine.program import TradingEngine
from app.engine.view import Overview, from_saved
from app.risk.limits import Limits
from app.risk.settings import save_limits
from app.strategies.files import Sources
from app.strategies.interface import DataNeeded, Signal, Snapshot
from app.strategies.process import FoundFile, StrategyProblem
from app.strategies.wire import Answer
from exchange import Exchange
from owner import Clock, Owner
from stand_in import Customer, Row

type Step = Signal | Exception | Callable[[Snapshot], Signal]
HOUR = timedelta(hours=1)
NOTHING = Signal.hold("nothing to do")

# Wide enough that they never decide anything, unless a test changes one.
WIDE = Limits(
    allocation_per_trade=Decimal("0.1"),
    max_per_coin=Decimal(1),
    max_exposure=Decimal(1),
    risk_per_trade=Decimal(1),
    min_cash_reserve=Decimal(0),
    max_open_positions=10,
    max_daily_loss=Decimal(1),
    max_slippage=Decimal("0.01"),
)


class Scripted:
    """Takes the place of the process that runs your strategies. Without a next step it holds."""

    def __init__(self) -> None:
        self.files = {"scripted": b"first version"}
        self.steps: dict[tuple[str, str], list[Step]] = {}
        self.seen: list[tuple[str, Snapshot]] = []
        self.needed = DataNeeded()
        self.memory: dict[str, Any] = {}

    def next(self, step: Step, symbol: str = "BTCUSDT", name: str = "A") -> None:
        self.steps.setdefault((name, symbol), []).append(step)

    def sources(self) -> Sources:
        return Sources(dict(self.files), {}, {})

    def describe(self, name: str, code_hash: str) -> FoundFile:
        fields = [{"name": "name", "label": "Name", "kind": "text"}]
        return FoundFile(name, code_hash, "Follows a script", fields)

    def needs(self, name: str, code_hash: str, params: dict[str, Any]) -> DataNeeded:
        if self.sources().code_hash(name) != code_hash:
            raise StrategyProblem("The file has changed.")
        return self.needed

    def evaluate(
        self,
        name: str,
        code_hash: str,
        params: dict[str, Any],
        snapshot: Snapshot,
        memory: dict[str, Any],
    ) -> Answer:
        self.seen.append((params["name"], snapshot))
        steps = self.steps.get((params["name"], snapshot.symbol))
        step = steps.pop(0) if steps else NOTHING
        if isinstance(step, Exception):
            raise step
        signal = step if isinstance(step, Signal) else step(snapshot)
        return Answer(signal, {"runs": memory.get("runs", 0) + 1})

    def close(self) -> None:
        pass


class QuickEngine(TradingEngine):
    """The real engine on the test's clock. Waiting takes no time, but moves that clock."""

    def __init__(
        self,
        settings: WorkerSettings,
        engine: Engine,
        exchange: Exchange,
        strategies: Strategies,
        clock: Clock,
    ) -> None:
        self._clock = clock
        started_at = clock.now
        super().__init__(
            settings,
            engine,
            http=exchange.http,
            strategies=strategies,
            now=lambda: clock.now,
            monotonic=lambda: (clock.now - started_at).total_seconds(),
        )

    def _wait(self, seconds: float) -> None:
        super()._wait(0)
        self._clock.advance(seconds=max(seconds, 0))


@dataclass
class Bot:
    owner: Owner
    exchange: Exchange
    me: Customer
    clock: Clock
    scripted: Scripted
    settings: WorkerSettings
    engine: Engine
    program: QuickEngine
    limits: Limits = WIDE
    strategies: dict[str, int] = field(default_factory=dict)

    @property
    def database(self) -> Database:
        return self.owner.database

    # --- What you do ---

    def set_limits(self, **changes: Any) -> None:
        self.limits = replace(self.limits, **changes)
        with self.database.begin() as db:
            save_limits(db, self.clock.now, "tester", self.limits)

    def entered(self, name: str, **changes: Any) -> manage.Entered:
        """A form that is filled in correctly."""
        values: dict[str, Any] = {
            "name": name,
            "parameters": {"name": name},
            "run_every": "1h",
            "pairs": ["BTCUSDT"],
            "code_hash": self.scripted.sources().code_hash("scripted"),
        }
        return manage.Entered(**values | changes)

    def add_strategy(self, name: str = "A", **changes: Any) -> int:
        """Switched on. It follows what `scripted` has for this name."""
        now = self.clock.now
        with self.database.begin() as db:
            entered = self.entered(name, **changes)
            strategy = manage.create(db, now, "tester", "scripted", entered)
            manage.activate(db, now, "tester", strategy.id)
            self.strategies[name] = strategy.id
        return self.strategies[name]

    def press_start(self) -> None:
        with self.database.begin() as db:
            state.ask_to_start(db, self.clock.now, "tester")

    def start(self) -> None:
        self.press_start()
        self.round()
        found = self.state()
        assert found.status == "running", (found.reason, found.trouble)

    def stop(self) -> None:
        with self.database.begin() as db:
            assert state.stop(db, self.clock.now, "tester", "You stopped it.")

    # --- What the engine does ---

    def round(self, **later: float) -> None:
        self.clock.advance(**later)
        self.program.do_one_round()

    def show_that_it_runs(self) -> None:
        """What a thread of the engine does every few seconds."""
        show_that_it_runs(self.database, state.ENGINE, self.clock.now, self.clock.now)

    def rounds(self, count: int) -> None:
        for _ in range(count):
            self.round(seconds=1)

    def restart(self, strategies: Strategies | None = None) -> None:
        """A new program, which only knows what is in the database."""
        self.program = QuickEngine(
            self.settings, self.engine, self.exchange, strategies or self.scripted, self.clock
        )

    def until(self, moment: datetime) -> None:
        self.clock.now = moment

    def next_run(self) -> datetime:
        """The next full hour on Binance's clock, which is two seconds ahead. And a second more."""
        now = self.exchange.now()
        full = now.replace(minute=0, second=0, microsecond=0) + HOUR
        return full + (self.clock.now - now) + timedelta(seconds=3)

    def run(self, step: Step, symbol: str = "BTCUSDT", name: str = "A") -> Evaluation:
        """Lets one strategy do this at the next full hour. Returns the run as it was recorded."""
        self.scripted.next(step, symbol, name)
        self.until(self.next_run())
        self.round()
        return self.last_run(symbol, name)

    # --- What is in the records ---

    def all(self, table: type[Any], **conditions: Any) -> list[Any]:
        with self.database() as db:
            key = table.__table__.primary_key.columns
            return list(db.scalars(select(table).filter_by(**conditions).order_by(*key)))

    def last_run(self, symbol: str = "BTCUSDT", name: str = "A") -> Evaluation:
        found: list[Evaluation] = self.all(
            Evaluation, symbol=symbol, strategy_id=self.strategies[name]
        )
        assert found, "it did not run"
        return found[-1]

    def decision(self, run: Evaluation | None = None) -> RiskDecision:
        run = run or self.all(Evaluation)[-1]
        [found] = self.all(RiskDecision, evaluation_id=run.id)
        assert isinstance(found, RiskDecision)
        return found

    def state(self) -> BotState:
        with self.database() as db:
            return state.read_state(db)

    def account(self) -> Overview:
        """As the engine saw it last."""
        saved = self.state().account
        assert saved is not None
        return from_saved(saved)

    def orders(self, purpose: str | None = None) -> list[OrderRecord]:
        found: list[OrderRecord] = self.all(OrderRecord)
        return [order for order in found if purpose in (None, order.purpose)]

    def buys(self, *, still_open: bool | None = None) -> list[Buy]:
        found: list[Buy] = self.all(Buy)
        return [b for b in found if still_open in (None, b.closed_at is None)]

    def closes(self) -> list[BuyClose]:
        return self.all(BuyClose)

    def today(self) -> DailyRisk:
        found: DailyRisk = self.all(DailyRisk)[-1]
        return found

    def strategy_days(self) -> list[StrategyDay]:
        return self.all(StrategyDay)

    def strategy(self, name: str = "A") -> StrategyRecord:
        [found] = self.all(StrategyRecord, id=self.strategies[name])
        assert isinstance(found, StrategyRecord)
        return found

    def log(self, event: str | None = None) -> list[AuditEntry]:
        found: list[AuditEntry] = self.all(AuditEntry)
        return [entry for entry in found if event in (None, entry.event)]

    def change(self, what: Callable[[Session], Any]) -> None:
        with self.database.begin() as db:
            what(db)

    # --- What is on the exchange ---

    def placed(self, *kinds: str) -> list[Row]:
        """The bot's orders that wait there."""
        return [
            row
            for rows in self.me.orders.values()
            for row in rows
            if row["status"] in {"NEW", "PARTIALLY_FILLED"}
            and row["clientOrderId"].startswith("bnbot-")
            and (not kinds or row["type"] in kinds)
        ]

    def sent(self) -> list[tuple[str, dict[str, str]]]:
        """Every request that could change something, without those that only try an order out."""
        return [
            (path, params)
            for path, params in self.exchange.asked
            if " " in path and not path.endswith("/test")
        ]

    def assert_books_agree(self, coins: Sequence[str] = ("BTC",)) -> None:
        """The records of the bot and the exchange say the same."""
        for coin in coins:
            symbol = f"{coin}USDT"
            left = sum((b.remaining for b in self.buys(still_open=True) if b.symbol == symbol), 0)
            assert left <= self.me.total(coin), coin
            there = {row["clientOrderId"]: row for row in self.me.orders[symbol]}
            for order in self.all(OrderRecord, symbol=symbol):
                if order.client_order_id not in there:
                    assert order.status in {"rejected", "never placed"}, order.status
                    continue
                row = there[order.client_order_id]
                assert order.executed_quantity == Decimal(row["executedQty"])
                assert order.executed_usdt == Decimal(row["cummulativeQuoteQty"])
