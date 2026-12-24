"""Checks whether your history adds up to what you own, and says why when it does not."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import case, delete, func, insert, select, text
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from app.portfolio.models import (
    Balance,
    BalanceDifference,
    ExchangeAccount,
    SyncCoverage,
    SyncJob,
    SyncRun,
)
from app.portfolio.streams import streams_of

# Simple Earn adds to flexible products all day, but records it once a day. This is a generous part
# of what is in Simple Earn, for a day.
EARN_PER_DAY = Decimal("0.001")
MOST_REASONS = 3


@dataclass(frozen=True)
class _Coin:
    ledger: Decimal = Decimal(0)
    binance: Decimal = Decimal(0)
    earning: Decimal = Decimal(0)
    below_zero_on: date | None = None

    @property
    def difference(self) -> Decimal:
        return self.binance - self.ledger


def compare(db: Session, account_id: int, now: datetime) -> dict[str, datetime]:
    """Saves the result for every coin. Returns the coins that do not add up, and since when.

    Balances are compared as they were when they were read. What happened later does not count yet.
    """
    account = db.get_one(ExchangeAccount, account_id)
    if account.updated_at is None:
        return {}
    coins = _add_up(db, account_id, account.updated_at)
    explain = _Explanations(db, account)
    removed = db.execute(
        delete(BalanceDifference)
        .where(BalanceDifference.account_id == account_id)
        .returning(BalanceDifference.asset, BalanceDifference.difference, BalanceDifference.since)
    )
    known = {(asset, difference): since for asset, difference, since in removed}
    since = {
        asset: known.get((asset, coin.difference), account.updated_at)
        for asset, coin in coins.items()
    }
    rows = [
        {
            "account_id": account_id,
            "asset": asset,
            "ledger_amount": coin.ledger,
            "binance_amount": coin.binance,
            "difference": coin.difference,
            "below_zero_on": coin.below_zero_on,
            "explanation": explain.why(asset, coin),
            "checked_at": now,
            "since": since[asset],
        }
        for asset, coin in coins.items()
    ]
    if rows:
        db.execute(insert(BalanceDifference), rows)
    return {asset: since[asset] for asset, coin in coins.items() if coin.difference != 0}


def _add_up(db: Session, account_id: int, as_of: datetime) -> dict[str, _Coin]:
    from_history = db.execute(
        text(
            """
            WITH days AS (
                SELECT entry.asset, (occurred_at AT TIME ZONE 'UTC')::date AS day,
                       sum(sum(entry.amount)) OVER (
                           PARTITION BY entry.asset
                           ORDER BY (occurred_at AT TIME ZONE 'UTC')::date
                       ) AS total
                FROM ledger_entries entry
                JOIN transactions ON transactions.id = entry.transaction_id
                WHERE account_id = :account_id AND occurred_at <= :as_of
                GROUP BY entry.asset, day
            )
            SELECT asset, (array_agg(total ORDER BY day DESC))[1],
                   min(day) FILTER (WHERE total < 0)
            FROM days GROUP BY asset
            """
        ),
        {"account_id": account_id, "as_of": as_of},
    )
    history = {asset: (total, below_zero_on) for asset, total, below_zero_on in from_history}
    owned = Balance.free + Balance.locked
    on_binance = db.execute(
        select(
            Balance.asset,
            func.sum(owned),
            func.sum(case((Balance.wallet == "earn", owned), else_=Decimal(0))),
        )
        .where(Balance.account_id == account_id)
        .group_by(Balance.asset)
    )
    balances = {asset: (total, earning) for asset, total, earning in on_binance}
    nothing = Decimal(0)
    return {
        asset: _Coin(
            ledger=history.get(asset, (nothing, None))[0],
            binance=balances.get(asset, (nothing, nothing))[0],
            earning=balances.get(asset, (nothing, nothing))[1],
            below_zero_on=history.get(asset, (nothing, None))[1],
        )
        for asset in sorted(history.keys() | balances.keys())
    }


class _Explanations:
    def __init__(self, db: Session, account: ExchangeAccount) -> None:
        self._is_demo = account.kind == "demo"
        self._unread = _unread_streams(db, account)
        self._open: dict[str, list[str]] = defaultdict(list)
        for asset, reason in db.execute(
            select(SyncCoverage.asset, SyncCoverage.reason)
            .where(
                SyncCoverage.account_id == account.id,
                SyncCoverage.asset.is_not(None),
                SyncCoverage.binance_id.is_not(None),
            )
            .order_by(SyncCoverage.from_time.desc(), SyncCoverage.stream, SyncCoverage.binance_id)
        ):
            self._open[asset or ""].append(reason or "")

    def why(self, asset: str, coin: _Coin) -> str | None:
        if coin.difference == 0 and coin.below_zero_on is None:
            return None
        reasons = []
        if self._unread:
            reasons.append(f"Not everything has been read yet: {_and(self._unread)}.")
        known = self._open.get(asset, [])
        reasons += known[:MOST_REASONS]
        if len(known) > MOST_REASONS:
            reasons.append(f"There are {len(known) - MOST_REASONS} more records like this.")
        if self._is_demo:
            # Only trades and a reset can change a balance there, and a reset leaves no record.
            return " ".join(reasons) or "This app found no trade that explains it."
        if coin.below_zero_on is not None:
            reasons.append(
                f"On {_day(coin.below_zero_on)} your records add up to less than nothing, so "
                "something that you received before then is missing."
            )
        if 0 < coin.difference <= coin.earning * EARN_PER_DAY:
            reasons.append(
                "Simple Earn adds a little to this coin all day. Binance records it once a day."
            )
        if not reasons:
            direction = "came in" if coin.difference > 0 else "went out"
            reasons.append(
                f"Something that {direction} is missing. It may be from a time that Binance cannot "
                "supply."
            )
        return " ".join(reasons)


def _unread_streams(db: Session, account: ExchangeAccount) -> list[str]:
    """Kinds of records that were never read to the end, or went wrong the last time."""
    latest = (
        select(SyncJob.stream, SyncJob.status)
        .join(SyncRun, SyncRun.id == SyncJob.run_id)
        .where(SyncRun.account_id == account.id, SyncJob.status.in_(("finished", "failed")))
        .ext(distinct_on(SyncJob.stream))
        .order_by(SyncJob.stream, SyncJob.id.desc())
    )
    read = {name for name, status in db.execute(latest) if status == "finished"}
    return [stream.title for stream in streams_of(account.kind) if stream.name not in read]


def _and(items: Iterable[str]) -> str:
    return ", ".join(items)


def _day(day: date) -> str:
    return f"{day.day} {day:%B %Y}"
