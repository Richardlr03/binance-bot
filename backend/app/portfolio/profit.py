"""Works out cost, profit and daily values from your history.

This is only arithmetic: it reads nothing and saves nothing. docs/decisions/0006-profit.md explains
the rules. Whatever happens changes both sides of one equation by the same amount, so it holds for
every day:

    value - net invested
        = realised + unrealised + rewards + gains on withdrawn coins - withdrawal fees
"""

from collections import defaultdict, deque
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from itertools import count
from typing import Literal

from app.portfolio.coins import MONEY, USDT
from app.portfolio.models import (
    DisposalKind,
    FigureGapKind,
    PriceSource,
    Role,
    TransactionType,
)

# One thing for another, at the same value. Everything else comes in or goes out by itself.
SWAPS = frozenset({"trade", "convert", "dust", "card purchase", "card sale", "p2p"})
# After money, these have the most certain prices.
MOST_TRADED = ("BTC", "ETH", "BNB")
# Binance sometimes lets you use coins before its record says that they came in. A deposit can be
# used before it is final, and interest is recorded once a day.
LATE_RECORD = timedelta(days=2)
# With less than this in the account, a few cents would look like a large gain or loss.
WORTH_COUNTING = Decimal(1)

DAY = timedelta(days=1)
NOTHING = Decimal(0)
ONE = Decimal(1)

# What one coin was worth in USDT at a moment. None when Binance had no price.
type PriceAt = Callable[[str, datetime], Decimal | None]


@dataclass(frozen=True, slots=True)
class Amount:
    """A signed amount of one coin, as in the ledger."""

    asset: str
    amount: Decimal
    role: Role
    entry_id: int | None = None

    @property
    def quantity(self) -> Decimal:
        return abs(self.amount)


@dataclass(frozen=True, slots=True)
class LedgerEvent:
    """A transaction, or a difference between your balance and what the records add up to."""

    type: TransactionType | Literal["difference"]
    occurred_at: datetime
    # In the order of the record. The coin that was bought or sold comes first.
    amounts: tuple[Amount, ...]
    transaction_id: int | None = None
    symbol: str | None = None
    order_id: int | None = None


@dataclass(slots=True)
class Lot:
    """Coins that came in together."""

    number: int
    asset: str
    transaction_id: int | None
    acquired_at: datetime
    quantity: Decimal
    cost: Decimal
    remaining: Decimal
    remaining_cost: Decimal


@dataclass(frozen=True, slots=True)
class Disposal:
    """Coins that left, from one lot. Without a lot, no record shows where they came from."""

    kind: DisposalKind
    asset: str
    occurred_at: datetime
    lot: Lot | None
    quantity: Decimal
    proceeds: Decimal
    fee: Decimal
    cost: Decimal
    transaction_id: int | None
    symbol: str | None
    order_id: int | None

    @property
    def gain(self) -> Decimal:
        return self.proceeds - self.fee - self.cost

    @property
    def held(self) -> timedelta | None:
        return self.occurred_at - self.lot.acquired_at if self.lot else None


@dataclass(frozen=True, slots=True)
class Position:
    """What you held of one coin at the end of a day."""

    quantity: Decimal
    price: Decimal | None
    cost: Decimal

    @property
    def value(self) -> Decimal:
        return self.quantity * (self.price or NOTHING)


@dataclass(slots=True)
class Totals:
    """Everything since the beginning of the history, in USDT."""

    put_in: Decimal = NOTHING
    taken_out: Decimal = NOTHING
    realised: Decimal = NOTHING
    rewards: Decimal = NOTHING
    withdrawn_gains: Decimal = NOTHING
    withdrawal_fees: Decimal = NOTHING
    trading_fees: Decimal = NOTHING
    trades: int = 0


@dataclass(slots=True)
class Day:
    """How things stood at the end of a day. The last day ends with the history, not at midnight."""

    day: date
    totals: Totals
    positions: dict[str, Position]
    value: Decimal
    unrealised: Decimal
    growth_index: Decimal
    complete: bool = True


@dataclass(frozen=True, slots=True)
class Gap:
    """Something that is missing. It changes the figures from that day on, or until `to_day`."""

    kind: FigureGapKind
    asset: str
    from_day: date
    to_day: date | None = None
    quantity: Decimal | None = None


