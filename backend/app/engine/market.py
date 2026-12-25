"""Prices, candles, fees and the rules of a pair, read from Binance when they are needed."""

import json
from collections.abc import Callable, Collection, Mapping
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from app.binance import endpoints
from app.binance.client import Binance
from app.binance.errors import BinanceProblem, RequestRefused, UnexpectedAnswer
from app.core.clock import EPOCH, from_milliseconds, to_milliseconds
from app.core.db import Database
from app.core.settings import AccountKind
from app.engine.models import CandleRecord
from app.engine.view import BestPrice
from app.portfolio.models import TradingPair
from app.portfolio.records import NotUnderstood, number, positive, text
from app.risk.rules import PairRules, read_rules, rules_to_keep
from app.strategies.interface import MOST_CANDLES, Candle, Interval, length

# A fee and the rules of a pair hardly ever change. Before a new order the rules must be recent.
FEES_LAST = timedelta(days=1)
RULES_LAST = timedelta(hours=1)
RECENT = timedelta(minutes=1)
# How often to ask again for a candle that has only just been completed, a second apart.
TRIES = 4
_UNKNOWN_PAIR = -1121


class NoData(BinanceProblem):
    """Binance has not got what is needed. The message says what is missing."""


class Market:
    def __init__(
        self,
        kind: AccountKind,
        database: Database,
        binance: Binance,
        now: Callable[[], datetime],
        wait: Callable[[float], None],
    ) -> None:
        self._kind = kind
        self._database = database
        self._binance = binance
        self._now = now
        self._wait = wait
        self._rules: dict[str, tuple[datetime, PairRules]] = {}
        self._fresh_rules: dict[str, tuple[datetime, PairRules]] = {}
        self._fees: dict[str, tuple[datetime, Decimal]] = {}
        self._ends_of_days: dict[tuple[str, date], Decimal] = {}

    def prices(self, symbols: Collection[str]) -> dict[str, BestPrice]:
        """A pair that does not trade right now has no best price. Its last one counts instead."""
        if not symbols:
            return {}
        at = self._now()
        rows = self._ask_for(endpoints.BEST_PRICES, symbols)
        try:
            found = {
                text(row, "symbol"): BestPrice(
                    positive(row, "bidPrice"), positive(row, "askPrice"), at
                )
                for row in rows
            }
        except NotUnderstood as problem:
            raise UnexpectedAnswer(f"The prices cannot be read: {problem.reason}.") from None
        if missing := set(symbols) - found.keys():
            raise UnexpectedAnswer(
                f"Binance did not send a price for {', '.join(sorted(missing))}."
            )
        closed = [name for name, price in found.items() if price.bid <= 0 or price.ask <= 0]
        if closed:
            last = self.last_prices(closed)
            found |= {name: BestPrice(last[name], last[name], at) for name in closed}
        return found

    def last_prices(self, symbols: Collection[str]) -> dict[str, Decimal]:
        rows = self._ask_for(endpoints.LAST_PRICES, symbols)
        try:
            found = {text(row, "symbol"): positive(row, "price") for row in rows}
        except NotUnderstood as problem:
            raise UnexpectedAnswer(f"The prices cannot be read: {problem.reason}.") from None
        if missing := set(symbols) - found.keys():
            raise UnexpectedAnswer(
                f"Binance did not send a price for {', '.join(sorted(missing))}."
            )
        return found

    def _ask_for(
        self, endpoint: endpoints.Endpoint, symbols: Collection[str]
    ) -> list[Mapping[str, Any]]:
        try:
            return _rows(self._binance.get(endpoint, symbols=_listed(symbols)))
        except RequestRefused as problem:
            if problem.code != _UNKNOWN_PAIR:
                raise
            names = ", ".join(sorted(symbols))
            raise NoData(
                f"Binance does not know one of these pairs any more: {names}. Switch it off on the "
                "Strategies page."
            ) from None

    def average_price(self, symbol: str) -> Decimal:
        answer = self._binance.get(endpoints.AVERAGE_PRICE, symbol=symbol)
        try:
            return positive(answer if isinstance(answer, dict) else {}, "price")
        except NotUnderstood as problem:
            raise UnexpectedAnswer(f"The average cannot be read: {problem.reason}.") from None

    def in_usdt(self, coin: str) -> Decimal:
        """What one coin is worth now. For fees that are paid in another coin, such as BNB."""
        if coin == "USDT":
            return Decimal(1)
        return self.last_prices([f"{coin}USDT"])[f"{coin}USDT"]

    def fee(self, symbol: str) -> Decimal:
        """The higher one of buying and selling, without any discount."""
        known = self._fees.get(symbol)
        if known is not None and self._now() - known[0] < FEES_LAST:
            return known[1]
        answer = self._binance.get(endpoints.FEES, symbol=symbol)
        try:
            parts = [
                answer[name]
                for name in ("standardCommission", "specialCommission", "taxCommission")
                if isinstance(answer, dict) and name in answer
            ]
            taker = sum((positive(part, "taker") for part in parts), Decimal(0))
            buyer = sum((positive(part, "buyer") for part in parts), Decimal(0))
            seller = sum((positive(part, "seller") for part in parts), Decimal(0))
            if not parts:
                raise NotUnderstood('"standardCommission" is missing')
        except NotUnderstood as problem:
            raise UnexpectedAnswer(f"The fees cannot be read: {problem.reason}.") from None
        fee = taker + max(buyer, seller)
        self._fees[symbol] = self._now(), fee
        return fee

    def rules(self, symbol: str) -> PairRules:
        """From the last sync, or from the last time that Binance was asked."""
        known = self._rules.get(symbol)
        if known is None or self._now() - known[0] >= RULES_LAST:
            rules = self._saved_rules(symbol) or self._ask_for_rules(symbol)
            known = self._rules[symbol] = self._now(), rules
        return known[1]

    def fresh_rules(self, symbol: str) -> PairRules:
        """For a new order."""
        known = self._fresh_rules.get(symbol)
        if known is None or self._now() - known[0] >= RECENT:
            known = self._now(), self._ask_for_rules(symbol)
            self._rules[symbol] = self._fresh_rules[symbol] = known
        return known[1]

    def _saved_rules(self, symbol: str) -> PairRules | None:
        with self._database() as db:
            pair = db.get(TradingPair, symbol)
        if pair is None or pair.rules is None:
            return None
        try:
            return read_rules(symbol, pair.base_asset, pair.status, pair.rules)
        except NotUnderstood:
            return None

    def _ask_for_rules(self, symbol: str) -> PairRules:
        try:
            answer = self._binance.get(
                endpoints.EXCHANGE_INFO, symbol=symbol, showPermissionSets="false"
            )
        except RequestRefused:
            raise NoData(f"Binance does not know the pair {symbol} any more.") from None
        rows = answer.get("symbols") if isinstance(answer, dict) else None
        try:
            [row] = _rows(rows)
            return read_rules(
                symbol, text(row, "baseAsset"), text(row, "status"), rules_to_keep(row)
            )
        except (NotUnderstood, ValueError) as problem:
            raise UnexpectedAnswer(f"The rules of {symbol} cannot be read: {problem}.") from None

    def candles(self, symbol: str, interval: Interval, count: int) -> tuple[Candle, ...]:
        """The last ones that are complete, oldest first. A new pair may have fewer."""
        unit = length(interval)
        for tries_left in reversed(range(TRIES)):
            now = self._binance.time()
            end = now - (now - EPOCH) % unit
            found = self._saved_candles(symbol, interval, end - count * unit, end)
            if len(found) < count:
                self._read_candles(symbol, interval, end - count * unit, end, found)
            if end - unit in found:
                return tuple(found[at] for at in sorted(found))
            if tries_left:
                self._wait(1)
        raise NoData(f"Binance has no complete candle of {symbol} for the last {interval}.")

    def price_at_end(self, symbol: str, day: date, today: date) -> Decimal:
        """The last price of a day that is over."""
        known = self._ends_of_days.get((symbol, day))
        if known is None:
            days = min((today - day).days, MOST_CANDLES)
            for candle in self.candles(symbol, "1d", days):
                self._ends_of_days[symbol, candle.open_time.date()] = candle.close
            known = self._ends_of_days.get((symbol, day))
        if known is None:
            raise NoData(f"Binance has no price of {symbol} for {day}.")
        return known

    def _saved_candles(
        self, symbol: str, interval: Interval, start: datetime, end: datetime
    ) -> dict[datetime, Candle]:
        with self._database() as db:
            rows = db.scalars(
                select(CandleRecord).where(
                    CandleRecord.account_kind == self._kind,
                    CandleRecord.symbol == symbol,
                    CandleRecord.interval == interval,
                    CandleRecord.open_time >= start,
                    CandleRecord.open_time < end,
                )
            )
            return {
                row.open_time: Candle(
                    row.open_time, row.open, row.high, row.low, row.close, row.volume
                )
                for row in rows
            }

    def _read_candles(
        self,
        symbol: str,
        interval: Interval,
        start: datetime,
        end: datetime,
        found: dict[datetime, Candle],
    ) -> None:
        """Adds what is missing to `found`, and saves it for the next run."""
        unit = length(interval)
        first = next(at for step in range(MOST_CANDLES) if (at := start + step * unit) not in found)
        answer = self._binance.get(
            endpoints.CANDLES,
            symbol=symbol,
            interval=interval,
            startTime=to_milliseconds(first),
            # One more, because the current one is not complete yet.
            limit=min((end - first) // unit + 1, MOST_CANDLES),
        )
        try:
            read = [_candle(row) for row in answer]
        except (NotUnderstood, TypeError, IndexError) as problem:
            raise UnexpectedAnswer(f"The candles cannot be read: {problem}.") from None
        new = {row.open_time: row for row in read if start <= row.open_time < end}
        new = {at: row for at, row in new.items() if at not in found}
        found |= new
        if not new:
            return
        with self._database.begin() as db:
            db.execute(
                insert(CandleRecord).on_conflict_do_nothing(),
                [
                    {
                        "account_kind": self._kind,
                        "symbol": symbol,
                        "interval": interval,
                        "open_time": row.open_time,
                        "open": row.open,
                        "high": row.high,
                        "low": row.low,
                        "close": row.close,
                        "volume": row.volume,
                    }
                    for row in new.values()
                ],
            )

    def forget_old_candles(self) -> None:
        """No strategy can ask for these any more."""
        with self._database.begin() as db:
            kept = select(CandleRecord.interval).distinct()
            for interval in list(db.scalars(kept)):
                oldest = self._now() - (MOST_CANDLES + 10) * length(interval)
                db.execute(
                    delete(CandleRecord).where(
                        CandleRecord.interval == interval, CandleRecord.open_time < oldest
                    )
                )


def _listed(symbols: Collection[str]) -> str:
    """The way Binance wants a list: ["BTCUSDT","ETHUSDT"]"""
    return json.dumps(sorted(set(symbols)), separators=(",", ":"), ensure_ascii=False)


def _rows(answer: Any) -> list[Mapping[str, Any]]:
    if isinstance(answer, list) and all(isinstance(row, dict) for row in answer):
        return answer
    raise UnexpectedAnswer("Binance's answer is not a list.")


def _candle(row: Any) -> Candle:
    named = dict(zip(("open", "high", "low", "close", "volume"), row[1:6], strict=True))
    if not isinstance(row[0], int):
        raise NotUnderstood("a candle has no time")
    return Candle(from_milliseconds(row[0]), **{name: number(named, name) for name in named})
