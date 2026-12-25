"""One run of a strategy, from its question to the order. Everything on the way is saved.

The strategy only says what it wants. Whether that is possible, and how much, is worked out here.
"""

from collections.abc import Callable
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
    Buy,
    Evaluation,
    OrderRecord,
    RiskDecision,
    Side,
    StrategyMemory,
    StrategyPair,
    StrategyRecord,
    StrategyVersion,
)
from app.engine.state import ENGINE
from app.engine.view import Position
from app.execution.protection import Protector, free_now
from app.execution.reconcile import Checked, Reconciler, bought_coins
from app.execution.sender import NewOrder, Sender, StopLoss, TakeProfit
from app.execution.tracker import PREFIX, Tracker, new_id, save_new
from app.risk.limits import Limits
from app.risk.rules import PairRules, coin_of
from app.risk.settings import SavedLimits, current_limits
from app.risk.sizing import (
    OLDEST_PRICE,
    Account,
    Budget,
    Check,
    Closing,
    Decision,
    Quote,
    refused,
    size_buy,
    size_sale,
)
from app.strategies.interface import Candle, Holding, OpenBuy, Price, Signal, Snapshot
from app.strategies.process import StrategyProblem

ZERO = Decimal(0)


@dataclass(frozen=True)
class _Started:
    """A run that has begun, and the row that it fills in."""

    run: Run
    evaluation_id: int
    limits: SavedLimits
    # Yours, with whatever the strategy has set tighter for itself.
    tightened: Limits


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
            signal = self._ask_strategy(started, checked)
        except (StrategyProblem, NoData) as problem:
            self._note_failure(started, str(problem))
            return checked
        except BinanceProblem as problem:
            self._note_failure(started, str(problem))
            raise
        if signal.kind == "hold":
            return checked
        try:
            if signal.kind == "buy":
                return self._buy(started, signal)
            return self._sell(started, signal)
        except NoData as problem:
            self._note_failure(started, str(problem))
            return checked
        except BinanceProblem as problem:
            self._note_failure(started, str(problem))
            raise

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

    def _ask_strategy(self, started: _Started, checked: Checked) -> Signal:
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
            buys = _open_buys(db, self._account_id, run)
            used = _budget_used(db, self._account_id, run.strategy_id, checked)
            kept = db.get(StrategyMemory, (self._account_id, run.strategy_id, run.symbol))
        spendable = checked.overview.free - started.tightened.min_cash_reserve
        if run.budget is not None:
            spendable = min(spendable, run.budget - used)
        protected = started.tightened.protected.get(coin_of(run.symbol), ZERO)
        snapshot = Snapshot(
            symbol=run.symbol,
            time=run.scheduled_at,
            candles=candles,
            price=Price(best.bid, best.ask, last, age),
            open_buys=tuple(_as_open_buy(buy) for buy in buys),
            holding=Holding(
                bought=sum((buy.remaining for buy in buys), ZERO),
                already_held=max(not_bought_and_free(checked, run.symbol) - protected, ZERO),
            ),
            cash_available=max(spendable, ZERO),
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
        self._save_answer(started, snapshot, answer.signal, answer.memory)
        return answer.signal

    def _save_answer(
        self, started: _Started, snapshot: Snapshot, signal: Signal, memory: dict[str, Any]
    ) -> None:
        run, now = started.run, self._now()
        with self._database.begin() as db:
            row = db.get_one(Evaluation, started.evaluation_id, with_for_update=True)
            row.signal, row.reason = signal.kind, signal.reason
            row.request = _requested(signal)
            row.indicators = dict(signal.indicators)
            row.market = _shown(snapshot)
            if signal.kind == "hold":
                row.finished_at = now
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

    def _note_failure(self, started: _Started, why: str) -> None:
        run, now = started.run, self._now()
        with self._database.begin() as db:
            row = db.get_one(Evaluation, started.evaluation_id, with_for_update=True)
            if row.finished_at is not None:
                # There is a decision, and what went wrong with its order is noted there.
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

    # --- Buying ---

    def _buy(self, started: _Started, signal: Signal) -> Checked:
        run, limits = started.run, started.tightened
        checked = self._reconciler.check(run.symbol)
        rules = self._market.fresh_rules(run.symbol)
        fee = self._market.fee(run.symbol)
        account = self._account(checked, run.symbol)
        with self._database() as db:
            used = _budget_used(db, self._account_id, run.strategy_id, checked)
        budget = Budget(run.budget, used) if run.budget is not None else None
        quote = self._quote(run.symbol)
        decision = size_buy(
            limits, rules, quote, account, fee, budget, signal.stop_loss, signal.take_profit
        )
        if run.symbol in checked.short:
            decision = _coins_are_missing(decision)
        if decision.approved:
            decision = self._try_exits(run, rules, fee, decision)
        order = self._save(started, decision, "buy")
        if order is None:
            return checked
        self._tracker.send([order])
        # At once, before anything else.
        self._protector.place_missing()
        return self._reconciler.check(run.symbol)

    def _account(self, checked: Checked, symbol: str) -> Account:
        seen, today = checked.overview, checked.today
        mine = _position(checked, symbol)
        orders = [order for order in checked.view.orders if order.symbol == symbol]
        return Account(
            free=seen.free,
            equity=seen.equity,
            exposure=seen.exposure,
            in_coin=mine.value + mine.buying_usdt,
            coins_owned=mine.owned + mine.buying,
            other_positions=seen.others_open(symbol),
            worst_loss=max(-today.lowest_pnl, ZERO),
            base_equity=today.base_equity,
            daily_limit_hit=today.limit_hit_at is not None,
            not_bought=max(mine.not_bought, ZERO),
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

    def _try_exits(self, run: Run, rules: PairRules, fee: Decimal, decision: Decision) -> Decision:
        """Binance checks the stop-loss and take-profit, before there is anything to protect."""
        quantity = rules.round_down(decision.quantity * (1 - fee))
        tries: list[tuple[str, NewOrder]] = []
        if decision.stop_loss is not None:
            stop_loss = StopLoss(new_id(), run.symbol, quantity, decision.stop_loss)
            tries.append(("Binance accepts its stop-loss", stop_loss))
        if decision.take_profit is not None:
            take_profit = TakeProfit(new_id(), run.symbol, quantity, decision.take_profit)
            tries.append(("Binance accepts its take-profit", take_profit))
        for rule, order in tries:
            try:
                self._sender.try_out(order)
            except RequestRefused as problem:
                return refused(rule, str(problem), decision)
            decision = replace(decision, checks=(*decision.checks, Check(rule, ok=True)))
        return decision

    # --- Selling ---

    def _sell(self, started: _Started, signal: Signal) -> Checked:
        run = started.run
        checked = self._reconciler.check(run.symbol)
        # Once before its stop-losses are cancelled, so that this never happens for nothing.
        decision = self._size_sale(started, signal, checked)
        if run.symbol in checked.short:
            decision = _coins_are_missing(decision)
        with self._tracker.changing() as (db, state):
            decision = self._last_look(db, state, run, decision)
        if decision.approved and decision.closes:
            if self._tracker.release([part.buy for part in decision.closes]):
                # And once more: the price has moved, and a stop-loss may have been carried out.
                decision = self._size_sale(started, signal, checked)
            else:
                decision = refused(
                    "Its stop-loss could be cancelled",
                    "The stop-loss or take-profit of a buy could not be cancelled yet.",
                    decision,
                )
        order = self._save(started, decision, "sell")
        if order is not None:
            self._tracker.send([order])
        # Puts the stop-loss back for everything that was not sold.
        return self._reconciler.check(run.symbol)

    def _size_sale(self, started: _Started, signal: Signal, checked: Checked) -> Decision:
        run, coin = started.run, coin_of(started.run.symbol)
        rules = self._market.fresh_rules(run.symbol)
        with self._database() as db:
            buys = _open_buys(db, self._account_id, run)
            bought = bought_coins(db, self._account_id).get(run.symbol, ZERO)
        # Whatever was sold since that look came from the buys.
        sold = _position(checked, run.symbol).bought - bought
        return size_sale(
            started.tightened,
            rules,
            self._quote(run.symbol),
            [Closing(buy.id, buy.remaining) for buy in buys],
            signal.buys,
            signal.fraction,
            owned=checked.view.owned(coin) - sold,
            not_bought_free=not_bought_and_free(checked, run.symbol),
        )

    # --- Saving and sending ---

    def _save(self, started: _Started, decision: Decision, side: Side) -> OrderRecord | None:
        """Both in one step: the decision, and the order that is about to be sent."""
        run, now = started.run, self._now()
        with self._tracker.changing() as (db, state):
            decision = self._last_look(db, state, run, decision)
            row = RiskDecision(
                evaluation_id=started.evaluation_id,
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
            db.get_one(Evaluation, started.evaluation_id).finished_at = now
            if not decision.approved:
                self._record_rejection(db, now, started, side, decision)
                return None
            order = OrderRecord(
                account_id=self._account_id,
                strategy_id=run.strategy_id,
                decision_id=row.id,
                client_order_id=new_id(),
                symbol=run.symbol,
                side=side,
                purpose=side,
                closes=[
                    {"buy": part.buy, "quantity": f"{part.quantity:f}"} for part in decision.closes
                ],
                requested_quantity=decision.quantity,
                limit_price=decision.price,
                then_stop_loss=decision.stop_loss,
                then_take_profit=decision.take_profit,
                status="sending",
                balance_before=free_now(state),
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
        self, db: Session, now: datetime, started: _Started, side: Side, decision: Decision
    ) -> None:
        run = started.run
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
                "signal": side,
                "reason": decision.explanation,
            },
        )


def not_bought_and_free(checked: Checked, symbol: str) -> Decimal:
    """Coins that no strategy bought, without those in orders of yours."""
    position = checked.overview.positions.get(symbol)
    if position is None:
        return ZERO
    in_orders = position.owned - position.free
    in_orders_of_bot: dict[int, Decimal] = {}
    for order in checked.view.orders:
        if order.symbol == symbol and order.side == "sell" and order.client_id.startswith(PREFIX):
            # A stop-loss and a take-profit are for the same coins.
            in_orders_of_bot[order.list_number or -order.number] = order.left
    yours = max(in_orders - sum(in_orders_of_bot.values(), ZERO), ZERO)
    return max(position.not_bought - yours, ZERO)


def _position(checked: Checked, symbol: str) -> Position:
    position = checked.overview.positions.get(symbol)
    if position is None:
        raise NoData("The pair was switched off in the meantime.")
    return position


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
        "You own less of this coin than the bot bought. It first finds out why.",
        decision,
    )