@dataclass(frozen=True)
class Results:
    # For each ledger entry: what it was worth, with the same sign, and how that is known.
    values: dict[int, tuple[Decimal, PriceSource]]
    lots: list[Lot]
    disposals: list[Disposal]
    days: list[Day]
    gaps: list[Gap]


def work_out(
    events: Iterable[LedgerEvent],
    price_at: PriceAt,
    price_now: Mapping[str, Decimal | None],
    until: datetime,
) -> Results:
    """Expects everything up to `until`, in the order in which it happened.

    The day of `until` is not over yet, so it uses the prices of now.
    """
    books = _Books(price_at)
    today = _day_of(until)
    days: list[Day] = []
    for day, happened in _by_day(events, today):
        for event in happened:
            books.add(event)
        prices = (
            price_now
            if day == today
            else {coin: price_at(coin, end_of(day)) for coin in books.coins() if coin != USDT}
        )
        days.append(books.close(day, prices, days[-1] if days else None))
    gaps = [*books.gaps(), *_without_price(days)]
    for each in days:
        each.complete = not any(
            gap.from_day <= each.day and (gap.to_day is None or each.day <= gap.to_day)
            for gap in gaps
        )
    return Results(books.values, books.lots, books.disposals, days, gaps)


def grow(
    index: Decimal, before: Decimal, put_in: Decimal, taken_out: Decimal, after: Decimal
) -> Decimal:
    """The growth index after a day with this value before and after it.

    What was put in counts as if it was there all day, and what was taken out as if it stayed until
    the end. So neither of them is a gain or a loss.
    """
    working = before + put_in
    return index * (after + taken_out) / working if working >= WORTH_COUNTING else index


def end_of(day: date) -> datetime:
    return datetime.combine(day, time(), UTC) + DAY


def _day_of(moment: datetime) -> date:
    return moment.astimezone(UTC).date()


def _by_day(
    events: Iterable[LedgerEvent], last: date
) -> Iterator[tuple[date, Sequence[LedgerEvent]]]:
    """Every day from the first one with an event, also those without any."""
    left = deque(events)
    if not left:
        return
    day = _day_of(left[0].occurred_at)
    while day <= last:
        today = []
        while left and _day_of(left[0].occurred_at) == day:
            today.append(left.popleft())
        yield day, today
        day += DAY


def _without_price(days: Iterable[Day]) -> list[Gap]:
    """Periods in which you held a coin that had no price."""
    found: list[Gap] = []
    since: dict[str, date] = {}
    last = date.min
    for each in days:
        without = {coin for coin, held in each.positions.items() if held.price is None}
        found += [
            Gap("no price", coin, since.pop(coin), last) for coin in sorted(since.keys() - without)
        ]
        for coin in without:
            since.setdefault(coin, each.day)
        last = each.day
    return found + [Gap("no price", coin, first, last) for coin, first in sorted(since.items())]


@dataclass(slots=True)
class _Held:
    quantity: Decimal = NOTHING
    cost: Decimal = NOTHING


@dataclass(slots=True)
class _Missing:
    """Coins that you used, although no record says where they came from."""

    asset: str
    used_at: datetime
    # Becomes less when a late record explains some of them.
    quantity: Decimal


