"""Long made-up stories: signals, jumping prices, trades by hand, lost answers and crashes.

An umpire looks at every order the moment it leaves the bot. It works out your limits by itself,
from what the account at the exchange really holds, and not from what the bot believes. After every
hour the records have to agree with the exchange. The same number always tells the same story.
"""

import os
import random
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import ROUND_DOWN, Decimal
from typing import Any

import httpx2
import pytest
from sqlalchemy import select

from app.engine import manage, state
from app.engine.models import (
    BotState,
    Buy,
    BuyClose,
    DailyRisk,
    Fill,
    OrderRecord,
    RiskDecision,
    StrategyDay,
    StrategyPair,
    StrategyVersion,
)
from app.risk.limits import Limits
from app.strategies.interface import Signal, Snapshot
from app.strategies.process import StrategyProblem
from bot import WIDE, Bot
from exchange import BOTH, ORDER, Crash, Lost

D = Decimal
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
                if order.purpose in ("buy", "sell"):
                    self._expect(bot_state.status == "running", "the bot is running", params)
                if order.purpose == "buy":
                    self._look_at_buy(db, order)
                elif order.purpose == "sell":
                    self._look_at_sale(db, order)
                else:
                    self._look_at_exit(db, order)

    def _expect(self, true: bool, what: str, about: Any) -> None:
        if not true:
            self.broken.append(f"not true: {what}. {about}")

    def _look_at_buy(self, db: Any, order: OrderRecord) -> None:
        bot, me, exchange = self.bot, self.bot.me, self.bot.exchange
        version = _version(db, order.strategy_id)
        limits = bot.limits.tightened(version.risk_limits)
        assert order.limit_price is not None
        fee = exchange.fee
        cost = order.requested_quantity * order.limit_price * (1 + fee)
        enabled = select(StrategyPair.symbol).where(StrategyPair.enabled)
        open_buys = list(db.scalars(select(Buy).where(Buy.closed_at.is_(None))))
        counts = {*db.scalars(enabled), *(buy.symbol for buy in open_buys)}
        bids = {symbol: exchange.books[symbol].bids[0][0] for symbol in counts}
        worth = {
            symbol: me.total(symbol.removesuffix("USDT")) * bid for symbol, bid in bids.items()
        }
        free, equity = me.spot["USDT"][0], me.total("USDT") + sum(worth.values())
        ask = exchange.books[order.symbol].asks[0][0]

        def expect(true: bool, what: str) -> None:
            self._expect(true, what, f"{order.symbol} {order.requested_quantity} for {cost}")

        expect(cost <= free * limits.allocation_per_trade, "the allocation per trade")
        expect(free - cost >= limits.min_cash_reserve, "the cash reserve")
        expect(worth[order.symbol] + cost <= equity * limits.max_per_coin, "the most per coin")
        expect(sum(worth.values()) + cost <= equity * limits.max_exposure, "the exposure")
        others = sum(value > 5 for symbol, value in worth.items() if symbol != order.symbol)
        expect(others + 1 <= limits.max_open_positions, "the open positions")
        expect(order.limit_price <= ask * (1 + limits.max_slippage), "the slippage")
        if version.budget_usdt is not None:
            used = sum(b.cost_left for b in open_buys if b.strategy_id == order.strategy_id)
            expect(used + cost <= version.budget_usdt, "the budget")
        if order.then_stop_loss is not None:
            kept = order.requested_quantity * order.then_stop_loss
            kept *= (1 - limits.max_slippage) * (1 - fee)
            expect(cost - kept <= equity * limits.risk_per_trade, "the risk per trade")
        today = db.scalars(select(DailyRisk).order_by(DailyRisk.day.desc()).limit(1)).one()
        expect(today.day == bot.clock.now.date(), "it is about today")
        lost = -today.lowest_pnl
        expect(lost < today.base_equity * limits.max_daily_loss, "the daily loss")

    def _look_at_sale(self, db: Any, order: OrderRecord) -> None:
        coin = order.symbol.removesuffix("USDT")
        owned = self.bot.me.total(coin)
        parts = {part["buy"]: D(part["quantity"]) for part in order.closes}
        buys = list(db.scalars(select(Buy).where(Buy.symbol == order.symbol, Buy.remaining > 0)))
        bought = sum((buy.remaining for buy in buys), D(0))
        protected = self.bot.limits.protected.get(coin, D(0))
        others = order.requested_quantity - sum(parts.values())

        def expect(true: bool, what: str) -> None:
            self._expect(true, what, f"{order.symbol} {order.requested_quantity} of {owned}")

        mine = {buy.id: buy.remaining for buy in buys if buy.strategy_id == order.strategy_id}
        expect(parts.keys() <= mine.keys(), "it only closes its own buys")
        expect(all(part <= mine.get(number, 0) for number, part in parts.items()), "not too much")
        expect(owned - order.requested_quantity >= protected, "the protected amount")
        expect(others <= max(owned - bought - protected, D(0)), "the buys of other strategies")

    def _look_at_exit(self, db: Any, order: OrderRecord) -> None:
        [part] = order.closes
        buy = db.get(Buy, part["buy"])
        left = buy.remaining
        self._expect(buy.strategy_id == order.strategy_id, "it belongs to its strategy", left)
        self._expect(
            order.requested_quantity == left.quantize(D("0.00001"), ROUND_DOWN),
            "it is for what is left of the buy",
            f"{order.purpose} for {order.requested_quantity} of {left}",
        )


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
        bot.me.set_funds(USDT="10000", BTC="0.06", ETH="0.5", BNB="3")
        if dice.random() < 0.3:
            bot.exchange.pay_in_bnb.add(bot.me.uid)
            self.tell("fees are paid in BNB")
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
                    self.sell_what_the_bot_bought,
                ],
                weights=[3, 2, 2, 2, 2, 2, 1, 1, 1, 2],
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
        closed = {close.kind for close in self.bot.closes()}
        waiting = self.bot.placed("LIMIT_MAKER")
        if self.hours > 3 and "take-profit" not in closed and waiting:
            nearest = min(waiting, key=lambda row: D(row["price"]))
            self.tell(f"{nearest['symbol']} reaches a take-profit, {nearest['price']}")
            self.bot.exchange.move(nearest["symbol"], nearest["price"])
        elif self.hours > 6 and "by hand" not in closed:
            for coin in sorted({buy.symbol for buy in self.bot.buys(still_open=True)})[:1]:
                self.sell_what_the_bot_bought(coin.removesuffix("USDT"))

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
            if now.account.get("short"):
                # The sync program finds out why coins are missing.
                self._until_trouble = None
                bot.owner.work()
            busy = any(order.finished_at is None for order in bot.orders() if order.status in BUSY)
            if not busy and now.trouble is None and not now.account.get("short"):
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

    def lose_coins(self) -> None:
        """Coins leave without a trade. Nothing in the history that the bot reads explains it."""
        coin = self.dice.choice(COINS)
        quantity = self._some(coin)
        self.tell(f"{quantity} {coin} disappear")
        self.bot.me.spot[coin][0] -= quantity
        self.settle()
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

    def signal(self) -> Callable[[Snapshot], Signal]:
        dice = self.dice
        chance, below, above = dice.random(), dice.uniform(0.005, 0.1), dice.uniform(0.005, 0.1)
        with_stop, with_take, part = dice.random() < 0.7, dice.random() < 0.6, dice.random()
        certain = dice.random() < 0.5

        def decide(seen: Snapshot) -> Signal:
            if chance < 0.5:
                return Signal.buy(
                    "up",
                    stop_loss=float(seen.price.bid) * (1 - below) if with_stop else None,
                    take_profit=float(seen.price.ask) * (1 + above) if with_take else None,
                )
            if chance < 0.8 and certain and seen.open_buys:
                chosen = [buy.id for buy in seen.open_buys[: 1 + int(part * 3)]]
                return Signal.sell("these", buys=chosen)
            if chance < 0.8:
                return Signal.sell("some", fraction=max(round(part, 2), 0.01))
            if chance < 0.85:
                raise StrategyProblem("It made a mistake.")
            return Signal.hold("wait")

        return decide


