"""Starts the app for the browser tests: the web API, both programs and a stand-in for Binance.

Everything lives in the in-memory test database, so it can never touch the real one. Under /stand-in
the tests play the parts that are not this app: Binance's website and its prices, the authenticator
app, the clock, and the setting that chooses between Demo Trading and the real account.
"""

import os
import secrets
import shutil
import sys
import tempfile
import threading
from base64 import b64encode
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from decimal import Decimal
from itertools import count
from pathlib import Path

import psycopg
import pyotp
import uvicorn
from fastapi import FastAPI
from pydantic import BaseModel, SecretStr
from sqlalchemy import update

from app.api.main import create_app
from app.binance import stream
from app.core import accounts, programs
from app.core.clock import utc_now
from app.core.db import Database, make_database, make_engine
from app.core.logs import set_up_logging
from app.core.migrate import set_up_database
from app.core.models import Program
from app.core.sealing import new_private_key, public_key_of
from app.core.settings import REPO_ROOT, AccountKind, WorkerSettings
from app.engine.program import TradingEngine
from app.portfolio import connection, listener, live_prices
from app.portfolio.streams import Source
from app.portfolio.worker import Worker

sys.path.insert(0, str(REPO_ROOT / "tests" / "backend"))
from exchange import Exchange
from stand_in import Customer, live_a_little, move_prices

SERVER = "test:test@127.0.0.1:5434"
# Always the same folder, because nothing can be tidied up when the tests end this program.
STRATEGIES = Path(tempfile.gettempdir()) / "binance-bot-browser-tests"


class Clock:
    """Can be moved on, because every code works once and a new one takes half a minute."""

    ahead = timedelta(0)

    def now(self) -> datetime:
        return utc_now() + self.ahead


class SyncProgram(Worker):
    """The real one, without the pauses between requests."""

    def _wait(self, seconds: float) -> None:
        super()._wait(0)


class Programs:
    """Can be started again, which is what a changed setting needs."""

    def __init__(self, make: Callable[[], Sequence[Worker | TradingEngine]]) -> None:
        self._make = make
        self.start()

    def start(self) -> None:
        self._running = [
            (program, threading.Thread(target=program.run, daemon=True)) for program in self._make()
        ]
        for _, thread in self._running:
            thread.start()

    def start_again(self) -> None:
        for program, _ in self._running:
            program.stop()
        for _, thread in self._running:
            thread.join()
        self.start()


class Choice(BaseModel):
    account: AccountKind


class NewKey(BaseModel):
    account: AccountKind
    # Without one, Binance makes a key with a secret key.
    public_key: str | None = None
    may_trade: bool = False


class CreatedKey(BaseModel):
    api_key: str
    secret: str | None


class Wait(BaseModel):
    # Until the next time that these are over, such as 5 for 12:05 or 12:10.
    minutes: int


class NewPrice(BaseModel):
    symbol: str
    # Compared with the current one, such as 1.1 for 10% more.
    times: Decimal


def shorten_history() -> None:
    """A little over a year instead of everything since 2017, so that a sync takes seconds."""
    real = Source.available_from

    def available_from(self: Source, now: datetime) -> datetime:
        return max(real(self, now), now - timedelta(days=400))

    Source.available_from = available_from


def add_strategy_files() -> None:
    """The order check that comes with the app, and one that nobody has finished yet."""
    shutil.rmtree(STRATEGIES, ignore_errors=True)
    STRATEGIES.mkdir()
    shutil.copy(REPO_ROOT / "strategies" / "order_check.py", STRATEGIES)
    (STRATEGIES / "unfinished.py").write_text("class Unfinished(\n", encoding="utf-8")


def real_customer(stand_in: Exchange, now: datetime) -> Customer:
    me = stand_in.add_customer("real", 1, "nobody has this key", secret=secrets.token_hex(32))
    live_a_little(me, stand_in, now)
    # A gap: Binance does not list P2P trades from so long ago.
    me.p2p("USDT", "BUY", "50", "75", now - timedelta(days=300))
    order = me.order("BTCUSDT", "SELL", "0.02", "95000", now - timedelta(days=2))
    order["executedQty"] = "0.005"
    me.other_wallets = {"USDⓈ-M Futures": "12.5"}
    return me


def demo_customer(stand_in: Exchange, uid: int, now: datetime) -> Customer:
    """With the virtual funds that everyone begins with, and an order that locks some of them."""
    me = stand_in.add_customer("demo", uid, "nor this one", secret=secrets.token_hex(32))
    me.set_funds(USDT="5000", BTC="0.05")
    me.trade(("BTC", "USDT"), "BUY", "0.01", "95000", now - timedelta(days=1), ("0.95", "USDT"))
    order = me.order("BTCUSDT", "SELL", "0.02", "99000", now - timedelta(hours=2))
    held = me.spot["BTC"]
    held[0], held[1] = held[0] - Decimal(order["origQty"]), Decimal(order["origQty"])
    return me


