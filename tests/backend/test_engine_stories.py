"""Long made-up stories: signals, jumping prices, trades by hand, lost answers and crashes.

An umpire looks at every order the moment it leaves the bot. It works out your limits by itself,
from what the account at the exchange really holds, and not from what the bot believes. It also
works out whether every short can still be bought back, and every long sold. After every hour the
records have to agree with the exchange. The same number always tells the same story.
"""

import os
import random
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_DOWN, ROUND_UP, Decimal
from typing import Any

import httpx2
import pytest
from sqlalchemy import select

from app.engine import manage, state
from app.engine.models import (
    BotState,
    DailyRisk,
    Fill,
    OrderRecord,
    Position,
    PositionClose,
    RiskDecision,
    StrategyDay,
    StrategyPair,
    StrategyVersion,
)
from app.portfolio.models import LotDisposal
from app.risk.limits import Limits
from app.strategies.interface import OpenPosition, Signal, Snapshot
from app.strategies.process import StrategyProblem
from bot import HOUR, WIDE, Bot, Wish
from exchange import BOTH, ORDER, Crash, Lost
from stand_in import Row

D = Decimal
STEP = D("0.00001")
COINS = ("BTC", "ETH")
PAIRS = {"A": ["BTCUSDT", "ETHUSDT"], "B": ["BTCUSDT"], "C": ["ETHUSDT"]}
# How many hours a story lasts. It begins at nine, so every one goes past midnight.
HOURS = 16
# With the environment variable STORIES=4:40, others are told than usual.
NUMBERS = range(*map(int, os.environ.get("STORIES", "0:4").split(":")))


