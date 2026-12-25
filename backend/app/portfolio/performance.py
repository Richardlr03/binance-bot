"""What your portfolio is worth, and how that went. It only reads what the sync program worked out.

"Latest" is your portfolio as of the last sync, with prices of a few seconds ago.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from itertools import groupby
from typing import Literal

from sqlalchemy import exists, func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from app.portfolio.models import (
    BalanceDifference,
    ExchangeAccount,
    FigureGap,
    Figures,
    PortfolioSnapshot,
    Price,
    SnapshotAsset,
)
from app.portfolio.prices import load_current
from app.portfolio.profit import grow

type Unit = Literal["day", "week", "month", "year"]

NOTHING, ONE = Decimal(0), Decimal(1)
DAY = timedelta(days=1)
# The part of your portfolio from which on a difference with your balances is worth mentioning.
MATTERS = Decimal("0.001")


@dataclass(frozen=True)
class Period:
    """Both days belong to it."""

    first: date
    last: date

    @property
    def begin(self) -> datetime:
        return datetime.combine(self.first, time(), UTC)

    @property
    def end(self) -> datetime:
        """The first moment after it."""
        return datetime.combine(self.last, time(), UTC) + DAY


@dataclass(frozen=True)
class Held:
    """A coin that you have."""

    asset: str
    quantity: Decimal
    # Empty when Binance has no price for it. Then it counts as nothing.
    price: Decimal | None
    value: Decimal
    # Without what open shorts got for the coins that they sold.
    cost: Decimal
    share: Decimal
    # How many coins that is, and how much they got. They are not in the quantity.
    in_shorts: Decimal = NOTHING
    shorts_entry: Decimal = NOTHING

    @property
    def unrealised(self) -> Decimal:
        """Also what the open shorts would win or lose."""
        return self.value - self.cost


@dataclass(frozen=True)
class Latest:
    day: PortfolioSnapshot
    prices_at: datetime
    # The most valuable first.
    coins: list[Held]


def latest(db: Session, account: ExchangeAccount) -> Latest | None:
    """None until the figures were worked out for the first time."""
    state = db.get(Figures, account.id)
    recent = db.scalars(
        select(PortfolioSnapshot)
        .where(PortfolioSnapshot.account_id == account.id)
        .order_by(PortfolioSnapshot.day.desc())
        .limit(2)
    ).all()
    if state is None or state.as_of is None or not recent:
        return None
    last = recent[0]
    newer = {
        asset: row for asset, row in load_current(db, account.kind).items() if row.at >= state.as_of
    }
    prices_at = max((row.at for row in newer.values()), default=state.as_of)
    held = db.scalars(
        select(SnapshotAsset).where(
            SnapshotAsset.account_id == account.id, SnapshotAsset.day == last.day
        )
    ).all()
    prices = {row.asset: newer[row.asset].usdt if row.asset in newer else row.price for row in held}
    values = {row.asset: row.quantity * (prices[row.asset] or NOTHING) for row in held}
    value = sum(values.values(), NOTHING)
    coins = [
        Held(
            row.asset,
            row.quantity,
            prices[row.asset],
            values[row.asset],
            row.cost,
            values[row.asset] / value if value else NOTHING,
            row.in_shorts,
            row.shorts_entry,
        )
        for row in held
    ]
    coins.sort(key=lambda coin: (-coin.value, coin.asset))

    today = max(prices_at.astimezone(UTC).date(), last.day)
    before = last if today > last.day else recent[1] if len(recent) > 1 else beginning()
    records_are_missing = db.scalar(
        select(exists().where(FigureGap.account_id == account.id, FigureGap.kind != "no price"))
    )
    # Never saved. The next sync does that, with everything that happened until then.
    day = PortfolioSnapshot(
        account_id=account.id,
        day=today,
        value=value,
        put_in=last.put_in,
        taken_out=last.taken_out,
        realised=last.realised,
        unrealised=value - sum((coin.cost for coin in coins), NOTHING),
        rewards=last.rewards,
        withdrawn_gains=last.withdrawn_gains,
        withdrawal_fees=last.withdrawal_fees,
        trading_fees=last.trading_fees,
        trades=last.trades,
        growth_index=grow(
            before.growth_index,
            before.value,
            last.put_in - before.put_in,
            last.taken_out - before.taken_out,
            value,
        ),
        complete=not records_are_missing and None not in prices.values(),
    )
    return Latest(day, prices_at, coins)


@dataclass(frozen=True)
class Mismatch:
    """Your history leads to other amounts than you have. The figures count that as put in or
    taken out, so your profit can be wrong by as much.
    """

    # The most valuable difference first.
    coins: list[str]
    value: Decimal


def mismatch(db: Session, account: ExchangeAccount, now: Latest) -> Mismatch | None:
    """Only when it matters. The Portfolio page lists even the smallest difference."""
    differences = db.execute(
        select(BalanceDifference.asset, func.abs(BalanceDifference.difference)).where(
            BalanceDifference.account_id == account.id, BalanceDifference.difference != 0
        )
    ).all()
    prices = {coin.asset: coin.price or NOTHING for coin in now.coins}
    # Of coins that you do not have, only an older price is known, from when they were traded.
    gone = [asset for asset, _ in differences if asset not in prices]
    older = db.execute(
        select(Price.asset, Price.usdt)
        .ext(distinct_on(Price.asset))
        .where(Price.account_kind == account.kind, Price.asset.in_(gone), Price.usdt.is_not(None))
        .order_by(Price.asset, Price.at.desc())
    )
    prices |= {asset: price or NOTHING for asset, price in older}
    worth = {asset: amount * prices.get(asset, NOTHING) for asset, amount in differences}
    value = sum(worth.values(), NOTHING)
    if not value or value < now.day.value * MATTERS:
        return None
    return Mismatch(sorted(filter(worth.get, worth), key=lambda coin: -worth[coin]), value)


def beginning() -> PortfolioSnapshot:
    """How things stood before the history began."""
    amounts = (
        "value put_in taken_out realised unrealised rewards withdrawn_gains withdrawal_fees "
        "trading_fees"
    )
    zeros = dict.fromkeys(amounts.split(), NOTHING)
    return PortfolioSnapshot(**zeros, trades=0, growth_index=ONE, complete=True)


def saved_days(db: Session, account_id: int) -> Sequence[PortfolioSnapshot]:
    """The oldest first. The last one is as of the last sync."""
    return db.scalars(
        select(PortfolioSnapshot)
        .where(PortfolioSnapshot.account_id == account_id)
        .order_by(PortfolioSnapshot.day)
    ).all()


def all_days(db: Session, account_id: int, now: Latest) -> list[PortfolioSnapshot]:
    """The last one has the latest prices."""
    return [*(day for day in saved_days(db, account_id) if day.day < now.day.day), now.day]


def net_invested(day: PortfolioSnapshot) -> Decimal:
    return day.put_in - day.taken_out


def overall_return(day: PortfolioSnapshot) -> Decimal:
    """All profit since the beginning, compared with all money that was ever put in."""
    return (day.value - net_invested(day)) / day.put_in if day.put_in else NOTHING


# --- What happened in a period ---


@dataclass(frozen=True)
class Change:
    """The difference between two days."""

    put_in: Decimal
    taken_out: Decimal
    realised: Decimal
    unrealised: Decimal
    rewards: Decimal
    withdrawn_gains: Decimal
    withdrawal_fees: Decimal
    trading_fees: Decimal
    trades: int
    # Without the effect of deposits and withdrawals. 0.05 is 5%.
    growth: Decimal

    @property
    def profit(self) -> Decimal:
        return (
            self.realised
            + self.unrealised
            + self.rewards
            + self.withdrawn_gains
            - self.withdrawal_fees
        )


def change(before: PortfolioSnapshot, after: PortfolioSnapshot) -> Change:
    return Change(
        put_in=after.put_in - before.put_in,
        taken_out=after.taken_out - before.taken_out,
        realised=after.realised - before.realised,
        unrealised=after.unrealised - before.unrealised,
        rewards=after.rewards - before.rewards,
        withdrawn_gains=after.withdrawn_gains - before.withdrawn_gains,
        withdrawal_fees=after.withdrawal_fees - before.withdrawal_fees,
        trading_fees=after.trading_fees - before.trading_fees,
        trades=after.trades - before.trades,
        growth=growth(before, after),
    )


def growth(before: PortfolioSnapshot, after: PortfolioSnapshot) -> Decimal:
    if not before.growth_index:
        return NOTHING  # Everything was lost by then, so nothing can grow.
    return after.growth_index / before.growth_index - 1


def split(
    before: PortfolioSnapshot, days: Iterable[PortfolioSnapshot], unit: Unit
) -> list[tuple[Period, Change]]:
    """What happened in each day, week, month or year. The first and last can be shorter."""
    found = []
    for _, group in groupby(days, key=lambda day: _start_of(day.day, unit)):
        members = list(group)
        found.append((Period(members[0].day, members[-1].day), change(before, members[-1])))
        before = members[-1]
    return found


def _start_of(day: date, unit: Unit) -> date:
    """Weeks begin on Monday."""
    match unit:
        case "day":
            return day
        case "week":
            return day - timedelta(days=day.weekday())
        case "month":
            return day.replace(day=1)
        case "year":
            return day.replace(month=1, day=1)


@dataclass(frozen=True)
class Drawdown:
    """The largest fall from a high to a later low, where 0.2 means that a fifth was lost."""

    ratio: Decimal
    high_on: date
    low_on: date


def largest_fall(before: PortfolioSnapshot, days: Sequence[PortfolioSnapshot]) -> Drawdown | None:
    """Without the effect of deposits and withdrawals. None when the value never fell."""
    high, high_on = before.growth_index, days[0].day
    worst = None
    for day in days:
        if day.growth_index >= high:
            high, high_on = day.growth_index, day.day
            continue
        ratio = 1 - day.growth_index / high
        if worst is None or ratio > worst.ratio:
            worst = Drawdown(ratio, high_on, day.day)
    return worst


# --- Coins over time ---


@dataclass(frozen=True)
class Allocation:
    # The ones that were most important over the whole history, so that they do not change places
    # when you look at another period.
    coins: list[str]
    # For each day the share of these coins. What is missing to 1 is all the others.
    days: list[tuple[date, list[Decimal]]]


def allocation(
    db: Session, account_id: int, now: Latest, period: Period, *, coins: int, points: int
) -> Allocation:
    of_total = SnapshotAsset.value / PortfolioSnapshot.value
    shares = (
        select(SnapshotAsset.day, SnapshotAsset.asset, of_total.label("share"))
        .join(
            PortfolioSnapshot,
            (PortfolioSnapshot.account_id == SnapshotAsset.account_id)
            & (PortfolioSnapshot.day == SnapshotAsset.day),
        )
        .where(SnapshotAsset.account_id == account_id, PortfolioSnapshot.value > 0)
        .subquery()
    )
    total = func.sum(shares.c.share)
    names = db.scalars(
        select(shares.c.asset)
        .group_by(shares.c.asset)
        .having(total > 0)
        .order_by(total.desc(), shares.c.asset)
        .limit(coins)
    ).all()
    wanted = _spread(period, points)
    saved = db.execute(
        select(shares.c.day, shares.c.asset, shares.c.share).where(
            shares.c.day.in_(wanted), shares.c.asset.in_(names)
        )
    )
    found = {(day, asset): share for day, asset, share in saved}
    found |= {(now.day.day, coin.asset): coin.share for coin in now.coins}
    return Allocation(
        list(names), [(day, [found.get((day, name), NOTHING) for name in names]) for day in wanted]
    )


def _spread(period: Period, points: int) -> list[date]:
    """Days at equal distances, counted back from the last one."""
    length = (period.last - period.first).days
    step = max(1, -(-length // points))
    days = [period.last - timedelta(days=back) for back in range(0, length + 1, step)]
    return days[::-1]


def coin_over_time(
    db: Session, account_id: int, now: Latest, period: Period, asset: str
) -> list[tuple[date, Held]]:
    """What you had of a coin on each day. Nothing on the days in between without any."""
    rows = db.scalars(
        select(SnapshotAsset).where(
            SnapshotAsset.account_id == account_id,
            SnapshotAsset.asset == asset,
            SnapshotAsset.day >= period.first,
            SnapshotAsset.day <= period.last,
        )
    )
    # What its share was does not matter here.
    held = {
        row.day: Held(
            asset,
            row.quantity,
            row.price,
            row.value,
            row.cost,
            NOTHING,
            row.in_shorts,
            row.shorts_entry,
        )
        for row in rows
    }
    none = Held(asset, NOTHING, None, NOTHING, NOTHING, NOTHING)
    held[now.day.day] = next((coin for coin in now.coins if coin.asset == asset), none)
    length = (period.last - period.first).days
    days = [period.first + timedelta(days=number) for number in range(length + 1)]
    return [(day, held.get(day, none)) for day in days]
