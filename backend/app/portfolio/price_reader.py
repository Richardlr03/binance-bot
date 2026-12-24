"""Asks Binance what coins were worth, and what they are worth now. No key is needed for that.

Only the sync program uses this part.
"""

import json
from bisect import bisect_left
from collections import deque
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from app.binance.client import Binance
from app.binance.endpoints import CANDLES, LAST_PRICES
from app.binance.errors import RequestRefused, UnexpectedAnswer
from app.core.clock import from_milliseconds, to_milliseconds
from app.portfolio.coins import USDT
from app.portfolio.prices import Leg, Markets, PastPrice, Route

MINUTE, DAY = timedelta(minutes=1), timedelta(days=1)
# The most candles that Binance sends at once.
MOST_CANDLES = 1000
# A pair that stopped trading keeps its last price. After this time it does not count any more.
LONGEST_PAUSE = timedelta(days=1)
# You can receive a coin before anyone can trade it. Then its first price counts, if it comes soon.
FIRST_PRICE_WITHIN = timedelta(days=7)
# With more pairs than this, it is simpler to ask for all prices at once.
MOST_SYMBOLS = 100
UNKNOWN_PAIR = -1121
DECIMALS = 18


@dataclass(frozen=True, slots=True)
class Candle:
    """The prices of one minute or day. Without any trade, the price of the one before goes on."""

    opens_at: datetime
    closes_at: datetime
    close: Decimal


def batches(moments: Iterable[datetime]) -> Iterator[list[datetime]]:
    """Groups that one request can answer: only midnights, or only minutes that are close enough."""
    days: list[datetime] = []
    minutes: list[datetime] = []
    for moment in sorted(moments):
        (days if _is_midnight(moment) else minutes).append(moment)
    for group, unit in ((days, DAY), (minutes, MINUTE)):
        batch: list[datetime] = []
        for moment in group:
            if batch and moment - batch[0] >= MOST_CANDLES * unit:
                yield batch
                batch = []
            batch.append(moment)
        if batch:
            yield batch


class PriceReader:
    def __init__(self, binance: Binance, markets: Markets) -> None:
        self._binance = binance
        self._markets = markets

    def past(self, asset: str, moments: Collection[datetime]) -> dict[datetime, PastPrice | None]:
        """The last price before each full minute, or None when Binance had none."""
        found: dict[datetime, PastPrice] = {}
        for look in (self._last_before, self._first_after):
            for route in self._markets.routes(asset):
                missing = sorted(moment for moment in moments if moment not in found)
                pairs = ", ".join(leg.symbol for leg in route)
                for moment, price in look(route, missing).items():
                    usdt = round(price, DECIMALS)
                    if usdt:
                        found[moment] = PastPrice(usdt, pairs)
        return {moment: found.get(moment) for moment in moments}

    def current(self, assets: Iterable[str]) -> dict[str, Decimal | None]:
        """What coins are worth now. Expects that the markets only have pairs that trade."""
        routes = {
            asset: next(iter(self._markets.routes(asset)), ()) for asset in assets if asset != USDT
        }
        symbols = sorted({leg.symbol for route in routes.values() for leg in route})
        latest = self._latest(symbols) if symbols else {}
        found: dict[str, Decimal | None] = {}
        for asset, route in routes.items():
            price = Decimal(1)
            for leg in route:
                price *= _in_usdt(leg, latest[leg.symbol]) if leg.symbol in latest else 0
            found[asset] = (round(price, DECIMALS) or None) if route else None
        return found

    def _last_before(self, route: Route, moments: Iterable[datetime]) -> dict[datetime, Decimal]:
        """Only for the moments at which every pair on the way had a price."""
        prices = dict.fromkeys(moments, Decimal(1))
        for leg in route:
            found = self._last_prices(leg, prices)
            prices = {moment: prices[moment] * price for moment, price in found.items()}
        return prices

    def _last_prices(self, leg: Leg, moments: Iterable[datetime]) -> dict[datetime, Decimal]:
        found = {}
        for batch in batches(moments):
            interval, unit = ("1d", DAY) if _is_midnight(batch[0]) else ("1m", MINUTE)
            candles = self._candles(
                leg,
                interval=interval,
                endTime=to_milliseconds(batch[-1]) - 1,
                limit=(batch[-1] - batch[0]) // unit + 1,
            )
            ends = [candle.closes_at for candle in candles]
            for moment in batch:
                # The last one that ended before this moment.
                position = bisect_left(ends, moment) - 1
                if position >= 0 and moment - ends[position] <= LONGEST_PAUSE:
                    found[moment] = _in_usdt(leg, candles[position].close)
        return found

    def _first_after(self, route: Route, moments: Iterable[datetime]) -> dict[datetime, Decimal]:
        """The first price that a coin ever had on this pair, after one minute of trading."""
        found: dict[datetime, Decimal] = {}
        missing = deque(moments)
        while missing:
            since = to_milliseconds(missing[0])
            candles = self._candles(route[0], interval="1m", startTime=since, limit=1)
            if not candles:
                break
            begins_at = candles[0].opens_at
            others = self._last_before(route[1:], [begins_at])
            while missing and missing[0] <= begins_at:
                moment = missing.popleft()
                if begins_at in others and begins_at - moment <= FIRST_PRICE_WITHIN:
                    found[moment] = _in_usdt(route[0], candles[0].close) * others[begins_at]
        return found

    def _candles(self, leg: Leg, **params: str | int) -> list[Candle]:
        """The oldest first. A pair that Binance has removed has none."""
        try:
            rows = self._binance.get(CANDLES, symbol=leg.symbol, **params)
        except RequestRefused as problem:
            if problem.code == UNKNOWN_PAIR:
                return []
            raise
        try:
            return [
                Candle(
                    from_milliseconds(int(row[0])), from_milliseconds(int(row[6])), _number(row[4])
                )
                for row in rows
            ]
        except (IndexError, KeyError, TypeError, ValueError):
            raise UnexpectedAnswer(f"The prices of {leg.symbol} cannot be read.") from None

    def _latest(self, symbols: Sequence[str]) -> Mapping[str, Decimal]:
        if len(symbols) <= MOST_SYMBOLS:
            wanted = json.dumps(symbols, separators=(",", ":"))
            try:
                return _latest_prices(self._binance.get(LAST_PRICES, symbols=wanted))
            except RequestRefused:
                pass  # One pair that was removed a moment ago is enough for that.
        return _latest_prices(self._binance.get(LAST_PRICES))


def _latest_prices(rows: Any) -> dict[str, Decimal]:
    try:
        prices = {str(row["symbol"]): Decimal(row["price"]) for row in rows}
    except (InvalidOperation, KeyError, TypeError, ValueError):
        raise UnexpectedAnswer("The current prices cannot be read.") from None
    # A pair without any price is listed with zero.
    return {symbol: price for symbol, price in prices.items() if price > 0}


def _is_midnight(moment: datetime) -> bool:
    return moment.time() == time()


def _number(value: Any) -> Decimal:
    try:
        price = Decimal(value)
    except InvalidOperation:
        raise ValueError("not a number") from None
    if not price.is_finite() or price <= 0:
        raise ValueError("not a price")
    return price


def _in_usdt(leg: Leg, price: Decimal) -> Decimal:
    return 1 / price if leg.is_inverted else price