@dataclass
class Umpire:
    """Writes down every order that the bot should not have sent."""

    bot: Bot
    broken: list[str] = field(default_factory=list)
    seen: set[str] = field(default_factory=set)
    kinds: Counter[str] = field(default_factory=Counter)

    def look(self, path: str, params: dict[str, str]) -> None:
        if path not in (ORDER, BOTH):
            return
        names = [params[name] for name in params if name.endswith("ClientOrderId")]
        names = [name for name in names if name != params.get("listClientOrderId")]
        with self.bot.database() as db:
            found = db.scalars(select(OrderRecord).where(OrderRecord.client_order_id.in_(names)))
            orders = list(found)
            bot_state = db.scalars(select(BotState)).one()
            self._expect(len(orders) == len(names), "it was saved before it was sent", params)
            for name in names:
                self._expect(name not in self.seen, "it was sent only once", params)
                self.seen.add(name)
            for order in orders:
                self.kinds[order.purpose] += 1
                self._expect(order.status == "sending", "nothing is known about it", params)
                self._expect(order.sent_at == self.bot.clock.now, "it was sent at once", params)
                if order.purpose in ("open", "close"):
                    self._expect(bot_state.status == "running", "the bot is running", params)
                if order.purpose != "open":
                    self._look_at_closing(db, order)
                elif order.side == "buy":
                    self._look_at_long(db, order)
                else:
                    self._look_at_short(db, order)

    def _expect(self, true: bool, what: str, about: Any) -> None:
        if not true:
            self.broken.append(f"not true: {what}. {about}")

    def _look_at_both(self, db: Any, order: OrderRecord, value: Decimal) -> "_Account":
        """What is the same for every new position. `value` is how much of a budget it takes."""
        bot, account = self.bot, _Account(db, self.bot, order)
        limits, version = account.limits, account.version

        def expect(true: bool, what: str) -> None:
            self._expect(true, what, f"{order.side} {order.symbol} for {value}")

        others = sum(
            value > 5 or account.sold[symbol] > 0
            for symbol, value in account.worth.items()
            if symbol != order.symbol
        )
        expect(others + 1 <= limits.max_open_positions, "the open positions")
        if version.budget_usdt is not None:
            used = sum(
                p.entry_left for p in account.positions if p.strategy_id == order.strategy_id
            )
            expect(used + value <= version.budget_usdt, "the budget")
        today = db.scalars(select(DailyRisk).order_by(DailyRisk.day.desc()).limit(1)).one()
        expect(today.day == bot.clock.now.date(), "it is about today")
        lost = -today.lowest_pnl
        expect(lost < today.base_equity * limits.max_daily_loss, "the daily loss")
        return account

    def _look_at_long(self, db: Any, order: OrderRecord) -> None:
        assert order.limit_price is not None
        fee = self.bot.exchange.fee
        cost = order.requested_quantity * order.limit_price * (1 + fee)
        account = self._look_at_both(db, order, cost)
        limits, free, equity = account.limits, account.free, account.equity
        in_coins = {s: account.worth[s] + account.sold[s] for s in account.worth}
        ask = self.bot.exchange.books[order.symbol].asks[0][0]

        def expect(true: bool, what: str) -> None:
            self._expect(true, what, f"{order.symbol} {order.requested_quantity} for {cost}")

        expect(cost <= free * limits.allocation_per_trade, "the allocation per trade")
        # Everything that the open shorts need is not in `free`.
        expect(free - cost >= limits.min_cash_reserve, "the cash reserve")
        expect(in_coins[order.symbol] + cost <= equity * limits.max_per_coin, "the most per coin")
        expect(sum(in_coins.values()) + cost <= equity * limits.max_exposure, "the exposure")
        expect(order.limit_price <= ask * (1 + limits.max_slippage), "the slippage")
        if order.then_stop_loss is not None:
            kept = order.requested_quantity * order.then_stop_loss
            kept *= (1 - limits.max_slippage) * (1 - fee)
            expect(cost - kept <= equity * limits.risk_per_trade, "the risk per trade")

    def _look_at_short(self, db: Any, order: OrderRecord) -> None:
        coin, coins = order.symbol.removesuffix("USDT"), order.requested_quantity
        bid, fee = self.bot.exchange.books[order.symbol].bids[0][0], self.bot.exchange.fee
        account = self._look_at_both(db, order, coins * bid)
        limits, equity, sold = account.limits, account.equity, account.sold
        assert order.limit_price is not None

        def expect(true: bool, what: str) -> None:
            self._expect(true, what, f"{order.symbol} short {coins} at {bid}")

        in_longs = sum(p.remaining for p in account.positions_of(order.symbol, "long"))
        yours = self.bot.me.total(coin) - in_longs - limits.protected.get(coin, D(0))
        expect(coins <= yours, "it only sells coins that no long bought and you do not protect")
        expect(coins <= yours * limits.allocation_per_trade, "the allocation per trade")
        most = equity * limits.max_per_coin
        expect(sold[order.symbol] + coins * bid <= most, "the most per coin")
        expect(sum(sold.values()) + coins * bid <= equity * limits.max_exposure, "the exposure")
        expect(order.limit_price >= bid * (1 - limits.max_slippage), "the slippage")
        expect(order.then_stop_loss is not None, "it has a stop-loss")
        if order.then_stop_loss is not None:
            brings = coins * order.limit_price * (1 - fee)
            back = order.then_stop_loss * (1 + limits.max_slippage)
            lost = coins / (1 - fee) * back - brings
            expect(lost <= equity * limits.risk_per_trade, "the risk per trade")
            needs = _to_buy_back(coins, fee) * back
            spare = account.free + brings - needs
            expect(spare >= limits.min_cash_reserve, "it can be bought back at its stop-loss")

    def _look_at_closing(self, db: Any, order: OrderRecord) -> None:
        """By a signal, a stop-loss, a take-profit, or because it cannot have one."""
        position = db.get(Position, order.position_id)
        left, asked = position.remaining, order.requested_quantity
        all_of_it = left.quantize(STEP, ROUND_DOWN)
        if position.side == "short":
            all_of_it = _to_buy_back(left, self.bot.exchange.fee)

        def expect(true: bool, what: str) -> None:
            about = f"{order.purpose} for {asked} of {position.side} #{position.id} with {left}"
            self._expect(true, what, about)

        expect(position.strategy_id == order.strategy_id, "it belongs to its strategy")
        expect(position.closed_at is None, "it is still open")
        expect(order.side == ("sell" if position.side == "long" else "buy"), "the right side")
        if order.purpose in ("stop-loss", "take-profit"):
            expect(asked == all_of_it, "it is for what is left of it")
        elif asked > all_of_it:
            # Only when that is too little for Binance.
            price = order.limit_price or self.bot.exchange.books[order.symbol].asks[0][0]
            too_small = position.side == "short" and (asked - STEP) * price < 5
            expect(too_small, "not too much")