BUSY = {"sending", "unknown", "cancelling"}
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

    closes: dict[int, list[BuyClose]] = defaultdict(list)
    for close in bot.closes():
        closes[close.buy_id].append(close)
    placed = {row["clientOrderId"]: row for row in bot.placed()}
    for buy in bot.buys():
        parts = closes[buy.id]
        assert buy.remaining == buy.quantity - sum(part.quantity for part in parts)
        assert buy.cost_left == buy.cost_usdt - sum(part.cost_usdt for part in parts)
        assert buy.realised_pnl == sum(part.realised_pnl for part in parts)
        waits = [o for o in orders.values() if o.buy_id == buy.id and o.status == "open"]
        assert all(order.client_order_id in placed for order in waits)
        wanted = {
            kind
            for kind, price in (("stop-loss", buy.stop_loss), ("take-profit", buy.take_profit))
            if price is not None
        }
        if buy.closed_at is not None or buy.protection in ("none", "removed", "refused"):
            assert waits == []
        elif buy.protection == "needed":
            assert buy.protection_note is not None
        else:
            assert sorted(order.purpose for order in waits) == sorted(wanted)
    assert len(placed) == sum(order.status == "open" for order in orders.values())

    # The results of every strategy, by day, are those of its buys.
    days: list[StrategyDay] = bot.strategy_days()
    by_day: Counter[tuple[int, str, object]] = Counter()
    for buy in bot.buys():
        for part in closes[buy.id]:
            by_day[buy.strategy_id, buy.symbol, part.closed_at.date()] += part.realised_pnl  # type: ignore[assignment]
    found = {(row.strategy_id, row.symbol, row.day): row for row in days}
    assert {key: row.realised_pnl for key, row in found.items() if row.realised_pnl} == {
        key: result for key, result in by_day.items() if result
    }
    today = bot.clock.now.date()
    for strategy_id in bot.strategies.values():
        for symbol in PAIRS["A"]:
            bid = exchange.books[symbol].bids[0][0]
            still_open = [
                buy
                for buy in bot.buys(still_open=True)
                if (buy.strategy_id, buy.symbol) == (strategy_id, symbol)
            ]
            worth = sum((buy.remaining * bid - buy.cost_left for buy in still_open), D(0))
            row = found.get((strategy_id, symbol, today))
            assert (row.unrealised_pnl if row else 0) == round(worth, 18)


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
    except BaseException as problem:
        problem.add_note("\n".join(story.told[-60:]))
        raise
    happened.update(f"order: {order.purpose}, {order.status}" for order in bot.orders())
    happened.update(f"closed: {close.kind}" for close in bot.closes())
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
    expected = {
        "order: buy, filled",
        "order: buy, partly filled",
        "order: buy, never placed",
        "order: sell, filled",
        "order: sell, partly filled",
        "order: stop-loss, filled",
        "order: take-profit, filled",
        "order: stop-loss, cancelled",
        "closed: signal",
        "closed: stop-loss",
        "closed: take-profit",
        "closed: by hand",
        "closed: missing",
    }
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
    bot.run(Signal.buy("up"))
    assert len(umpire.broken) == 1
    assert "the allocation per trade" in umpire.broken[0]
