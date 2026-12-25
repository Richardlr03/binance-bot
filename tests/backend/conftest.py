"""Tests run against real PostgreSQL, each in a new database that is deleted afterwards."""

import secrets
from base64 import b64encode
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import psycopg
import pyotp
import pytest
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from psycopg import sql
from pydantic import SecretStr
from sqlalchemy import Engine

from app.api.deps import CSRF_COOKIE, CSRF_HEADER
from app.api.main import create_app
from app.binance import stream
from app.core import accounts
from app.core.clock import utc_now
from app.core.db import Database, make_database, make_engine
from app.core.migrate import set_up_database
from app.core.sealing import new_private_key, public_key_of
from app.core.settings import AccountKind, Settings, WorkerSettings
from app.portfolio import streams
from app.portfolio.streams import STREAMS, Source
from bot import Bot, QuickEngine, Scripted
from exchange import Exchange
from owner import Clock, Owner
from stand_in import QuickWorker, StandIn

ORIGIN = "https://localhost"


@dataclass(frozen=True)
class Person:
    """The test account. Its values are made up for each run."""

    username: str = "tester"
    password: str = field(default_factory=lambda: secrets.token_urlsafe(16))
    totp_secret: str = field(default_factory=pyotp.random_base32)

    def code(self, now: datetime) -> str:
        return pyotp.TOTP(self.totp_secret).at(now)

    def form(self, now: datetime, **changes: str) -> dict[str, str]:
        return {
            "username": self.username,
            "password": self.password,
            "code": self.code(now),
        } | changes


class DatabaseServer:
    """The in-memory server from deploy/local/compose.yaml. It never holds real data."""

    address = "test:test@127.0.0.1:5434"

    def __init__(self) -> None:
        self.sealing_private_key = new_private_key()

    def run(self, statement: str, *names: str) -> None:
        with psycopg.connect(f"postgresql://{self.address}/postgres", autocommit=True) as c:
            c.execute(sql.SQL(statement).format(*map(sql.Identifier, names)))

    def settings_for(self, name: str, binance_account: AccountKind = "real") -> Settings:
        return Settings(
            _env_file=None,
            environment="paper",
            binance_account=binance_account,
            database_url=SecretStr(f"postgresql+psycopg://{self.address}/{name}"),
            secret_key=SecretStr(b64encode(secrets.token_bytes(32)).decode()),
            sealing_public_key=public_key_of(self.sealing_private_key),
            allowed_hosts=["localhost"],
            allowed_origins=[ORIGIN],
        )


type NewDatabase = Callable[[], Settings]


def new_name() -> str:
    return f"test_{secrets.token_hex(6)}"


@pytest.fixture(autouse=True)
def quick_password_hashing(monkeypatch: pytest.MonkeyPatch) -> None:
    """The same method with less work, because the tests hash hundreds of passwords."""
    quick = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)
    monkeypatch.setattr(accounts, "_hasher", quick)
    monkeypatch.setattr(accounts, "_DUMMY_HASH", quick.hash("no account has this password"))


@pytest.fixture(scope="session")
def server() -> DatabaseServer:
    return DatabaseServer()


@pytest.fixture(scope="session")
def template(server: DatabaseServer) -> Iterator[str]:
    """A migrated database that each test copies, which is much faster than migrating again."""
    name = new_name()
    server.run("CREATE DATABASE {}", name)
    try:
        engine = make_engine(server.settings_for(name))
        set_up_database(engine, "paper")
        engine.dispose()
        yield name
    finally:
        server.run("DROP DATABASE {} WITH (FORCE)", name)


@pytest.fixture
def empty_database(server: DatabaseServer) -> Iterator[NewDatabase]:
    """Makes databases with nothing in them."""
    names: list[str] = []

    def new() -> Settings:
        name = new_name()
        server.run("CREATE DATABASE {}", name)
        names.append(name)
        return server.settings_for(name)

    yield new
    for name in names:
        server.run("DROP DATABASE {} WITH (FORCE)", name)


@pytest.fixture
def binance_account() -> AccountKind:
    """Your real account, because everything exists there. test_demo.py chooses the other one."""
    return "real"