class _Account:
    """What is at the exchange, and how much of it is taken by the open positions."""

    def __init__(self, db: Any, bot: Bot, order: OrderRecord) -> None:
        me, books, fee = bot.me, bot.exchange.books, bot.exchange.fee
        self.version = _version(db, order.strategy_id)
        self.limits = bot.limits.tightened(self.version.risk_limits)
        self.positions: list[Position] = list(
            db.scalars(select(Position).where(Position.closed_at.is_(None)))
        )
        enabled = select(StrategyPair.symbol).where(StrategyPair.enabled)
        counts = {*db.scalars(enabled), *(position.symbol for position in self.positions)}
        bids = {symbol: books[symbol].bids[0][0] for symbol in counts}
        self.worth = {
            symbol: me.total(symbol.removesuffix("USDT")) * bid for symbol, bid in bids.items()
        }
        # What the open shorts sold, at the price of now.
        self.sold = {
            symbol: sum((p.remaining for p in self.positions_of(symbol, "short")), D(0)) * bid
            for symbol, bid in bids.items()
        }
        self.equity = me.total("USDT") + sum(self.worth.values())
        needs = sum(
            _to_buy_back(p.remaining, fee) * p.stop_loss * (1 + bot.limits.max_slippage)
            for p in self.positions
            if p.side == "short" and p.stop_loss is not None
        )
        self.free = min(me.spot["USDT"][0], me.total("USDT") - needs)

    def positions_of(self, symbol: str, side: str) -> list[Position]:
        return [p for p in self.positions if (p.symbol, p.side) == (symbol, side)]


def _to_buy_back(coins: Decimal, fee: Decimal) -> Decimal:
    """So that this many arrive when the fee is taken from them."""
    return (coins / (1 - fee)).quantize(STEP, ROUND_UP)


def _version(db: Any, strategy_id: int) -> StrategyVersion:
    found = db.scalars(
        select(StrategyVersion)
        .where(StrategyVersion.strategy_id == strategy_id)
        .order_by(StrategyVersion.number.desc())
        .limit(1)
    ).one()
    assert isinstance(found, StrategyVersion)
    return found


# --- What can go wrong with any request ---


def _lose() -> None:
    raise Lost


def _crash() -> None:
    raise Crash


def _say(status: int, body: Any = None, **headers: str) -> Callable[[], httpx2.Response]:
    return lambda: httpx2.Response(status, json=body, headers=headers)


BEFORE: dict[str, Callable[[], httpx2.Response | None]] = {
    "it is lost on the way there": _lose,
    "Binance has an error": _say(503),
    "Binance is busy": _say(429, {"code": -1003, "msg": "Too many"}, **{"retry-after": "7"}),
    "the computer crashes before it": _crash,
}
AFTER: dict[str, Callable[[], httpx2.Response | None]] = {
    "its answer is lost": _lose,
    "Binance does not know what came of it": _say(500, {"code": -1007, "msg": "Timeout"}),
    "its answer cannot be read": lambda: httpx2.Response(200, content=b"<html>"),
    "the computer crashes after it": _crash,
}


