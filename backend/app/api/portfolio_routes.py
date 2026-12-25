"""What you own, and whether your history adds up to it."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import AfterValidator, AwareDatetime, BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.amounts import Exact, Rounded
from app.api.deps import (
    CurrentDatabase,
    CurrentSession,
    CurrentSettings,
    Now,
    require_account,
    require_sign_in,
)
from app.core import audit
from app.core.db import one_moment
from app.core.models import AuditEntry
from app.engine import afresh
from app.portfolio import ledger, performance, report
from app.portfolio.compare import compare
from app.portfolio.connection import ConnectionProblem, current_account, start_again
from app.portfolio.ledger import ByHand
from app.portfolio.models import (
    BalanceDifference,
    ExchangeAccount,
    OpenOrder,
    TransactionType,
)
from app.portfolio.performance import NOTHING
from app.portfolio.records import DECIMALS, TOO_LARGE
from app.portfolio.streams import LAUNCH

public = APIRouter(prefix="/api")
private = APIRouter(prefix="/api", dependencies=[Depends(require_sign_in)])


class Holding(BaseModel):
    asset: str
    spot: Decimal
    funding: Decimal
    earn: Decimal
    in_orders: Decimal
    total: Decimal
    # Empty when Binance has no price, and until the figures were worked out for the first time.
    price: Exact | None
    value: Rounded | None
    # Empty while the figures do not include all of these coins yet, like everything below. What
    # open shorts got for the coins that they sold is taken off the cost.
    cost: Rounded | None
    # Also of the open shorts.
    unrealised: Rounded | None
    # How many coins they sold and will buy back, and how much they got.
    in_shorts: Exact | None
    shorts_entry: Rounded | None


class Order(BaseModel):
    symbol: str
    side: str
    type: str
    price: Decimal
    stop_price: Decimal
    quantity: Decimal
    executed_quantity: Decimal
    placed_at: datetime


class OtherWallet(BaseModel):
    name: str
    value_usdt: Decimal


class Difference(BaseModel):
    asset: str
    ledger_amount: Decimal
    binance_amount: Decimal
    difference: Decimal
    explanation: str


class Gap(BaseModel):
    title: str
    pairs: list[str]
    pair_count: int
    after: datetime
    before: datetime
    reason: str


class OpenRecord(BaseModel):
    title: str
    occurred_at: datetime
    reason: str
    needs_attention: bool


class Amount(BaseModel):
    asset: str
    amount: Decimal


class EntryByHand(BaseModel):
    id: int
    type: TransactionType
    occurred_at: datetime
    note: str | None
    amounts: list[Amount]


class Portfolio(BaseModel):
    # When the balances were read. Empty until the first sync has read them.
    as_of: datetime | None
    # Where the history in Demo Trading begins. Always empty for your real account.
    history_from: datetime | None
    holdings: list[Holding]
    open_orders: list[Order]
    other_wallets: list[OtherWallet]
    # Empty until the history was compared with the balances for the first time.
    compared_at: datetime | None
    coins_that_add_up: int
    differences: list[Difference]
    open_records: list[OpenRecord]
    gaps: list[Gap]
    by_hand: list[EntryByHand]


def _coin(value: str) -> str:
    coin = value.strip().upper()
    if not coin or not coin.isalnum():
        raise ValueError("not a coin")
    return coin


def _amount(value: Decimal) -> Decimal:
    if not value.is_finite() or not 0 < value < TOO_LARGE or round(value, DECIMALS) != value:
        raise ValueError("not an amount")
    return value


class NewAmount(BaseModel):
    asset: Annotated[str, Field(max_length=30), AfterValidator(_coin)]
    amount: Annotated[Decimal, AfterValidator(_amount)]


class NewEntry(BaseModel):
    type: Literal["deposit", "withdrawal", "reward", "convert"]
    occurred_at: AwareDatetime
    received: NewAmount | None = None
    given: NewAmount | None = None
    note: Annotated[str, Field(max_length=300)] = ""


@private.get("/portfolio")
def portfolio(settings: CurrentSettings, database: CurrentDatabase) -> Portfolio:
    with one_moment(database) as db:
        account = require_account(db, settings)
        orders = db.scalars(
            select(OpenOrder)
            .where(OpenOrder.account_id == account.id)
            .order_by(OpenOrder.placed_at.desc(), OpenOrder.order_id.desc(), OpenOrder.symbol)
        )
        compared = db.scalars(
            select(BalanceDifference)
            .where(BalanceDifference.account_id == account.id)
            .order_by(BalanceDifference.asset)
        ).all()
        explained = [row for row in compared if row.explanation is not None]
        return Portfolio(
            as_of=account.updated_at,
            history_from=account.history_from,
            holdings=_holdings(db, account),
            open_orders=[Order.model_validate(row, from_attributes=True) for row in orders],
            other_wallets=[
                OtherWallet(name=name, value_usdt=Decimal(value))
                for name, value in (account.other_wallets or {}).items()
            ],
            compared_at=compared[0].checked_at if compared else None,
            coins_that_add_up=len(compared) - len(explained),
            differences=[Difference.model_validate(row, from_attributes=True) for row in explained],
            open_records=[
                OpenRecord.model_validate(row, from_attributes=True)
                for row in report.open_records(db, account.id)
            ],
            gaps=[
                Gap.model_validate(row, from_attributes=True) for row in report.gaps(db, account.id)
            ],
            by_hand=[
                EntryByHand(
                    id=transaction.id,
                    type=transaction.type,
                    occurred_at=transaction.occurred_at,
                    note=transaction.note,
                    amounts=[Amount(asset=item.asset, amount=item.amount) for item in entries],
                )
                for transaction, entries in ledger.list_by_hand(db, account.id)
            ],
        )


def _holdings(db: Session, account: ExchangeAccount) -> list[Holding]:
    """The most valuable first, and at the end those without a price."""
    now = performance.latest(db, account)
    known = {coin.asset: coin for coin in now.coins} if now else {}
    held = report.holdings(db, account.id)
    owned = {row.asset for row in held}
    # Open shorts can have sold all that you had of a coin.
    held += [
        report.Holding(coin.asset, NOTHING, NOTHING, NOTHING, NOTHING)
        for coin in known.values()
        if coin.in_shorts and coin.asset not in owned
    ]
    found = []
    for row in held:
        coin = known.get(row.asset)
        price = coin.price if coin else None
        value = None if price is None else row.total * price
        # Right after a sync the figures can still be those from before a trade.
        counted = coin if coin and coin.quantity == row.total else None
        found.append(
            Holding(
                asset=row.asset,
                spot=row.spot,
                funding=row.funding,
                earn=row.earn,
                in_orders=row.in_orders,
                total=row.total,
                price=price,
                value=value,
                cost=counted.cost if counted else None,
                unrealised=None if value is None or counted is None else value - counted.cost,
                in_shorts=counted.in_shorts if counted else None,
                shorts_entry=counted.shorts_entry if counted else None,
            )
        )
    return sorted(found, key=lambda row: (row.value is None, -(row.value or 0), row.asset))


@private.post("/portfolio/start-again", status_code=202)
def start_history_again(
    signed_in: CurrentSession, settings: CurrentSettings, database: CurrentDatabase, now: Now
) -> None:
    """For after a reset of your virtual funds. The next sync begins with what you have then."""
    actor = signed_in.username
    try:
        with database.begin() as db:
            account = require_account(db, settings)
            if account.kind == "demo":
                afresh.start_again(db, now, actor, account.id)
            start_again(db, settings.binance_account, now, actor=actor)
    except ConnectionProblem as problem:
        raise HTTPException(409, str(problem)) from None


@private.post("/portfolio/entries", status_code=201)
def add_entry(
    new: NewEntry,
    signed_in: CurrentSession,
    settings: CurrentSettings,
    database: CurrentDatabase,
    now: Now,
) -> None:
    """For something that Binance cannot supply. It is always shown as added by hand."""
    if settings.binance_account == "demo":
        raise HTTPException(409, "In Demo Trading there is nothing to add by hand.")
    comes_in, goes_out = new.type != "withdrawal", new.type in {"withdrawal", "convert"}
    if comes_in != (new.received is not None) or goes_out != (new.given is not None):
        raise HTTPException(422, "Say which coin came in, which went out, or both for a trade.")
    if not LAUNCH <= new.occurred_at <= now:
        raise HTTPException(422, "Choose a time between the start of Binance and now.")
    with database.begin() as db:
        account = require_account(db, settings)
        entry_id = ledger.add_by_hand(
            db,
            account.id,
            ByHand(
                type=new.type,
                occurred_at=new.occurred_at,
                received=(new.received.asset, new.received.amount) if new.received else None,
                given=(new.given.asset, new.given.amount) if new.given else None,
                note=new.note.strip() or None,
            ),
        )
        compare(db, account.id, now)
        audit.record(
            db,
            now,
            actor=signed_in.username,
            category="portfolio",
            event="Entry added by hand",
            related_ids={"transaction": entry_id},
        )


@private.delete("/portfolio/entries/{entry_id}", status_code=204)
def remove_entry(
    entry_id: int,
    signed_in: CurrentSession,
    settings: CurrentSettings,
    database: CurrentDatabase,
    now: Now,
) -> None:
    with database.begin() as db:
        account = current_account(db, settings.binance_account)
        if account is None or not ledger.remove_by_hand(db, account.id, entry_id):
            raise HTTPException(404, "There is no entry like that. It may be removed already.")
        compare(db, account.id, now)
        audit.record(
            db,
            now,
            actor=signed_in.username,
            category="portfolio",
            event="Entry added by hand was removed",
            related_ids={"transaction": entry_id},
        )


class Problem(BaseModel):
    occurred_at: datetime
    severity: Literal["warning", "error"]
    event: str
    reason: str | None


@private.get("/problems")
def recent_problems(database: CurrentDatabase) -> list[Problem]:
    """The latest warnings and errors from the audit log."""
    with database.begin() as db:
        rows = db.scalars(
            select(AuditEntry)
            .where(AuditEntry.severity.in_(("warning", "error")))
            .order_by(AuditEntry.id.desc())
            .limit(20)
        )
        return [
            Problem.model_validate(
                {
                    "occurred_at": row.occurred_at,
                    "severity": row.severity,
                    "event": row.event,
                    "reason": row.details.get("reason") or row.details.get("problem"),
                }
            )
            for row in rows
        ]