class _Books:
    """What you own, what it cost, and what came in and went out so far."""

    def __init__(self, price_at: PriceAt) -> None:
        self.values: dict[int, tuple[Decimal, PriceSource]] = {}
        self.lots: list[Lot] = []
        self.disposals: list[Disposal] = []
        self._price_at = price_at
        self._totals = Totals()
        self._held: dict[str, _Held] = {}
        self._numbers = count(1)
        # For each coin the lots that are not used up yet, the oldest first.
        self._open: dict[str, deque[Lot]] = defaultdict(deque)
        self._missing: list[_Missing] = []
        # Those of them that a late record can still explain.
        self._recently_missing: dict[str, deque[_Missing]] = defaultdict(deque)
        # For each coin the first day on which it came or went without a known value.
        self._without_value: dict[str, date] = {}
        self._orders: set[tuple[str | None, int]] = set()

    def coins(self) -> list[str]:
        return sorted(self._held)

    def add(self, event: LedgerEvent) -> None:
        if event.type == "difference":
            for item in event.amounts:
                self._correct(event, item)
        elif event.type in SWAPS:
            for amounts in _each_swap(event):
                self._swap(event, amounts)
        else:
            for item in event.amounts:
                self._come_or_go(event, item)
        if event.type == "convert" or (event.type == "trade" and self._is_new_order(event)):
            self._totals.trades += 1

    def close(self, day: date, prices: Mapping[str, Decimal | None], before: Day | None) -> Day:
        positions = {
            coin: Position(held.quantity, ONE if coin == USDT else prices.get(coin), held.cost)
            for coin, held in sorted(self._held.items())
        }
        value = sum((position.value for position in positions.values()), NOTHING)
        cost = sum((position.cost for position in positions.values()), NOTHING)
        totals = replace(self._totals)
        index, value_before, earlier = ONE, NOTHING, Totals()
        if before is not None:
            index, value_before, earlier = before.growth_index, before.value, before.totals
        put_in, taken_out = totals.put_in - earlier.put_in, totals.taken_out - earlier.taken_out
        return Day(
            day,
            totals,
            positions,
            value=value,
            unrealised=value - cost,
            growth_index=grow(index, value_before, put_in, taken_out, value),
        )

    def gaps(self) -> list[Gap]:
        missing: dict[tuple[date, str], Decimal] = defaultdict(Decimal)
        for coins in self._missing:
            if coins.quantity:
                missing[_day_of(coins.used_at), coins.asset] += coins.quantity
        return [
            *(
                Gap("missing coins", coin, day, quantity=quantity)
                for (day, coin), quantity in missing.items()
            ),
            *(Gap("no value", coin, day) for coin, day in self._without_value.items()),
        ]

    def _is_new_order(self, event: LedgerEvent) -> bool:
        if event.order_id is None:
            return True
        order = event.symbol, event.order_id
        is_new = order not in self._orders
        self._orders.add(order)
        return is_new

    # --- What something was worth ---

    def _price(self, asset: str, moment: datetime) -> Decimal | None:
        return ONE if asset == USDT else self._price_at(asset, moment)

    def _market_value(self, event: LedgerEvent, item: Amount) -> Decimal:
        """Nothing when there was no price. That is noted, so the figures say so."""
        price = self._price(item.asset, event.occurred_at)
        if price is None:
            self._without_value.setdefault(item.asset, _day_of(event.occurred_at))
            return NOTHING
        self._note_value(item, item.quantity * price, "price")
        return item.quantity * price

    def _note_value(self, item: Amount, value: Decimal, source: PriceSource) -> None:
        if item.entry_id is not None:
            signed = value if item.amount > 0 else -value
            self.values[item.entry_id] = signed, "usdt" if item.asset == USDT else source

    # --- Something that comes in or goes out by itself ---

    def _come_or_go(self, event: LedgerEvent, item: Amount) -> None:
        if item.role == "moved":
            return  # Between your own wallets.
        value = self._market_value(event, item)
        if item.amount > 0:
            if event.type == "reward":
                self._totals.rewards += value
            else:
                self._totals.put_in += value
            quantity = self._explain_missing(event, item, value)
            if quantity:
                self._receive(event, item.asset, quantity, value * quantity / item.quantity)
        elif event.type in {"reward", "earn"}:
            # A reward that was taken back, for example when you leave Simple Earn early.
            self._totals.rewards -= value
            self._dispose(event, "reward", item, value)
        elif item.role == "fee":
            self._totals.withdrawal_fees += value
            self._dispose(event, "withdrawal fee", item, value)
        else:
            self._totals.taken_out += value
            self._dispose(event, "withdrawal", item, value)

    def _explain_missing(self, event: LedgerEvent, item: Amount, value: Decimal) -> Decimal:
        """How many of these coins are new. The others were used before this record says so."""
        recently, left = self._recently_missing[item.asset], item.quantity
        while recently and left:
            coins = recently[0]
            if event.occurred_at - coins.used_at <= LATE_RECORD:
                explained = min(coins.quantity, left)
                # They counted as put in when you used them, and must not count twice.
                self._totals.put_in -= value * explained / item.quantity
                coins.quantity -= explained
                left -= explained
                if coins.quantity:
                    break
            recently.popleft()
        return left

    def _correct(self, event: LedgerEvent, item: Amount) -> None:
        """Makes the quantity of a coin the same as on Binance."""
        # Missing coins counted as put in when you used them, so this much is corrected already.
        known = sum(
            (coins.quantity for coins in self._missing if coins.asset == item.asset), NOTHING
        )
        amount = item.amount - known
        if not amount:
            return
        rest = Amount(item.asset, amount, "received" if amount > 0 else "given")
        value = self._market_value(event, rest)
        if amount > 0:
            self._totals.put_in += value
            self._receive(event, rest.asset, rest.quantity, value)
        else:
            self._totals.taken_out += value
            self._dispose(event, "withdrawal", rest, value)

    # --- One coin for another ---

    def _swap(self, event: LedgerEvent, amounts: Sequence[Amount]) -> None:
        given, received = _the_one(amounts, "given"), _the_one(amounts, "received")
        # Money that was paid from or to somewhere else never was in your balance.
        outside = {item.asset for item in amounts if item.role in {"paid in", "paid out"}}
        value = self._value_of_swap(event, given, received, outside)
        unit_values = {item.asset: value / item.quantity for item in (given, received) if item}
        fees = [
            (item, self._worth(event, item, unit_values)) for item in amounts if item.role == "fee"
        ]
        all_fees = sum((worth for _, worth in fees), NOTHING)
        self._totals.trading_fees += all_fees
        for item in amounts:
            if item.role == "paid in":
                self._totals.put_in += self._worth(event, item, unit_values)
            elif item.role == "paid out":
                self._totals.taken_out += self._worth(event, item, unit_values)

        # The fees of a purchase are part of its cost, and those of a sale lower its result.
        is_purchase = _is_purchase(amounts[0], given, received)
        if given:
            sale_fees = NOTHING if is_purchase else all_fees
            is_outside = given.asset in outside
            self._dispose(event, "sale", given, value, sale_fees, is_outside=is_outside)
        quantity, cost = received.quantity if received else NOTHING, value
        paid_apart = []
        for fee, worth in fees:
            if received and fee.asset == received.asset and fee.quantity < quantity:
                # It was taken off what came in, so these coins never arrived.
                quantity -= fee.quantity
                cost -= NOTHING if is_purchase else worth
            else:
                cost += worth if is_purchase else NOTHING
                paid_apart.append((fee, worth))
        if received and received.asset not in outside:
            self._receive(event, received.asset, quantity, cost)
        for fee, worth in paid_apart:
            self._dispose(event, "fee", fee, worth, is_outside=fee.asset in outside)

    def _value_of_swap(
        self,
        event: LedgerEvent,
        given: Amount | None,
        received: Amount | None,
        outside: Iterable[str],
    ) -> Decimal:
        """Both sides are worth the same, so the side with the most certain price decides."""
        if given is None or received is None:
            return NOTHING  # So little that Binance rounded the other side to nothing.
        first, second = sorted((given, received), key=_uncertainty)
        for item, other in ((first, second), (second, first)):
            price = self._price(item.asset, event.occurred_at)
            if price is not None:
                value = item.quantity * price
                self._note_value(item, value, "price")
                self._note_value(other, value, "trade")
                return value
        for item in (given, received):
            self._without_value.setdefault(item.asset, _day_of(event.occurred_at))
        # Then it counts as worth what the given coins had cost, without a gain or a loss.
        return NOTHING if given.asset in outside else self._cost_of_oldest(given)

    def _worth(
        self, event: LedgerEvent, item: Amount, unit_values: Mapping[str, Decimal]
    ) -> Decimal:
        """An amount in one of the two coins of a swap has the price of that swap."""
        if item.asset not in unit_values:
            return self._market_value(event, item)
        value = item.quantity * unit_values[item.asset]
        self._note_value(item, value, "trade")
        return value

    # --- Lots ---

    def _receive(self, event: LedgerEvent, asset: str, quantity: Decimal, cost: Decimal) -> None:
        lot = Lot(
            next(self._numbers),
            asset,
            event.transaction_id,
            event.occurred_at,
            quantity,
            cost,
            remaining=quantity,
            remaining_cost=cost,
        )
        self._open[asset].append(lot)
        # USDT always costs what it is worth, so its lots tell nothing.
        if asset != USDT:
            self.lots.append(lot)
        held = self._held.setdefault(asset, _Held())
        held.quantity += quantity
        held.cost += cost

    def _dispose(
        self,
        event: LedgerEvent,
        kind: DisposalKind,
        item: Amount,
        proceeds: Decimal,
        fee: Decimal = NOTHING,
        *,
        is_outside: bool = False,
    ) -> None:
        parts: Iterable[tuple[Lot | None, Decimal, Decimal]]
        if is_outside:
            # Money that never was in your balance cost exactly what it was worth.
            parts = [(None, item.quantity, proceeds)]
        else:
            parts = self._take_oldest(event, item, proceeds)
        for lot, quantity, cost in parts:
            disposal = Disposal(
                kind,
                item.asset,
                event.occurred_at,
                lot,
                quantity,
                proceeds * quantity / item.quantity,
                fee * quantity / item.quantity,
                cost,
                event.transaction_id,
                event.symbol,
                event.order_id,
            )
            if kind in {"withdrawal", "withdrawal fee"}:
                self._totals.withdrawn_gains += disposal.gain
            else:
                self._totals.realised += disposal.gain
            if disposal.gain or not (is_outside or item.asset == USDT):
                self.disposals.append(disposal)

    def _take_oldest(
        self, event: LedgerEvent, item: Amount, worth: Decimal
    ) -> Iterator[tuple[Lot | None, Decimal, Decimal]]:
        """From which lot, how many coins, and what they had cost."""
        lots, left = self._open[item.asset], item.quantity
        while left and lots:
            lot = lots[0]
            quantity = min(left, lot.remaining)
            cost = lot.remaining_cost * quantity / lot.remaining
            lot.remaining -= quantity
            lot.remaining_cost -= cost
            if not lot.remaining:
                lots.popleft()
            held = self._held[item.asset]
            held.quantity -= quantity
            held.cost -= cost
            if not held.quantity:
                del self._held[item.asset]
            left -= quantity
            yield lot, quantity, cost
        if left:
            # Nobody can use more than they have, so the record of how these came in is missing.
            # They count as put in right now, which makes neither a gain nor a loss.
            cost = worth * left / item.quantity
            self._totals.put_in += cost
            missing = _Missing(item.asset, event.occurred_at, left)
            self._missing.append(missing)
            self._recently_missing[item.asset].append(missing)
            yield None, left, cost

    def _cost_of_oldest(self, item: Amount) -> Decimal:
        cost, left = NOTHING, item.quantity
        for lot in self._open[item.asset]:
            quantity = min(left, lot.remaining)
            cost += lot.remaining_cost * quantity / lot.remaining
            left -= quantity
        found = item.quantity - left
        return cost * item.quantity / found if found else NOTHING


def _each_swap(event: LedgerEvent) -> list[list[Amount]]:
    """Small balances are turned into another coin together, but each of them is a swap."""
    if event.type != "dust":
        return [list(event.amounts)]
    swaps: list[list[Amount]] = []
    for item in event.amounts:
        if item.role == "given" or not swaps:
            swaps.append([])
        swaps[-1].append(item)
    return swaps


def _the_one(amounts: Iterable[Amount], role: Role) -> Amount | None:
    found = [item for item in amounts if item.role == role]
    if len(found) > 1:
        raise ValueError(f"A swap has more than one amount that was {role}.")
    return found[0] if found else None


def _is_purchase(first: Amount, given: Amount | None, received: Amount | None) -> bool:
    """USDT costs what it is worth, so fees can never be part of its cost."""
    if received is None or received.asset == USDT:
        return False
    return first.role == "received" or (given is not None and given.asset == USDT)


def _uncertainty(item: Amount) -> int:
    """Whose price says best what a swap was worth: USDT, other money, then the largest coins."""
    if item.asset == USDT:
        return 0
    if item.asset in MONEY:
        return 1
    return 2 + (MOST_TRADED.index(item.asset) if item.asset in MOST_TRADED else len(MOST_TRADED))