@dataclass
class Story:
    bot: Bot
    dice: random.Random
    umpire: Umpire
    told: list[str] = field(default_factory=list)
    troubles: list[str] = field(default_factory=list)
    hours: int = 0
    # The request that goes wrong, counted from now. Often only orders count.
    _until_trouble: int | None = None
    _only_orders: bool = False
    _trouble: str = ""

    def tell(self, what: str) -> None:
        self.told.append(what)

    def share(self, lowest: str, highest: str) -> Decimal:
        value = self.dice.uniform(float(lowest), float(highest))
        return D(str(round(value, 4)))

    # --- The beginning ---

    def begin(self) -> None:
        bot, dice = self.bot, self.dice
        bot.begin_with(USDT="10000", BTC="0.15", ETH="2", BNB="3")
        if dice.random() < 0.3:
            bot.exchange.pay_in_bnb.add(bot.me.uid)
            self.tell("fees are paid in BNB")
        bot.exchange.locks = D(dice.choice(["0", "1", "1", "1.05"]))
        self.tell(f"Binance locks {bot.exchange.locks} for the stop-loss of a short")
        self.change_limits()
        budget = dice.choice([300, 1000, 2500])
        bot.add_strategy("A", pairs=PAIRS["A"])
        # As in the form, where shares are in percent.
        own = {"risk_per_trade": "1", "max_exposure": "60"}
        bot.add_strategy("B", pairs=PAIRS["B"], budget=f"{budget}", risk_limits=own)
        bot.add_strategy("C", pairs=PAIRS["C"], budget=f"{budget * 2}")
        bot.exchange.interfere, bot.exchange.interfere_after = self._before, self._after
        bot.start()

    def change_limits(self) -> None:
        dice, share = self.dice, self.share
        new = Limits(
            allocation_per_trade=share("0.02", "0.5"),
            max_per_coin=share("0.35", "0.9"),
            max_exposure=share("0.6", "1"),
            risk_per_trade=share("0.002", "0.05"),
            min_cash_reserve=D(dice.choice([0, 500, 3000])),
            max_open_positions=dice.choice([1, 2, 2, 5]),
            max_daily_loss=share("0.01", "0.3"),
            max_slippage=share("0.001", "0.02"),
            default_stop_loss=dice.choice([None, share("0.02", "0.1")]),
            default_take_profit=dice.choice([None, share("0.02", "0.1")]),
            protected={"BTC": D(dice.choice(["0", "0.03", "0.06"]))},
        )
        self.tell(f"new limits: {new}")
        self.bot.set_limits(**vars(new))

    # --- One hour ---

    def hour(self) -> None:
        bot, dice = self.bot, self.dice
        self.hours += 1
        self.tell(f"--- {bot.next_run():%d %H:%M}")
        self.switch_on_what_is_off()
        for symbol in PAIRS["A"]:
            self.move(symbol)
        self.make_sure()
        for _ in range(dice.choice([0, 1, 1, 2])):
            dice.choices(
                [
                    self.sell_by_hand,
                    self.buy_by_hand,
                    self.cancel_by_hand,
                    self.change_limits,
                    self.restart,
                    self.stop_for_a_while,
                    self.pause_a_strategy,
                    self.lose_coins,
                    self.deposit,
                    self.withdraw,
                    self.sell_what_the_bot_bought,
                ],
                weights=[3, 2, 2, 2, 2, 2, 1, 1, 1, 1, 2],
            )[0]()
        self.settle()
        bot.scripted.steps.clear()
        for name, symbols in PAIRS.items():
            for symbol in symbols:
                bot.scripted.next(self.signal(), symbol, name)
        bot.until(bot.next_run())
        if dice.random() < 0.6:
            self._only_orders = dice.random() < 0.6
            self._until_trouble = dice.randrange(4 if self._only_orders else 60)
            self._trouble = dice.choice([*BEFORE, *AFTER])
        if self.hours > 8 and not any(o.status == "never placed" for o in bot.orders()):
            self._only_orders, self._until_trouble = True, 0
            self._trouble = "it is lost on the way there"
        self.round()
        self.settle()

    def make_sure(self) -> None:
        """What is too rare to leave it to chance happens as soon as it can."""
        closed = {part.kind for part in self.bot.closes()}
        waiting = self.bot.placed("LIMIT_MAKER")

        def away(row: Row) -> Decimal:
            return abs(D(row["price"]) / self.bot.exchange.books[row["symbol"]].bids[0][0] - 1)

        if self.hours > 3 and "take-profit" not in closed and waiting:
            nearest = min(waiting, key=away)
            self.tell(f"{nearest['symbol']} reaches a take-profit, {nearest['price']}")
            self.bot.exchange.move(nearest["symbol"], nearest["price"])
        elif self.hours > 6 and "by hand" not in closed:
            longs = self.bot.positions("long", still_open=True)
            for symbol in sorted({long.symbol for long in longs})[:1]:
                self.sell_what_the_bot_bought(symbol.removesuffix("USDT"))

    def round(self, **later: float) -> None:
        try:
            self.bot.round(**later)
        except Crash:
            self.bot.restart()

    def settle(self) -> None:
        """Until the bot is done with everything, as it would be after some seconds."""
        bot = self.bot
        for _ in range(90):
            self.round(seconds=3)
            now = bot.state()
            assert now.account is not None
            if now.account["missing"]:
                # The sync program finds out why coins are missing.
                self._until_trouble = None
                bot.owner.work()
            busy = any(order.finished_at is None for order in bot.orders() if order.status in BUSY)
            if not busy and now.trouble is None and not now.account["missing"]:
                break
        else:
            pytest.fail(f"It does not come to rest: {bot.state().trouble}")
        self._until_trouble = None
        self.round(seconds=31)

    # --- Trouble ---

    def _before(self, path: str, params: dict[str, str]) -> httpx2.Response | None:
        self.umpire.look(path, params)
        if self._until_trouble is not None and (path in (ORDER, BOTH) or not self._only_orders):
            self._until_trouble -= 1
            if self._until_trouble < 0 and self._trouble in BEFORE:
                return self._now_trouble(path, BEFORE)
        return None

    def _after(self, path: str, _: dict[str, str]) -> httpx2.Response | None:
        if self._until_trouble is not None and self._until_trouble < 0:
            return self._now_trouble(path, AFTER)
        return None

    def _now_trouble(
        self, path: str, kinds: dict[str, Callable[[], httpx2.Response | None]]
    ) -> httpx2.Response | None:
        self._until_trouble = None
        self.tell(f"{path}: {self._trouble}")
        self.troubles.append(self._trouble)
        return kinds[self._trouble]()

    # --- The market ---

    def move(self, symbol: str) -> None:
        dice, exchange = self.dice, self.bot.exchange
        step = dice.gauss(0, 0.012) if dice.random() < 0.85 else dice.choice([-0.12, 0.12])
        price = (exchange.books[symbol].bids[0][0] * D(str(round(1 + step, 5)))).quantize(D("0.01"))
        ask = (price * D(str(round(1 + dice.random() * 0.001, 6)))).quantize(D("0.01"))
        self.tell(f"{symbol} costs {price}")
        exchange.move(symbol, f"{price}", f"{ask}")
        if dice.random() < 0.3:
            # Nobody offers much at the best price.
            unit = D(200) / price

            def ladder(best: Decimal, down: int) -> dict[str, str]:
                steps = ((0, dice.random()), (0.003, 3 * dice.random()), (0.015, 1000))
                return {
                    f"{best * D(str(1 + down * away)):.2f}": f"{unit * D(str(size)):.5f}"
                    for away, size in steps
                }

            exchange.offer(symbol, ladder(price, -1), ladder(ask, 1))
            self.tell(f"little is offered for {symbol}")

    # --- What you do ---

    def _some(self, coin: str) -> Decimal:
        free = self.bot.me.spot[coin][0]
        return (free * D(str(self.dice.choice([0.1, 0.5, 1])))).quantize(D("0.00001"), ROUND_DOWN)

    def sell_by_hand(self) -> None:
        coin = self.dice.choice(COINS)
        if (quantity := self._some(coin)) > 0:
            self.tell(f"you sell {quantity} {coin}")
            self.bot.exchange.sell_by_hand(self.bot.me, f"{coin}USDT", f"{quantity}")

    def sell_what_the_bot_bought(self, coin: str | None = None) -> None:
        """You cancel its stop-losses and take-profits, and then sell every coin."""
        coin, exchange, me = coin or self.dice.choice(COINS), self.bot.exchange, self.bot.me
        while rows := [row for row in self.bot.placed() if row["symbol"] == f"{coin}USDT"]:
            exchange.cancel_by_hand(me, rows[0])
        quantity = me.spot[coin][0].quantize(D("0.00001"), ROUND_DOWN)
        if quantity > 0:
            self.tell(f"you cancel everything for {coin} and sell {quantity}")
            exchange.sell_by_hand(me, f"{coin}USDT", f"{quantity}")

    def buy_by_hand(self) -> None:
        coin = self.dice.choice(COINS)
        price = self.bot.exchange.books[f"{coin}USDT"].asks[0][0]
        quantity = (self._some("USDT") / 4 / price).quantize(D("0.00001"), ROUND_DOWN)
        if quantity > 0:
            self.tell(f"you buy {quantity} {coin}")
            fee = f"{quantity * D('0.001'):.8f}", coin
            now = self.bot.exchange.now()
            pair = (coin, "USDT")
            self.bot.me.trade(pair, "BUY", f"{quantity}", f"{price}", now, fee=fee)

    def cancel_by_hand(self) -> None:
        if placed := self.bot.placed():
            row = self.dice.choice(placed)
            self.tell(f"you cancel {row['type']} {row['orderId']}")
            self.bot.exchange.cancel_by_hand(self.bot.me, row)

    def deposit(self) -> None:
        self.tell("you deposit 500 USDT")
        self.bot.me.spot["USDT"][0] += 500

    def withdraw(self) -> None:
        """It can leave too little for the open shorts."""
        amount = self._some("USDT")
        self.tell(f"you withdraw {amount} USDT")
        self.bot.me.spot["USDT"][0] -= amount

    def lose_coins(self) -> None:
        """Coins leave without a trade. Nothing in the history that the bot reads explains it."""
        coin = self.dice.choice(COINS)
        quantity = self._some(coin)
        self.tell(f"{quantity} {coin} disappear")
        self.bot.me.spot[coin][0] -= quantity
        self.settle()
        self.switch_on_what_is_off()

    def switch_on_what_is_off(self) -> None:
        with self.bot.database() as db:
            off = db.scalars(select(StrategyPair).where(~StrategyPair.enabled)).all()
        for pair in off:
            self.tell(f"you switch {pair.symbol} on again")
            now = self.bot.clock.now

            def switch_on(db: Any, pair: StrategyPair = pair, now: Any = now) -> None:
                manage.switch_pair(db, now, "tester", pair.strategy_id, pair.symbol, enabled=True)

            self.bot.change(switch_on)

    def restart(self) -> None:
        self.tell("the engine starts again")
        self.bot.restart()

    def stop_for_a_while(self) -> None:
        bot, now = self.bot, self.bot.clock.now
        if self.dice.random() < 0.5:
            self.tell("you stop the bot, and start it again")
            bot.change(lambda db: state.stop(db, now, "tester", "You stopped it."))
        else:
            self.tell("you press the emergency stop, lift it and start again")
            bot.change(lambda db: state.emergency_stop(db, now, "tester"))
            self.settle()
            bot.change(lambda db: state.lift_emergency_stop(db, now, "tester"))
        bot.until(bot.next_run())
        self.settle()
        bot.start()

    def pause_a_strategy(self) -> None:
        bot, name = self.bot, self.dice.choice(list(PAIRS))
        self.tell(f"you pause {name} for an hour")
        number = bot.strategies[name]
        bot.change(lambda db: manage.pause(db, bot.clock.now, "tester", number))
        bot.until(bot.next_run())
        self.settle()
        bot.change(lambda db: manage.activate(db, bot.clock.now, "tester", number))

    # --- What the strategies want ---

    def signal(self) -> Callable[[Snapshot], Wish]:
        dice = self.dice
        chance, below, above = dice.random(), dice.uniform(0.005, 0.1), dice.uniform(0.005, 0.1)
        with_stop, with_take, part = dice.random() < 0.8, dice.random() < 0.6, dice.random()
        opens_long, completely = dice.random() < 0.5, dice.random() < 0.6

        def new(seen: Snapshot) -> Signal:
            under, over = float(seen.price.bid) * (1 - below), float(seen.price.ask) * (1 + above)
            if opens_long:
                stop, take, opens = under, over, Signal.open_long
            else:
                stop, take, opens = over, under, Signal.open_short
            return opens("now", stop if with_stop else None, take if with_take else None)

        def ends(positions: Sequence[OpenPosition]) -> list[Signal]:
            share = 1 if completely else max(round(part, 2), 0.01)
            return [Signal.close("enough", position, share) for position in positions]

        def decide(seen: Snapshot) -> Wish:
            chosen = seen.open_positions[: 1 + int(part * 3)]
            if chance < 0.5:
                return new(seen)
            if chance < 0.8 and chosen:
                return ends(chosen)
            if chance < 0.9:
                return [*ends(chosen), new(seen)]
            if chance < 0.94:
                raise StrategyProblem("It made a mistake.")
            return Signal.hold("wait")

        return decide


