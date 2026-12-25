"""You, for tests: someone with an account at the stand-in for Binance."""

import secrets
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from itertools import pairwise
from typing import Any

from pydantic import SecretStr
from sqlalchemy import func, select, text

from app.core.db import Database
from app.core.settings import AccountKind, Settings
from app.portfolio import connection
from app.portfolio.models import (
    BalanceDifference,
    BinanceCredential,
    Figures,
    Lot,
    PortfolioSnapshot,
    SnapshotAsset,
    SyncRun,
)
from stand_in import Customer, QuickWorker, StandIn


@dataclass
class Clock:
    """A clock the test moves by hand."""

    now: datetime = datetime(2026, 3, 2, 9, 0, 0, tzinfo=UTC)

    def advance(self, **step: float) -> datetime:
        self.now += timedelta(**step)
        return self.now


@dataclass
class Owner:
    database: Database
    settings: Settings
    stand_in: StandIn
    clock: Clock
    worker: QuickWorker
    secrets: dict[str, str] = field(default_factory=dict)

    @property
    def kind(self) -> AccountKind:
        return self.settings.binance_account

    def open_account(
        self, uid: int, api_key: str | None = None, secret: str | None = None
    ) -> Customer:
        """With a read-only key of the classic kind, which is new unless you bring one."""
        api_key, secret = api_key or secrets.token_hex(32), secret or secrets.token_hex(32)
        self.secrets[api_key] = secret
        return self.stand_in.add_customer(self.kind, uid, api_key, secret=secret)

    def enter_key(self, customer: Customer, secret: str | None = None) -> None:
        api_key = SecretStr(customer.api_key)
        entered = SecretStr(secret or self.secrets[customer.api_key])
        now = self.clock.now
        with self.database.begin() as db:
            connection.store_key(db, self.settings, now, api_key, entered, actor="tester")

    def credential(self) -> BinanceCredential | None:
        with self.database() as db:
            return connection.current_credential(db, self.kind)

    def connect(self, customer: Customer) -> SyncRun:
        """Up to and including the first sync."""
        self.enter_key(customer)
        self.worker.do_what_is_due()
        credential = self.credential()
        assert credential is not None
        assert credential.status == "connected", credential.status_reason
        return self.work()

    def disconnect(self) -> None:
        with self.database.begin() as db:
            assert connection.disconnect(db, self.kind, self.clock.now, actor="tester")

    def ask_for_sync(self, **later: float) -> None:
        now = self.clock.advance(**later)
        with self.database.begin() as db:
            credential = connection.current_credential(db, self.kind)
            assert credential is not None
            assert credential.account_id is not None
            assert connection.request_sync(db, now, credential.account_id, "manual")

    def sync(self, **later: float) -> SyncRun:
        self.ask_for_sync(**later)
        return self.work()

    def work(self, worker: QuickWorker | None = None) -> SyncRun:
        """Lets the sync program do one thing. Returns the sync that it left behind."""
        (worker or self.worker).do_what_is_due()
        with self.database() as db:
            return db.scalars(select(SyncRun).order_by(SyncRun.id.desc()).limit(1)).one()

    def figures(self) -> Figures:
        """Lets the sync program bring the figures up to date."""
        self.worker.work_out_figures()
        with self.database() as db:
            return db.scalars(select(Figures).order_by(Figures.account_id.desc()).limit(1)).one()

    def days(self) -> list[PortfolioSnapshot]:
        with self.database() as db:
            return list(db.scalars(select(PortfolioSnapshot).order_by(PortfolioSnapshot.day)))

    def assets(self, day: date | None = None) -> dict[str, SnapshotAsset]:
        """On the last day, or on another one."""
        day = day or self.days()[-1].day
        with self.database() as db:
            rows = db.scalars(select(SnapshotAsset).where(SnapshotAsset.day == day))
            return {row.asset: row for row in rows}

    def assert_figures_balance(self, customer: Customer) -> None:
        """The check from section 7 of the proposal, for every day. Expects only one account."""
        days = self.days()
        rounding = Decimal("1e-16")
        for day in days:
            gained = day.value - (day.put_in - day.taken_out)
            explained = day.realised + day.unrealised + day.rewards + day.withdrawn_gains
            assert abs(gained - (explained - day.withdrawal_fees)) < rounding, day.day
            assets = self.assets(day.day).values()
            assert abs(day.value - sum(row.value for row in assets)) < rounding, day.day
            assert abs(day.value - day.unrealised - sum(row.cost for row in assets)) < rounding
        assert all(after.day - before.day == timedelta(days=1) for before, after in pairwise(days))

        owned = {coin: customer.total(coin) for coin in customer.coins()}
        coins = self.assets()
        assert {coin: row.quantity for coin, row in coins.items() if row.quantity} == owned
        with self.database() as db:
            left = db.execute(select(Lot.asset, func.sum(Lot.remaining)).group_by(Lot.asset))
            # The coins that an open short sold are still in your lots.
            assert {coin: amount for coin, amount in left if amount} == {
                coin: row.quantity + row.in_shorts for coin, row in coins.items() if coin != "USDT"
            }

    def history(self) -> dict[str, list[Any]]:
        """What a sync may never change once it is there."""
        with self.database() as db:
            return {
                table: [
                    tuple(row)
                    for row in db.execute(text(f"SELECT * FROM {table} ORDER BY id"))  # noqa: S608
                ]
                for table in ("raw_records", "transactions", "ledger_entries")
            }

    def differences(self) -> dict[str, BalanceDifference]:
        with self.database() as db:
            return {row.asset: row for row in db.scalars(select(BalanceDifference))}

    def explanation(self, coin: str) -> str:
        explanation = self.differences()[coin].explanation
        assert explanation is not None, f"{coin} adds up"
        return explanation

    def count(self, table: Any) -> int:
        with self.database() as db:
            return db.scalar(select(func.count()).select_from(table)) or 0

    def assert_adds_up(self, customer: Customer) -> None:
        found = self.differences()
        assert {coin: row.explanation for coin, row in found.items() if row.explanation} == {}
        assert {coin: row.ledger_amount for coin, row in found.items() if row.ledger_amount} == {
            coin: customer.total(coin) for coin in customer.coins()
        }