@pytest.fixture
def settings(
    server: DatabaseServer, template: str, binance_account: AccountKind
) -> Iterator[Settings]:
    name = new_name()
    server.run("CREATE DATABASE {} TEMPLATE {}", name, template)
    yield server.settings_for(name, binance_account)
    server.run("DROP DATABASE {} WITH (FORCE)", name)


@pytest.fixture
def engine(settings: Settings) -> Iterator[Engine]:
    engine = make_engine(settings, check_first=False)
    yield engine
    engine.dispose()


@pytest.fixture
def database(engine: Engine) -> Database:
    return make_database(engine)


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def stand_in(clock: Clock) -> Iterator[StandIn]:
    """Every test also checks that the app only asked for what Binance allows."""
    stand_in = StandIn(lambda: clock.now)
    yield stand_in
    assert stand_in.violations == []


@pytest.fixture(autouse=True)
def nobody_listens(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test may open a connection to Binance."""
    nobody = "ws://127.0.0.1:9"
    monkeypatch.setattr(stream, "ADDRESSES", dict.fromkeys(stream.ADDRESSES, nobody))
    monkeypatch.setattr(stream, "PRICES", dict.fromkeys(stream.PRICES, nobody))


@pytest.fixture
def worker_settings(settings: Settings, server: DatabaseServer) -> WorkerSettings:
    return WorkerSettings(
        _env_file=None,
        **settings.model_dump(),
        sealing_private_key=SecretStr(server.sealing_private_key),
    )


@pytest.fixture
def worker(
    worker_settings: WorkerSettings, engine: Engine, stand_in: StandIn, clock: Clock
) -> QuickWorker:
    return QuickWorker(worker_settings, engine, http=stand_in.http, now=lambda: clock.now)


@pytest.fixture
def owner(
    database: Database, settings: Settings, stand_in: StandIn, clock: Clock, worker: QuickWorker
) -> Owner:
    return Owner(database, settings, stand_in, clock, worker)


def open_exchange(clock: Clock) -> Exchange:
    """One BTC costs 50,000 USDT there, and one ETH 4,000."""
    exchange = Exchange(lambda: clock.now)
    exchange.open_market("BTC", "50000")
    exchange.open_market("ETH", "4000")
    return exchange


def open_bot(settings: WorkerSettings, engine: Engine, exchange: Exchange, clock: Clock) -> Bot:
    worker = QuickWorker(settings, engine, http=exchange.http, now=lambda: clock.now)
    owner = Owner(make_database(engine), settings, exchange, clock, worker)
    me = owner.open_account(1, *BOT_KEY)
    me.permissions["enableSpotAndMarginTrading"] = True
    me.set_funds(USDT="10000")
    scripted = Scripted()
    program = QuickEngine(settings, engine, exchange, scripted, clock)
    return Bot(owner, exchange, me, clock, scripted, settings, engine, program)


# Of the account that every test of the bot uses.
BOT_KEY = secrets.token_hex(32), secrets.token_hex(32)


@pytest.fixture(scope="session")
def connected(server: DatabaseServer, template: str) -> Iterator[tuple[WorkerSettings, datetime]]:
    """A database whose account is connected already. Tests of the bot begin with a copy of it."""
    name, clock = new_name(), Clock()
    server.run("CREATE DATABASE {} TEMPLATE {}", name, template)
    settings = WorkerSettings(
        _env_file=None,
        **server.settings_for(name, "demo").model_dump(),
        sealing_private_key=SecretStr(server.sealing_private_key),
    )
    engine = make_engine(settings)
    with pytest.MonkeyPatch.context() as patch:
        only_trades(patch)
        bot = open_bot(settings, engine, open_exchange(clock), clock)
        bot.owner.connect(bot.me)
    engine.dispose()
    yield settings, clock.now
    server.run("DROP DATABASE {} WITH (FORCE)", name)


def only_trades(monkeypatch: pytest.MonkeyPatch) -> None:
    chosen = tuple(stream for stream in STREAMS if stream.name in ("orders", "trades"))
    monkeypatch.setattr(streams, "STREAMS", chosen)


@pytest.fixture
def bot(
    server: DatabaseServer,
    connected: tuple[WorkerSettings, datetime],
    clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Bot]:
    """In Demo Trading, with 10,000 USDT."""
    only_trades(monkeypatch)
    prepared, clock.now = connected
    name = new_name()
    copied = f"{prepared.database_url.get_secret_value().rpartition('/')[0]}/{name}"
    settings = prepared.model_copy(update={"database_url": SecretStr(copied)})
    server.run(
        "CREATE DATABASE {} TEMPLATE {}",
        name,
        prepared.database_url.get_secret_value().rpartition("/")[2],
    )
    engine = make_engine(settings, check_first=False)
    bot = open_bot(settings, engine, open_exchange(clock), clock)
    bot.round()
    yield bot
    engine.dispose()
    server.run("DROP DATABASE {} WITH (FORCE)", name)
    assert bot.exchange.violations == []
    assert bot.exchange.hosts == {"demo-api.binance.com"}


@pytest.fixture
def running(bot: Bot) -> Bot:
    """With one strategy, "A", that runs every hour for BTC."""
    bot.set_limits()
    bot.add_strategy()
    bot.start()
    return bot


@pytest.fixture
def short_history(monkeypatch: pytest.MonkeyPatch) -> None:
    """A little over a year instead of everything since 2017, so that a sync takes seconds."""
    real = Source.available_from
    monkeypatch.setattr(
        Source, "available_from", lambda self, now: max(real(self, now), now - timedelta(days=400))
    )


type Only = Callable[..., None]


@pytest.fixture
def only(monkeypatch: pytest.MonkeyPatch, short_history: None) -> Only:
    """Leaves out the kinds of records that a test does not need."""

    def only(*names: str) -> None:
        chosen = tuple(stream for stream in STREAMS if stream.name in names)
        monkeypatch.setattr(streams, "STREAMS", chosen)

    return only


@pytest.fixture
def person(database: Database, settings: Settings, clock: Clock) -> Person:
    person = Person()
    with database.begin() as db:
        accounts.create_account(
            db, settings, clock.now, person.username, person.password, person.totp_secret
        )
    return person


@contextmanager
def open_browser(settings: Settings, clock: Clock) -> Iterator[TestClient]:
    app = create_app(settings)
    app.dependency_overrides[utc_now] = lambda: clock.now
    with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
        yield client


@pytest.fixture
def client(settings: Settings, clock: Clock) -> Iterator[TestClient]:
    """A browser on the dashboard's own page."""
    with open_browser(settings, clock) as client:
        yield client


@pytest.fixture
def signed_in(client: TestClient, person: Person, clock: Clock) -> TestClient:
    sign_in(client, person, clock)
    return client


def sign_in(client: TestClient, person: Person, clock: Clock) -> None:
    assert client.post("/api/session", json=person.form(clock.now)).status_code == 200
    client.headers[CSRF_HEADER] = client.cookies[CSRF_COOKIE]


@dataclass(frozen=True)
class Dashboard:
    """The pages about the bot, with the bot itself working behind them."""

    bot: Bot
    client: TestClient
    person: Person

    def code(self) -> str:
        """The next one, because each works only once."""
        return self.person.code(self.bot.clock.advance(seconds=30))

    def get(self, path: str, **params: Any) -> Any:
        response = self.client.get(f"/api{path}", params=params)
        assert response.status_code == 200, response.text
        return response.json()

    def send(self, method: str, path: str, body: Any = None) -> Any:
        response = self.client.request(method, f"/api{path}", json=body)
        assert response.status_code < 300, response.text
        return response.json() if response.content else None

    def refused(self, method: str, path: str, body: Any = None) -> tuple[int, str]:
        response = self.client.request(method, f"/api{path}", json=body)
        assert response.status_code >= 400, response.text
        return response.status_code, response.json()["detail"]


@pytest.fixture
def dashboard(bot: Bot) -> Iterator[Dashboard]:
    person = Person()
    values = bot.settings.model_dump(include=set(Settings.model_fields))
    settings = Settings(_env_file=None, **values)
    with bot.database.begin() as db:
        accounts.create_account(
            db, settings, bot.clock.now, person.username, person.password, person.totp_secret
        )
    with open_browser(settings, bot.clock) as client:
        sign_in(client, person, bot.clock)
        yield Dashboard(bot, client, person)