BUSY = {"sending", "unknown", "cancelling"}
# These have trades. The others are things that you did, or coins that are gone.
BY_ORDERS = {"signal", "stop-loss", "take-profit", "unprotected", "leftover"}
# In all stories together.
happened: Counter[str] = Counter()


# --- What has to be true after every hour ---


def assert_all_is_well(bot: Bot) -> None:
    exchange, me = bot.exchange, bot.me
    assert exchange.violations == []
    bot.assert_books_agree(COINS)
    orders = {order.id: order for order in bot.orders()}
    assert not [order for order in orders.values() if order.status in BUSY]

    # Every trade of the bot is booked exactly once.
    fills: list[Fill] = bot.all(Fill)
    booked = Counter((fill.symbol, fill.binance_trade_id) for fill in fills)
    assert set(booked.values()) <= {1}
    mine = {
        row["orderId"]
        for rows in me.orders.values()
        for row in rows
        if row["clientOrderId"].startswith("bnbot-")
    }
    traded = {
        (symbol, row["id"])
        for symbol, rows in me.trades.items()
        for row in rows
        if row["orderId"] in mine
    }
    waiting = {row["orderId"] for row in bot.placed()}
    assert traded == {
        (fill.symbol, fill.binance_trade_id) for fill in fills if fill.order_id is not None
    }, waiting

    closes: dict[int, list[PositionClose]] = defaultdict(list)
    for part in bot.closes():
        closes[part.position_id].append(part)
    placed = {row["clientOrderId"]: row for row in bot.placed()}
    positions = bot.positions()
    for position in positions:
        parts = closes[position.id]
        assert position.remaining == position.quantity - sum(part.quantity for part in parts)
        assert position.entry_left == position.entry_usdt - sum(part.entry_usdt for part in parts)
        assert position.realised_pnl == sum(part.realised_pnl for part in parts)
        assert position.side == "long" or position.stop_loss is not None
        waits = [o for o in orders.values() if o.position_id == position.id and o.status == "open"]
        assert all(order.client_order_id in placed for order in waits)
        exits = (("stop-loss", position.stop_loss), ("take-profit", position.take_profit))
        wanted = {kind for kind, price in exits if price is not None}
        if position.closed_at is not None or position.protection in ("none", "removed", "refused"):
            assert waits == []
        elif position.protection == "needed":
            assert position.protection_note is not None
        else:
            assert sorted(order.purpose for order in waits) == sorted(wanted)
        if position.closed_at is not None and {part.kind for part in parts} <= BY_ORDERS:
            result = _result_by_trades(position, orders, fills)
            assert position.realised_pnl == pytest.approx(result, abs=D("1e-9"))
    assert len(placed) == sum(order.status == "open" for order in orders.values())

    # The results of every strategy, by day, are those of its positions.
    days: list[StrategyDay] = bot.strategy_days()
    by_day: dict[tuple[int, str, str, object], Decimal] = defaultdict(Decimal)
    for position in positions:
        mine_is = position.strategy_id, position.symbol, position.side
        for part in closes[position.id]:
            by_day[*mine_is, part.closed_at.date()] += part.realised_pnl
    found = {(row.strategy_id, row.symbol, row.side, row.day): row for row in days}
    assert {key: row.realised_pnl for key, row in found.items() if row.realised_pnl} == {
        key: result for key, result in by_day.items() if result
    }
    today = bot.clock.now.date()
    won: dict[tuple[int, str, str, object], Decimal] = defaultdict(Decimal)
    for position in bot.positions(still_open=True):
        bid = exchange.books[position.symbol].bids[0][0]
        change = position.remaining * bid - position.entry_left
        key = position.strategy_id, position.symbol, position.side, today
        won[key] += change if position.side == "long" else -change
    assert {key: result for key, result in won.items() if result} == {
        key: row.unrealised_pnl for key, row in found.items() if key[3] == today and row.value_open
    }