def _open_buys(db: Session, account_id: int, run: Run) -> list[Buy]:
    return list(
        db.scalars(
            select(Buy)
            .where(
                Buy.account_id == account_id,
                Buy.strategy_id == run.strategy_id,
                Buy.symbol == run.symbol,
                Buy.closed_at.is_(None),
            )
            .order_by(Buy.id)
        )
    )


def _budget_used(db: Session, account_id: int, strategy_id: int, checked: Checked) -> Decimal:
    """On all pairs, also by orders that have no result yet."""
    costs = db.scalars(
        select(Buy.cost_left).where(
            Buy.account_id == account_id, Buy.strategy_id == strategy_id, Buy.closed_at.is_(None)
        )
    )
    pending = (order.cost for order in checked.pending if order.strategy_id == strategy_id)
    return sum(costs, ZERO) + sum(pending, ZERO)


def _as_open_buy(buy: Buy) -> OpenBuy:
    return OpenBuy(
        id=buy.id,
        price=buy.cost_usdt / buy.quantity,
        quantity=buy.remaining,
        time=buy.opened_at,
        stop_loss=buy.stop_loss,
        take_profit=buy.take_profit,
    )


# --- What is saved for the pages. Numbers are text, so that no digit gets lost. ---


def _requested(signal: Signal) -> dict[str, Any] | None:
    asked = {
        "stop_loss": _text(signal.stop_loss),
        "take_profit": _text(signal.take_profit),
        "buys": list(signal.buys) if signal.buys is not None else None,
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
        "open_buys": [
            {"id": buy.id, "quantity": _text(buy.quantity), "price": _text(buy.price)}
            for buy in snapshot.open_buys
        ],
        "bought": _text(snapshot.holding.bought),
        "already_held": _text(snapshot.holding.already_held),
        "cash_available": _text(snapshot.cash_available),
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
