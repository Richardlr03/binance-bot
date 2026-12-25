"""One run of a strategy, from its question to the orders. Everything on the way is saved.

The strategy only says what it wants. Whether that is possible, and how much, is worked out here,
for each of its signals on its own: one signal is one decision and at most one order.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.binance.errors import BinanceProblem, RequestRefused
from app.core import audit
from app.core.db import Database
from app.engine.catalog import Run, Strategies
from app.engine.market import Market, NoData
from app.engine.models import (
    UNSETTLED,
    BotState,
    Evaluation,
    OrderRecord,
    Position,
    RiskDecision,
    Side,
    SignalRecord,
    StrategyMemory,
    StrategyPair,
    StrategyRecord,
    StrategyVersion,
)
from app.engine.state import ENGINE
from app.engine.view import PairNow
from app.execution.protection import Protector, usdt_now
from app.execution.reconcile import Checked, Reconciler
from app.execution.sender import NewOrder, Sender, StopLoss, TakeProfit
from app.execution.tracker import Tracker, new_id, save_new
from app.risk.limits import Limits
from app.risk.rules import QUOTE, PairRules
from app.risk.settings import SavedLimits, current_limits
from app.risk.sizing import (
    OLDEST_PRICE,
    Account,
    Budget,
    Check,
    Decision,
    Left,
    Quote,
    refused,
    size_close,
    size_long,
    size_short,
    to_buy_back,
)
from app.strategies.interface import (
    Candle,
    OpenPosition,
    PositionSide,
    Price,
    Signal,
    SignalKind,
    Snapshot,
)
from app.strategies.process import StrategyProblem

ZERO = Decimal(0)
_OPENS: Mapping[SignalKind, PositionSide] = {"open long": "long", "open short": "short"}


@dataclass(frozen=True)
class _Started:
    """A run that has begun, and the row that it fills in."""

    run: Run
    evaluation_id: int
    limits: SavedLimits
    # Yours, with whatever the strategy has set tighter for itself.
    tightened: Limits


@dataclass(frozen=True)
class _Wanted:
    """One signal, and the row that it was saved in."""

    id: int
    signal: Signal
    # Of the position that it opens or closes. Only one that is gone already has none.
    side: PositionSide | None

    @property
    def order_side(self) -> Side:
        return "buy" if (self.side == "long") == self.opens else "sell"

    @property
    def opens(self) -> bool:
        return self.signal.kind != "close"


class Decider:
    def __init__(
        self,
        database: Database,
        account_id: int,
        market: Market,
        tracker: Tracker,
        protector: Protector,
        reconciler: Reconciler,
        sender: Sender,
        strategies: Strategies,
        now: Callable[[], datetime],
    ) -> None:
        self._database = database
        self._account_id = account_id
        self._market = market
        self._tracker = tracker
        self._protector = protector
        self._reconciler = reconciler
        self._sender = sender
        self._strategies = strategies
        self._now = now

    def carry_out(self, run: Run, checked: Checked) -> Checked:
        """`checked` is from a moment ago. Returns the last look at your account."""
        started = self._begin(run)
        if started is None:
            return checked
        try:
            for wanted in self._ask_strategy(started, checked):
                if wanted.opens:
                    checked = self._open(started, wanted)
                else:
                    checked = self._close(started, wanted)
        except (StrategyProblem, NoData) as problem:
            self._note_failure(started, str(problem))
        except BinanceProblem as problem:
            self._note_failure(started, str(problem))
            raise
        return checked

    def _begin(self, run: Run) -> _Started | None:
        """The database accepts every moment only once, for each strategy and pair."""
        now = self._now()
        with self._database.begin() as db:
            limits = current_limits(db)
            if limits is None:
                return None
            evaluation_id = db.scalar(
                insert(Evaluation)
                .values(
                    account_id=self._account_id,
                    strategy_id=run.strategy_id,
                    version_id=run.version_id,
                    symbol=run.symbol,
                    scheduled_at=run.scheduled_at,
                    started_at=now,
                )
                .on_conflict_do_nothing()
                .returning(Evaluation.id)
            )
            if evaluation_id is None:
                return None
            db.scalars(select(BotState)).one().last_run_at = now
        return _Started(run, evaluation_id, limits, limits.limits.tightened(run.risk_limits))

    # --- Asking the strategy ---

    def _ask_strategy(self, started: _Started, checked: Checked) -> list[_Wanted]:
        """What it wants to be done, in this order. Nothing when it only wants to hold."""
        run = started.run
        needed = self._strategies.needs(run.file, run.code_hash, run.parameters)
        candles: tuple[Candle, ...] = ()
        if needed.candles is not None:
            candles = self._market.candles(run.symbol, needed.candles, needed.count)
        last = self._market.last_prices([run.symbol])[run.symbol]
        best = self._market.prices([run.symbol])[run.symbol]
        age = (self._now() - best.at).total_seconds()
        if not 0 <= age <= OLDEST_PRICE:
            raise NoData(f"The price is {age:.0f} seconds old, so nothing was decided with it.")
        with self._database() as db:
            positions = _open_positions(db, self._account_id, run)
            used = _budget_used(db, self._account_id, run.strategy_id, checked)
            kept = db.get(StrategyMemory, (self._account_id, run.strategy_id, run.symbol))
        spendable = checked.overview.free - started.tightened.min_cash_reserve
        if run.budget is not None:
            spendable = min(spendable, run.budget - used)
        snapshot = Snapshot(
            symbol=run.symbol,
            time=run.scheduled_at,
            candles=candles,
            price=Price(best.bid, best.ask, last, age),
            open_positions=tuple(_as_shown(position) for position in positions),
            cash_available=max(spendable, ZERO),
            coins_available=coins_for_a_short(checked, run.symbol, started.tightened),
        )
        try:
            answer = self._strategies.evaluate(
                run.file, run.code_hash, run.parameters, snapshot, kept.state if kept else {}
            )
        except StrategyProblem:
            with self._database.begin() as db:
                # It helps to find the mistake.
                db.get_one(Evaluation, started.evaluation_id).market = _shown(snapshot)
            raise
        return self._save_answer(started, snapshot, answer.signals, answer.memory)

    def _save_answer(
        self,
        started: _Started,
        snapshot: Snapshot,
        signals: Sequence[Signal],
        memory: dict[str, Any],
    ) -> list[_Wanted]:
        run, now = started.run, self._now()
        sides: dict[int | None, PositionSide] = {
            position.id: position.side for position in snapshot.open_positions
        }
        with self._database.begin() as db:
            evaluation = db.get_one(Evaluation, started.evaluation_id, with_for_update=True)
            evaluation.market = _shown(snapshot)
            rows = [
                SignalRecord(
                    evaluation_id=evaluation.id,
                    number=number,
                    kind=signal.kind,
                    reason=signal.reason,
                    request=_requested(signal),
                    indicators=dict(signal.indicators),
                )
                for number, signal in enumerate(signals, start=1)
            ]
            db.add_all(rows)
            db.flush()
            wanted = [
                _Wanted(row.id, signal, _OPENS.get(signal.kind) or sides.get(signal.position))
                for row, signal in zip(rows, signals, strict=True)
                if signal.kind != "hold"
            ]
            if not wanted:
                evaluation.finished_at = now
            statement = insert(StrategyMemory).values(
                account_id=self._account_id,
                strategy_id=run.strategy_id,
                symbol=run.symbol,
                state=memory,
                updated_at=now,
            )
            db.execute(
                statement.on_conflict_do_update(
                    index_elements=["account_id", "strategy_id", "symbol"],
                    set_={"state": memory, "updated_at": now},
                )
            )
            return wanted

    def _note_failure(self, started: _Started, why: str) -> None:
        """What is left of the run is not carried out."""
        run, now = started.run, self._now()
        with self._database.begin() as db:
            row = db.get_one(Evaluation, started.evaluation_id, with_for_update=True)
            if row.finished_at is not None:
                # Everything was decided, and what went wrong with an order is noted there.
                return
            row.error, row.finished_at = why, now
            before = db.scalar(
                select(Evaluation.error)
                .where(
                    Evaluation.strategy_id == run.strategy_id,
                    Evaluation.symbol == run.symbol,
                    Evaluation.id < row.id,
                )
                .order_by(Evaluation.id.desc())
                .limit(1)
            )
            if why == before:
                # It is in the run history every time, but one entry in the log is enough.
                return
            audit.record(
                db,
                now,
                actor=ENGINE,
                category="strategy",
                event="Strategy run failed",
                severity="warning",
                related_ids={"evaluation": row.id, "strategy": run.strategy_id},
                details={"strategy": run.name, "pair": run.symbol, "reason": why},
            )

    # --- Opening ---

    def _open(self, started: _Started, wanted: _Wanted) -> Checked:
        run, limits, signal = started.run, started.tightened, wanted.signal
        checked = self._reconciler.check(run.symbol)
        rules = self._market.fresh_rules(run.symbol)
        fee = self._market.fee(run.symbol)
        account = self._account(checked, run.symbol, limits)
        with self._database() as db:
            used = _budget_used(db, self._account_id, run.strategy_id, checked)
        budget = Budget(run.budget, used) if run.budget is not None else None
        quote = self._quote(run.symbol)
        size = size_long if wanted.side == "long" else size_short
        decision = size(
            limits, rules, quote, account, fee, budget, signal.stop_loss, signal.take_profit
        )
        if run.symbol in checked.missing:
            decision = _coins_are_missing(decision)
        if decision.approved:
            decision = self._try_exits(run, wanted.side, rules, fee, decision)
        order = self._save(started, wanted, decision)
        if order is None:
            return checked
        self._tracker.send([order])
        # At once, before anything else.
        self._protector.place_missing()
        return self._reconciler.check(run.symbol)

    def _account(self, checked: Checked, symbol: str, limits: Limits) -> Account:
        seen, today, coin = checked.overview, checked.today, _pair(checked, symbol)
        orders = [order for order in checked.view.orders if order.symbol == symbol]
        return Account(
            free=seen.free,
            equity=seen.equity,
            exposure=seen.exposure,
            in_coin=coin.used,
            shorts=seen.shorts_usdt,
            shorts_in_coin=coin.shorts_usdt,
            coins_owned=coin.owned + coin.buying,
            coins_free=coins_for_a_short(checked, symbol, limits),
            other_positions=seen.others_open(symbol),
            worst_loss=max(-today.lowest_pnl, ZERO),
            base_equity=today.base_equity,
            daily_limit_hit=today.limit_hit_at is not None,
            orders=len(orders),
            stop_orders=sum(order.is_stop for order in orders),
            pairs_of_orders=len({o.list_number for o in orders if o.list_number is not None}),
        )

    def _quote(self, symbol: str) -> Quote:
        average = self._market.average_price(symbol)
        # The last question, so that the price is as new as possible.
        best = self._market.prices([symbol])[symbol]
        age = Decimal(str((self._now() - best.at).total_seconds()))
        return Quote(best.bid, best.ask, age, average)

    def _try_exits(
        self,
        run: Run,
        side: PositionSide | None,
        rules: PairRules,
        fee: Decimal,
        decision: Decision,
    ) -> Decision:
        """Binance checks the stop-loss and take-profit, before there is anything to protect."""
        ends: Side
        if side == "long":
            ends, quantity = "sell", rules.round_down(decision.quantity * (1 - fee))
        else:
            ends, quantity = "buy", to_buy_back(rules, decision.quantity, fee)
        tries: list[tuple[str, NewOrder]] = []
        if decision.stop_loss is not None:
            stop_loss = StopLoss(new_id(), run.symbol, ends, quantity, decision.stop_loss)
            tries.append(("Binance accepts its stop-loss", stop_loss))
        if decision.take_profit is not None:
            take_profit = TakeProfit(new_id(), run.symbol, ends, quantity, decision.take_profit)
            tries.append(("Binance accepts its take-profit", take_profit))
        for rule, order in tries:
            try:
                self._sender.try_out(order)
            except RequestRefused as problem:
                return refused(rule, str(problem), decision)
            decision = replace(decision, checks=(*decision.checks, Check(rule, ok=True)))
        return decision

    # --- Closing ---

    def _close(self, started: _Started, wanted: _Wanted) -> Checked:
        run, signal = started.run, wanted.signal
        assert signal.position is not None  # noqa: S101
        checked = self._reconciler.check(run.symbol)
        # Once before its stop-loss is cancelled, so that this never happens for nothing. The USDT
        # for buying back may still be locked in it.
        decision = self._size_close(started, signal, free=checked.view.owned(QUOTE))
        if wanted.side == "long" and run.symbol in checked.missing:
            decision = _coins_are_missing(decision)
        with self._tracker.changing() as (db, state):
            decision = self._last_look(db, state, run, decision)
        if decision.approved:
            if self._tracker.release(signal.position):
                # And once more: the price has moved, and a stop-loss may have been carried out.
                free = self._tracker.free_usdt() if wanted.side == "short" else ZERO
                decision = self._size_close(started, signal, free)
            else:
                decision = refused(
                    "Its stop-loss could be cancelled",
                    "Its stop-loss or take-profit could not be cancelled yet.",
                    decision,
                )
        order = self._save(started, wanted, decision)
        if order is not None:
            self._tracker.send([order])
        # Puts the stop-loss back for everything that is still open.
        return self._reconciler.check(run.symbol)

    def _size_close(self, started: _Started, signal: Signal, free: Decimal) -> Decision:
        run = started.run
        assert signal.fraction is not None  # noqa: S101
        rules, fee = self._market.fresh_rules(run.symbol), self._market.fee(run.symbol)
        with self._database() as db:
            positions = _open_positions(db, self._account_id, run)
        # Empty when it has closed in the meantime.
        wanted = (each for each in positions if each.id == signal.position)
        left = next((Left(each.side, each.remaining) for each in wanted), None)
        quote = self._quote(run.symbol)
        return size_close(started.tightened, rules, quote, left, signal.fraction, fee, free)

    # --- Saving and sending ---

    def _save(self, started: _Started, wanted: _Wanted, decision: Decision) -> OrderRecord | None:
        """Both in one step: the decision, and the order that is about to be sent."""
        run, now = started.run, self._now()
        with self._tracker.changing() as (db, state):
            decision = self._last_look(db, state, run, decision)
            row = RiskDecision(
                signal_id=wanted.id,
                approved=decision.approved,
                explanation=decision.explanation,
                quantity=decision.quantity,
                limit_price=decision.price or None,
                limiting_rule=decision.limiting_rule,
                checks=[_as_json(check) for check in decision.checks],
                risk_version=started.limits.version,
                created_at=now,
            )
            db.add(row)
            db.flush()
            if not _is_undecided(db, started.evaluation_id):
                db.get_one(Evaluation, started.evaluation_id).finished_at = now
            if not decision.approved:
                self._record_rejection(db, now, started, wanted, decision)
                return None
            order = OrderRecord(
                account_id=self._account_id,
                strategy_id=run.strategy_id,
                decision_id=row.id,
                position_id=wanted.signal.position,
                client_order_id=new_id(),
                symbol=run.symbol,
                side=wanted.order_side,
                purpose="open" if wanted.opens else "close",
                requested_quantity=decision.quantity,
                limit_price=decision.price,
                then_stop_loss=decision.stop_loss,
                then_take_profit=decision.take_profit,
                status="sending",
                balance_before=usdt_now(state),
                created_at=now,
                sent_at=now,
            )
            save_new(db, order)
            return order

    def _last_look(self, db: Session, state: BotState, run: Run, decision: Decision) -> Decision:
        if decision.approved and (why := _why_not_now(db, state, self._account_id, run)):
            return refused("Still possible when the order was ready", why, decision)
        return decision

    def _record_rejection(
        self,
        db: Session,
        now: datetime,
        started: _Started,
        wanted: _Wanted,
        decision: Decision,
    ) -> None:
        run, signal = started.run, wanted.signal
        position = {} if signal.position is None else {"position": f"#{signal.position}"}
        audit.record(
            db,
            now,
            actor=ENGINE,
            category="risk",
            event="Signal rejected",
            related_ids={"evaluation": started.evaluation_id, "strategy": run.strategy_id},
            details={
                "strategy": run.name,
                "pair": run.symbol,
                "signal": signal.kind,
                **position,
                "reason": decision.explanation,
            },
        )


def coins_for_a_short(checked: Checked, symbol: str, limits: Limits) -> Decimal:
    """Coins that no long bought, without those that an order of yours sells and those that you
    protect."""
    coin = checked.overview.pairs.get(symbol)
    if coin is None:
        return ZERO
    in_orders = coin.owned - coin.free
    in_orders_of_bot: dict[int, Decimal] = {}
    for order in checked.view.orders:
        if order.symbol == symbol and order.side == "sell" and order.is_ours:
            # A stop-loss and a take-profit are for the same coins.
            in_orders_of_bot[order.list_number or -order.number] = order.left
    yours = max(in_orders - sum(in_orders_of_bot.values(), ZERO), ZERO)
    sold = (
        order.quantity
        for order in checked.pending
        if order.symbol == symbol and order.side == "short"
    )
    protected = limits.protected.get(coin.coin, ZERO)
    return max(coin.yours - yours - sum(sold, ZERO) - protected, ZERO)


def _pair(checked: Checked, symbol: str) -> PairNow:
    pair = checked.overview.pairs.get(symbol)
    if pair is None:
        raise NoData("The pair was switched off in the meantime.")
    return pair


def _is_undecided(db: Session, evaluation_id: int) -> bool:
    """Whether a signal of this run still waits for its turn."""
    waiting = (
        select(SignalRecord.id)
        .outerjoin(RiskDecision, RiskDecision.signal_id == SignalRecord.id)
        .where(SignalRecord.evaluation_id == evaluation_id, RiskDecision.id.is_(None))
    )
    return db.scalar(waiting.limit(1)) is not None


def _why_not_now(db: Session, state: BotState, account_id: int, run: Run) -> str | None:
    """Everything that can have changed since the run began."""
    if state.status == "emergency stop":
        return "You pressed the emergency stop."
    if state.status != "running":
        return "The bot was stopped in the meantime."
    strategy = db.get_one(StrategyRecord, run.strategy_id)
    version = db.scalar(
        select(StrategyVersion.id).where(
            StrategyVersion.strategy_id == run.strategy_id,
            StrategyVersion.number == strategy.version,
        )
    )
    if strategy.status != "active" or version != run.version_id:
        return "You paused or changed the strategy in the meantime."
    pair = db.get(StrategyPair, (run.strategy_id, run.symbol))
    if pair is None or not pair.enabled:
        return "The pair was switched off in the meantime."
    unsettled = select(OrderRecord.id).where(
        OrderRecord.account_id == account_id,
        OrderRecord.symbol == run.symbol,
        OrderRecord.status.in_(UNSETTLED),
    )
    if db.scalar(unsettled.limit(1)) is not None:
        return "An earlier order for this coin has no result yet."
    return None


def _coins_are_missing(decision: Decision) -> Decision:
    return refused(
        "All coins of the bot are there",
        "You own less of this coin than the open longs bought. The bot first finds out why.",
        decision,
    )


def _open_positions(db: Session, account_id: int, run: Run) -> list[Position]:
    """Of this strategy on this pair, the oldest first."""
    return list(
        db.scalars(
            select(Position)
            .where(
                Position.account_id == account_id,
                Position.strategy_id == run.strategy_id,
                Position.symbol == run.symbol,
                Position.closed_at.is_(None),
            )
            .order_by(Position.id)
        )
    )


def _budget_used(db: Session, account_id: int, strategy_id: int, checked: Checked) -> Decimal:
    """On all pairs, for longs and shorts, also by orders that have no result yet."""
    values = db.scalars(
        select(Position.entry_left).where(
            Position.account_id == account_id,
            Position.strategy_id == strategy_id,
            Position.closed_at.is_(None),
        )
    )
    pending = (order.value for order in checked.pending if order.strategy_id == strategy_id)
    return sum(values, ZERO) + sum(pending, ZERO)


def _as_shown(position: Position) -> OpenPosition:
    return OpenPosition(
        id=position.id,
        side=position.side,
        price=position.entry_price,
        quantity=position.remaining,
        time=position.opened_at,
        stop_loss=position.stop_loss,
        take_profit=position.take_profit,
    )


# --- What is saved for the pages. Numbers are text, so that no digit gets lost. ---


def _requested(signal: Signal) -> dict[str, Any] | None:
    asked = {
        "stop_loss": _text(signal.stop_loss),
        "take_profit": _text(signal.take_profit),
        "position": signal.position,
        "fraction": _text(signal.fraction),
    }
    return {name: value for name, value in asked.items() if value is not None} or None


def _shown(snapshot: Snapshot) -> dict[str, Any]:
    last = snapshot.candles[-1] if snapshot.candles else None
    return {
        "bid": _text(snapshot.price.bid),
        "ask": _text(snapshot.price.ask),
        "last": _text(snapshot.price.last),
        "age": f"{snapshot.price.age:.3f}",
        "candles": len(snapshot.candles),
        "last_candle": {
            "open_time": last.open_time.isoformat(),
            **{
                name: _text(getattr(last, name))
                for name in ("open", "high", "low", "close", "volume")
            },
        }
        if last is not None
        else None,
        "open_positions": [
            {
                "id": position.id,
                "side": position.side,
                "quantity": _text(position.quantity),
                "price": _text(position.price),
            }
            for position in snapshot.open_positions
        ],
        "cash_available": _text(snapshot.cash_available),
        "coins_available": _text(snapshot.coins_available),
    }


def _as_json(check: Check) -> dict[str, Any]:
    return {
        "rule": check.rule,
        "ok": check.ok,
        "unit": check.unit,
        "limit": _text(check.limit),
        "actual": _text(check.actual),
        "note": check.note,
    }


def _text(amount: Decimal | None) -> str | None:
    return None if amount is None else f"{amount:f}"