def _result_by_trades(
    position: Position, orders: dict[int, OrderRecord], fills: list[Fill]
) -> Decimal:
    """Only from what the exchange said about every trade: what came in, and what went out."""

    def trades_of(order_id: int) -> list[Fill]:
        return [fill for fill in fills if fill.order_id == order_id]

    def came(fill: Fill) -> Decimal:
        in_coins = fill.fee_asset + "USDT" == fill.symbol
        return fill.quantity - (fill.fee if in_coins else 0)

    def paid(fill: Fill) -> Decimal:
        in_coins = fill.fee_asset + "USDT" == fill.symbol
        return fill.value_usdt + (0 if in_coins else fill.fee_usdt)

    closing = [
        fill
        for order in orders.values()
        if order.position_id == position.id
        for fill in trades_of(order.id)
    ]
    first = trades_of(position.order_id)
    long = position.side == "long"
    bought, sold = (first, closing) if long else (closing, first)
    brought = sum((fill.value_usdt - fill.fee_usdt for fill in sold), D(0))
    if long:
        # What was too small to sell left for what it had cost.
        cost, coins = sum(map(paid, bought), D(0)), sum(map(came, bought), D(0))
        return brought - cost * sum((fill.quantity for fill in sold), D(0)) / coins
    needed, cost = sum((fill.quantity for fill in sold), D(0)), D(0)
    for fill in sorted(bought, key=lambda fill: fill.id):
        # Those that are not needed any more are yours, for their part of the price.
        part = min(needed, came(fill))
        cost += paid(fill) * part / came(fill)
        needed -= part
    # A rest that is too small to buy back leaves for what it was sold for.
    everything = sum((fill.quantity for fill in sold), D(0))
    return brought * (everything - needed) / everything - cost


