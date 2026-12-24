"""Brings prices and figures up to date.

Only the sync program does this, because the prices come from Binance. It asks for what everybody
can see there, so this works without a key.
"""

from collections import defaultdict
from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import Decimal

import httpx2
from sqlalchemy import select

from app.binance.client import Binance
from app.binance.limits import Pacer
from app.core.db import Database
from app.core.settings import AccountKind
from app.portfolio import figures, prices
from app.portfolio.coins import USDT
from app.portfolio.ledger import known_pairs
from app.portfolio.models import Balance, TradingPair
from app.portfolio.price_reader import FIRST_PRICE_WITHIN, PriceReader, batches
from app.portfolio.prices import Markets, PastPrice, PriceBook
from app.portfolio.profit import work_out

# When the balances are older than this, the prices of now do not belong to them.
RECENT = timedelta(minutes=10)
# The last trades before a full minute can still be on their way. And a coin that has no price yet
# can still get one.
SETTLED_AFTER = timedelta(minutes=1)
FINALLY_WITHOUT_PRICE = FIRST_PRICE_WITHIN + timedelta(days=1)


class Refresher:
    """Every job has its own connection to Binance, because two threads use this."""

    def __init__(
        self,
        kind: AccountKind,
        database: Database,
        http: httpx2.Client,
        pacer: Pacer,
        now: Callable[[], datetime],
    ) -> None:
        self._kind = kind
        self._database = database
        self._http = http
        self._pacer = pacer
        self._now = now

    def prices(self, account_id: int) -> None:
        """Saves what your coins are worth now. The next time is soon, so it never tries twice."""
        binance = Binance(self._kind, self._http, self._pacer, self._now, retry_after=())
        found = self._current(binance, account_id)
        with self._database.begin() as db:
            prices.save_current(db, self._kind, found, self._now())

    def figures(self, account_id: int, watch: Callable[[], None]) -> None:
        """Works them out again if the history has changed.

        `watch` is called before every request for old prices, and may stop this by an exception.
        What was read before that is saved, so the next time goes on from there.
        """
        with self._database() as db:
            history = figures.load_history(db, account_id)
            if history is None:
                return
            markets = Markets(known_pairs(db))
            book = PriceBook(markets, prices.load_past(db, self._kind))
        binance = Binance(self._kind, self._http, self._pacer, self._now)
        until = history.until or self._now()
        is_recent = binance.time() - until < RECENT
        price_now = self._current(binance, account_id) if is_recent else {}
        done = 0
        while True:
            if not is_recent:
                price_now = {coin: book(coin, until) for coin in history.coins if coin != USDT}
            results = work_out(history.events, book, price_now, until)
            if not book.unknown:
                break
            # Which prices are needed can depend on others, so this takes a few rounds.
            done = self._read_past(account_id, binance, markets, book, done, watch)
        with self._database.begin() as db:
            figures.save(db, account_id, history, results, self._now())

    def _current(self, binance: Binance, account_id: int) -> dict[str, Decimal | None]:
        with self._database() as db:
            coins = {*db.scalars(select(Balance.asset).where(Balance.account_id == account_id))}
            trading = db.execute(
                select(TradingPair.symbol, TradingPair.base_asset, TradingPair.quote_asset).where(
                    TradingPair.status == "TRADING"
                )
            )
            markets = Markets({symbol: (base, quote) for symbol, base, quote in trading})
        return PriceReader(binance, markets).current(coins)

    def _read_past(
        self,
        account_id: int,
        binance: Binance,
        markets: Markets,
        book: PriceBook,
        done: int,
        watch: Callable[[], None],
    ) -> int:
        """Reads the prices that are missing. Returns how many were read in total."""
        reader = PriceReader(binance, markets)
        total = done + len(book.unknown)
        moments = defaultdict(list)
        for asset, at in book.unknown:
            moments[asset].append(at)
        for asset in sorted(moments):
            for batch in batches(moments[asset]):
                with self._database.begin() as db:
                    figures.note_progress(db, account_id, done, total)
                watch()
                found = reader.past(asset, batch)
                now = binance.time()
                final = {at: price for at, price in found.items() if _is_final(price, now - at)}
                with self._database.begin() as db:
                    prices.save_past(db, self._kind, asset, final)
                book.learn(asset, found)
                done += len(batch)
        return done


def _is_final(price: PastPrice | None, age: timedelta) -> bool:
    return age > (FINALLY_WITHOUT_PRICE if price is None else SETTLED_AFTER)