def add_stand_in(
    app: FastAPI,
    stand_in: Exchange,
    clock: Clock,
    settings: WorkerSettings,
    database: Database,
    running: Programs,
) -> None:
    mine: dict[AccountKind, Customer] = {"real": real_customer(stand_in, clock.now())}
    numbers = count(2)
    outside = FastAPI()

    def let_pass(time: timedelta) -> None:
        """The programs were at work all along, so none of them looks as if it had stopped."""
        clock.ahead += time
        with database.begin() as db:
            db.execute(update(Program).values(seen_at=Program.seen_at + time))

    @outside.post("/code")
    def next_code() -> str:
        let_pass(timedelta(seconds=30))
        return pyotp.TOTP(os.environ["E2E_TOTP_SECRET"]).at(clock.now())

    @outside.post("/setting", status_code=204)
    def choose_account(choice: Choice) -> None:
        """What BOT_BINANCE_ACCOUNT does. Nothing is connected then, whatever a test left behind.

        Demo Trading begins with a new account every time.
        """
        with database.begin() as db:
            connection.disconnect(db, choice.account, clock.now(), actor="the browser tests")
        if choice.account == "demo":
            mine["demo"] = demo_customer(stand_in, next(numbers), clock.now())
        settings.binance_account = choice.account
        running.start_again()

    @outside.post("/wait", status_code=204)
    def wait(until: Wait) -> None:
        now = clock.now()
        interval = timedelta(minutes=until.minutes)
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        let_pass(interval - (now - midnight) % interval)

    @outside.post("/price", status_code=204)
    def move_price(new: NewPrice) -> None:
        now = stand_in.courses[new.symbol].at(stand_in.now())
        stand_in.move(new.symbol, f"{now * new.times:.2f}")

    @outside.post("/key")
    def create_key(new: NewKey) -> CreatedKey:
        """What Binance's website does. The old key of this account stops working."""
        me = mine[new.account]
        del stand_in.customers[me.api_key]
        secret = None if new.public_key else secrets.token_hex(32)
        key = stand_in.add_customer(
            new.account, me.uid, secrets.token_hex(32), secret=secret, public_key=new.public_key
        )
        stand_in.customers[key.api_key] = me
        me.api_key, me.is_signed = key.api_key, key.is_signed
        me.permissions["enableSpotAndMarginTrading"] = new.may_trade
        return CreatedKey(api_key=key.api_key, secret=secret)

    @outside.post("/demo-trade", status_code=204)
    def trade_in_demo() -> None:
        """You buy a coin on Binance's own website, on a pair that this app never saw."""
        fee = ("0.75", "USDT")
        mine["demo"].trade(("SOL", "USDT"), "BUY", "5", "150", stand_in.now(), fee)

    @outside.post("/demo-reset", status_code=204)
    def reset_demo() -> None:
        stand_in.reset(mine["demo"], USDT="5000", BTC="0.05")

    app.mount("/stand-in", outside)


def main() -> None:
    name = f"e2e_{secrets.token_hex(6)}"
    with psycopg.connect(f"postgresql://{SERVER}/postgres", autocommit=True) as connection:
        connection.execute(f"CREATE DATABASE {name}".encode())
    sealing_key = new_private_key()
    settings = WorkerSettings(
        _env_file=None,
        environment="paper",
        database_url=SecretStr(f"postgresql+psycopg://{SERVER}/{name}"),
        secret_key=SecretStr(b64encode(secrets.token_bytes(32)).decode()),
        sealing_public_key=public_key_of(sealing_key),
        sealing_private_key=SecretStr(sealing_key),
        allowed_origins=["http://localhost:4173"],
        strategies_folder=STRATEGIES,
    )
    clock = Clock()
    engine = make_engine(settings)
    set_up_database(engine, "paper")
    database = make_database(engine)
    with database.begin() as db:
        accounts.create_account(
            db,
            settings,
            clock.now(),
            os.environ["E2E_USERNAME"],
            os.environ["E2E_PASSWORD"],
            os.environ["E2E_TOTP_SECRET"],
        )
    set_up_logging()
    # The clock jumps, so both programs have to show more often that they are running.
    programs.SEEN_EVERY = 1
    # Nobody sends messages here, so the app compares the balances and asks for the prices instead.
    stream.ADDRESSES = dict.fromkeys(stream.ADDRESSES, "ws://127.0.0.1:9")
    stream.PRICES = dict.fromkeys(stream.PRICES, "ws://127.0.0.1:9")
    listener.COMPARE_EVERY = live_prices.ASK_EVERY = timedelta(seconds=1)
    shorten_history()
    add_strategy_files()
    stand_in = Exchange(clock.now)
    # The first two take orders. The others are only the way from a coin to its price in USDT.
    for coin in ("BTC", "SOL"):
        stand_in.open_market(coin, "1")
    for coin in ("BNB", "EUR", "NEW"):
        stand_in.add_pair(coin, "USDT")

    app = create_app(settings)
    app.dependency_overrides[utc_now] = clock.now
    running = Programs(
        lambda: [
            SyncProgram(settings, engine, http=stand_in.http, now=clock.now),
            TradingEngine(settings, engine, http=stand_in.http, now=clock.now),
        ]
    )
    add_stand_in(app, stand_in, clock, settings, database, running)
    move_prices(stand_in, clock.now())
    for symbol in ("BTCUSDT", "SOLUSDT"):
        stand_in.move(symbol, f"{stand_in.courses[symbol].at(clock.now()):.2f}")
    uvicorn.run(app, host="127.0.0.1", port=8100, log_config=None)


if __name__ == "__main__":
    main()