def assert_the_account_agrees(bot: Bot) -> None:
    """The pages about your account work everything out by themselves, from the history of Binance.
    So they come to the same results as the engine, for every order that closed something."""
    bot.read_account()
    bot.owner.assert_figures_balance(bot.me)
    if bot.me.uid in bot.exchange.pay_in_bnb:
        # The two can use another price for BNB.
        return
    found: dict[tuple[str | None, int | None], Decimal] = defaultdict(Decimal)
    for part in bot.all(LotDisposal):
        if part.kind in ("sale", "short"):
            found[part.symbol, part.order_id] += part.realised_pnl
    # When coins are gone without a trade, nobody knows whose they were. So from that hour on, the
    # two can say something else about this coin.
    symbols = {position.id: position.symbol for position in bot.positions()}
    gone: dict[str, datetime] = {}
    for close in bot.closes():
        if close.kind in ("missing", "fees"):
            gone.setdefault(symbols[close.position_id], close.closed_at - HOUR)
    for order in bot.orders():
        if order.realised_pnl is None:
            continue
        until = gone.get(order.symbol)
        if until is None or (order.finished_at is not None and order.finished_at < until):
            account = found[order.symbol, order.binance_order_id]
            assert account == pytest.approx(order.realised_pnl, abs=D("1e-9"))
            happened["compared with your account"] += 1


