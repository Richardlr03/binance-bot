"""What coins were worth at any moment, and what they are worth now. Always in USDT.

This part finds the way from a coin to USDT, and saves and looks up prices. price_reader.py asks
Binance for them. docs/decisions/0006-profit.md says which price counts for what.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.settings import AccountKind
from app.portfolio.coins import USDT
from app.portfolio.models import CurrentPrice, Price
from app.portfolio.records import Pairs

# When a coin has no pair with USDT, its price in one of these is used, the most certain one first.
BRIDGES = ("USDC", "FDUSD", "BUSD", "TUSD", "BTC", "ETH", "BNB", "EUR", "TRY")

# A coin, and the full minute at which its price is wanted.
type Wanted = tuple[str, datetime]


@dataclass(frozen=True, slots=True)
class Leg:
    """One trading pair on the way from a coin to USDT."""

    symbol: str
    # USDTTRY, for example, says how many TRY one USDT is worth, and not the other way round.
    is_inverted: bool = False


type Route = tuple[Leg, ...]


class Markets:
    """Knows which trading pairs lead from a coin to USDT."""

    def __init__(self, pairs: Pairs) -> None:
        self._symbols = {coins: symbol for symbol, coins in pairs.items()}

    def routes(self, asset: str) -> list[Route]:
        """The most direct one first."""
        routes: list[Route] = [(leg,) for leg in self._direct(asset)]
        for bridge in BRIDGES:
            symbol = self._symbols.get((asset, bridge))
            if symbol is not None:
                routes += [(Leg(symbol), leg) for leg in self._direct(bridge)]
        return routes

    def _direct(self, asset: str) -> list[Leg]:
        normal, inverted = self._symbols.get((asset, USDT)), self._symbols.get((USDT, asset))
        return [
            *([Leg(normal)] if normal else []),
            *([Leg(inverted, is_inverted=True)] if inverted else []),
        ]


@dataclass(frozen=True, slots=True)
class PastPrice:
    usdt: Decimal
    # The trading pairs that it comes from.
    pairs: str


class PriceBook:
    """The prices of the past that are known. An unknown one counts as 1 for now, and is noted."""

    def __init__(self, markets: Markets, known: Mapping[Wanted, Decimal | None]) -> None:
        self.unknown: set[Wanted] = set()
        self._known = dict(known)
        self._markets = markets
        self._can_have_price: dict[str, bool] = {}

    def __call__(self, asset: str, moment: datetime) -> Decimal | None:
        wanted = asset, minute_of(moment)
        if wanted in self._known:
            return self._known[wanted]
        if asset not in self._can_have_price:
            self._can_have_price[asset] = bool(self._markets.routes(asset))
        if not self._can_have_price[asset]:
            return None
        self.unknown.add(wanted)
        return Decimal(1)

    def learn(self, asset: str, prices: Mapping[datetime, PastPrice | None]) -> None:
        for at, price in prices.items():
            self._known[asset, at] = price.usdt if price else None
            self.unknown.discard((asset, at))


def minute_of(moment: datetime) -> datetime:
    return moment.astimezone(UTC).replace(second=0, microsecond=0)


def load_past(db: Session, kind: AccountKind) -> dict[Wanted, Decimal | None]:
    rows = db.execute(select(Price.asset, Price.at, Price.usdt).where(Price.account_kind == kind))
    return {(asset, at.astimezone(UTC)): usdt for asset, at, usdt in rows}


def save_past(
    db: Session, kind: AccountKind, asset: str, prices: Mapping[datetime, PastPrice | None]
) -> None:
    rows = [
        {
            "account_kind": kind,
            "asset": asset,
            "at": at,
            "usdt": price.usdt if price else None,
            "pairs": price.pairs if price else None,
        }
        for at, price in prices.items()
    ]
    if rows:
        db.execute(insert(Price).on_conflict_do_nothing(), rows)


def load_current(db: Session, kind: AccountKind) -> dict[str, CurrentPrice]:
    rows = db.scalars(select(CurrentPrice).where(CurrentPrice.account_kind == kind))
    return {row.asset: row for row in rows}


def save_current(
    db: Session, kind: AccountKind, prices: Mapping[str, Decimal | None], now: datetime
) -> None:
    """Replaces the prices from before. Coins that are not needed any more disappear."""
    db.execute(
        delete(CurrentPrice).where(
            CurrentPrice.account_kind == kind, CurrentPrice.asset.not_in(list(prices))
        )
    )
    if not prices:
        return
    statement = insert(CurrentPrice)
    db.execute(
        statement.on_conflict_do_update(
            index_elements=["account_kind", "asset"],
            set_={name: statement.excluded[name] for name in ("usdt", "at")},
        ),
        [
            {"account_kind": kind, "asset": asset, "usdt": usdt, "at": now}
            for asset, usdt in sorted(prices.items())
        ],
    )
