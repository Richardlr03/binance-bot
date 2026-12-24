"""Starts the app for the browser tests: the web API, the sync program and a stand-in for Binance.

Everything lives in the in-memory test database, so it can never touch the real one. Under /stand-in
the tests play the parts that are not this app: Binance's website, the authenticator app, and the
setting that chooses between Demo Trading and the real account.
"""

import os
import secrets
import sys
import threading
from base64 import b64encode
from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import Decimal
from itertools import count
from pathlib import Path

import psycopg
import pyotp
import uvicorn
from fastapi import FastAPI
from pydantic import BaseModel, SecretStr

from app.api.main import create_app
from app.core import accounts
from app.core.clock import utc_now
from app.core.db import make_database, make_engine
from app.core.logs import set_up_logging
from app.core.migrate import set_up_database
from app.core.sealing import new_private_key, public_key_of
from app.core.settings import AccountKind, WorkerSettings
from app.portfolio import worker as sync_program
from app.portfolio.streams import Source

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests" / "backend"))
from stand_in import Customer, QuickWorker, StandIn, live_a_little, move_prices

SERVER = "test:test@127.0.0.1:5434"


class Clock:
    """Can be moved on, because every code works once and a new one takes half a minute."""

    ahead = timedelta(0)

    def now(self) -> datetime:
        return utc_now() + self.ahead


class SyncProgram:
    """Can be started again, which is what a changed setting needs."""

    def __init__(self, make: Callable[[], QuickWorker]) -> None:
        self._make = make
        self.start()

    def start(self) -> None:
        self._worker = self._make()
        self._thread = threading.Thread(target=self._worker.run, daemon=True)
        self._thread.start()

    def start_again(self) -> None:
        self._worker.stop()
        self._thread.join()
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


def shorten_history() -> None:
    """A little over a year instead of everything since 2017, so that a sync takes seconds."""
    real = Source.available_from

    def available_from(self: Source, now: datetime) -> datetime:
        return max(real(self, now), now - timedelta(days=400))

    Source.available_from = available_from


def real_customer(stand_in: StandIn, now: datetime) -> Customer:
    me = stand_in.add_customer("real", 1, "nobody has this key", secret=secrets.token_hex(32))
    live_a_little(me, stand_in, now)
    # A gap: Binance does not list P2P trades from so long ago.
    me.p2p("USDT", "BUY", "50", "75", now - timedelta(days=300))
    order = me.order("BTCUSDT", "SELL", "0.02", "95000", now - timedelta(days=2))
    order["executedQty"] = "0.005"
    me.other_wallets = {"USDⓈ-M Futures": "12.5"}
    return me


def demo_customer(stand_in: StandIn, uid: int, now: datetime) -> Customer:
    """With the virtual funds that everyone begins with, and an order that locks some of them."""
    me = stand_in.add_customer("demo", uid, "nor this one", secret=secrets.token_hex(32))
    me.set_funds(USDT="5000", BTC="0.05")
    me.trade(("BTC", "USDT"), "BUY", "0.01", "95000", now - timedelta(days=1), ("0.95", "USDT"))
    order = me.order("BTCUSDT", "SELL", "0.02", "99000", now - timedelta(hours=2))
    held = me.spot["BTC"]
    held[0], held[1] = held[0] - Decimal(order["origQty"]), Decimal(order["origQty"])
    return me


def add_stand_in(
    app: FastAPI, stand_in: StandIn, clock: Clock, settings: WorkerSettings, program: SyncProgram
) -> None:
    mine: dict[AccountKind, Customer] = {"real": real_customer(stand_in, clock.now())}
    numbers = count(2)
    outside = FastAPI()

    @outside.post("/code")
    def next_code() -> str:
        clock.ahead += timedelta(seconds=30)
        return pyotp.TOTP(os.environ["E2E_TOTP_SECRET"]).at(clock.now())

    @outside.post("/setting", status_code=204)
    def choose_account(choice: Choice) -> None:
        """What BOT_BINANCE_ACCOUNT does. Demo Trading begins with a new account every time."""
        if choice.account == "demo":
            mine["demo"] = demo_customer(stand_in, next(numbers), clock.now())
        settings.binance_account = choice.account
        program.start_again()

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
        mine["demo"].orders.clear()
        mine["demo"].set_funds(USDT="5000", BTC="0.05")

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
    )
    clock = Clock()
    engine = make_engine(settings)
    set_up_database(engine, "paper")
    with make_database(engine).begin() as db:
        accounts.create_account(
            db,
            settings,
            clock.now(),
            os.environ["E2E_USERNAME"],
            os.environ["E2E_PASSWORD"],
            os.environ["E2E_TOTP_SECRET"],
        )
    set_up_logging()
    # The clock jumps, so the sync program has to show more often that it is running.
    sync_program.SEEN_EVERY = 1
    sync_program.PRICES_EVERY = 1
    shorten_history()
    stand_in = StandIn(clock.now)
    # The first two are traded. The others are only the way from a coin to its price in USDT.
    for coin in ("BTC", "SOL", "BNB", "EUR", "NEW"):
        stand_in.add_pair(coin, "USDT")
    program = SyncProgram(lambda: QuickWorker(settings, engine, http=stand_in.http, now=clock.now))

    app = create_app(settings)
    app.dependency_overrides[utc_now] = clock.now
    add_stand_in(app, stand_in, clock, settings, program)
    move_prices(stand_in, clock.now())
    uvicorn.run(app, host="127.0.0.1", port=8100, log_config=None)


if __name__ == "__main__":
    main()