@pytest.mark.parametrize("number", NUMBERS)
def test_a_story(bot: Bot, number: int) -> None:
    umpire = Umpire(bot)
    story = Story(bot, random.Random(number), umpire)  # noqa: S311
    story.begin()
    try:
        for _ in range(HOURS):
            story.hour()
            assert umpire.broken == []
            assert_all_is_well(bot)
        assert_the_account_agrees(bot)
    except BaseException as problem:
        problem.add_note("\n".join(story.told[-60:]))
        raise
    happened.update(
        f"{order.position_side} {order.purpose}: {order.status}" for order in bot.orders()
    )
    side = {position.id: position.side for position in bot.positions()}
    happened.update(f"{side[part.position_id]} closed: {part.kind}" for part in bot.closes())
    happened.update(f"log: {entry.event}" for entry in bot.log())
    happened.update(f"trouble: {what}" for what in story.troubles)
    happened.update(
        f"size: {decision.limiting_rule}" if decision.approved else f"no: {decision.explanation}"
        for decision in bot.all(RiskDecision)
    )
    happened["stories"] += 1


def test_the_stories_were_wild_enough() -> None:
    """Otherwise they would prove nothing."""
    if "STORIES" in os.environ or happened["stories"] < len(NUMBERS):
        pytest.skip("Only the usual stories are counted, and only all of them together.")
    both = {
        "open: filled",
        "open: partly filled",
        "close: filled",
        "close: partly filled",
        "stop-loss: filled",
        "stop-loss: cancelled",
        "take-profit: cancelled",
        "closed: signal",
        "closed: stop-loss",
    }
    expected = {f"{side} {what}" for side in ("long", "short") for what in both}
    expected |= {"long open: never placed", "long closed: by hand", "long closed: missing"}
    expected |= {"compared with your account"}
    assert expected <= happened.keys(), sorted(happened.items())


def test_the_umpire_notices_a_broken_limit(bot: Bot) -> None:
    """Otherwise the stories above would prove nothing."""
    umpire = Umpire(bot)
    bot.set_limits()
    bot.add_strategy("A", budget="500")
    bot.start()
    bot.exchange.interfere = umpire.look
    # What the engine reads is wider than what the umpire was told.
    bot.limits = WIDE.tightened({"allocation_per_trade": "0.04", "max_open_positions": 1})
    bot.run(Signal.open_long("up"))
    assert len(umpire.broken) == 1
    assert "the allocation per trade" in umpire.broken[0]

    bot.me.spot["BTC"][0] = D("0.1")
    bot.add_strategy("B")
    bot.run(Signal.open_short("down", stop_loss=55000), name="B")
    assert len(umpire.broken) == 2
    assert "the allocation per trade" in umpire.broken[1]
