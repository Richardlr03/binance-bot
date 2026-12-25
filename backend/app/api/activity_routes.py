"""Lists of what happened, with filters and a search."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import AwareDatetime, BaseModel

from app.api.amounts import Exact, Rounded
from app.api.deps import CurrentDatabase, CurrentSettings, require_account, require_sign_in
from app.portfolio import activity
from app.portfolio.activity import Kind, OrderState, Page, Side, Wanted
from app.portfolio.models import Role

public = APIRouter(prefix="/api")
private = APIRouter(prefix="/api", dependencies=[Depends(require_sign_in)])


class Amount(BaseModel):
    asset: str
    amount: Exact
    wallet: str | None
    role: Role
    # Empty when nothing says what it was worth, and until the figures were worked out.
    usdt_value: Rounded | None


class TransactionRow(BaseModel):
    """All trades of an order together, or anything else that happened."""

    id: str
    type: Kind
    occurred_at: datetime
    # The coin that was bought or sold, or that came or went.
    coin: str | None
    # The average, when an order was filled in parts.
    price: Rounded | None
    price_in: str
    by_hand: bool
    note: str | None
    amounts: list[Amount]
    profit: Rounded | None


class TransactionList(BaseModel):
    total: int
    page_size: int
    fees: Rounded
    # They are not part of the sum. All of them are, until the figures were worked out.
    fees_without_value: int
    rows: list[TransactionRow]


class TypeCount(BaseModel):
    type: Kind
    count: int


class Choices(BaseModel):
    types: list[TypeCount]
    coins: list[str]


class OrderRow(BaseModel):
    symbol: str
    # The coin that it buys or sells, and what its prices are in.
    coin: str | None
    price_in: str | None
    # As text, because it can be too long for a number in a browser.
    order_id: str
    side: str
    type: str
    status: str
    price: Exact | None
    stop_price: Exact | None
    quantity: Exact
    executed_quantity: Exact
    placed_at: datetime
    average_price: Rounded | None
    value: Rounded | None
    fees: Rounded | None
    profit: Rounded | None


class OrderList(BaseModel):
    total: int
    page_size: int
    rows: list[OrderRow]


def _wanted(
    coin: Annotated[str | None, Query(max_length=30)] = None,
    since: AwareDatetime | None = None,
    until: AwareDatetime | None = None,
    search: Annotated[str, Query(max_length=100)] = "",
) -> Wanted:
    """The page shows times on your own clock, so only the browser knows when your days begin."""
    if since and until and since >= until:
        raise HTTPException(422, "The first day is after the last one.")
    return Wanted(coin, since, until, search.strip())


def _page(page: Annotated[int, Query(ge=1, le=1_000_000)] = 1) -> Page:
    return Page(page)


WantedRows = Annotated[Wanted, Depends(_wanted)]
WantedPage = Annotated[Page, Depends(_page)]


@private.get("/transactions")
def transactions(
    settings: CurrentSettings,
    database: CurrentDatabase,
    wanted: WantedRows,
    page: WantedPage,
    kind: Annotated[Kind | None, Query(alias="type")] = None,
    with_fee: bool = False,
) -> TransactionList:
    with database() as db:
        account = require_account(db, settings)
        found = activity.transactions(db, account.id, wanted, page, kind=kind, with_fee=with_fee)
        return TransactionList(
            total=found.total,
            page_size=page.size,
            fees=found.fees,
            fees_without_value=found.fees_without_value,
            rows=[
                TransactionRow(
                    id=row.id,
                    type=row.kind,
                    occurred_at=row.occurred_at,
                    coin=row.coin,
                    price=row.price,
                    price_in=row.price_in,
                    by_hand=row.by_hand,
                    note=row.note,
                    amounts=[
                        Amount.model_validate(part, from_attributes=True) for part in row.parts
                    ],
                    profit=row.profit,
                )
                for row in found.rows
            ],
        )


@private.get("/transactions/choices")
def choices(settings: CurrentSettings, database: CurrentDatabase) -> Choices:
    """What the filters offer: only what is in your history."""
    with database() as db:
        account = require_account(db, settings)
        found = activity.choices(db, account.id)
        return Choices(
            types=[TypeCount(type=kind, count=count) for kind, count in found.kinds.items()],
            coins=found.coins,
        )


@private.get("/orders")
def orders(
    settings: CurrentSettings,
    database: CurrentDatabase,
    wanted: WantedRows,
    page: WantedPage,
    state: OrderState | None = None,
    side: Side | None = None,
) -> OrderList:
    with database() as db:
        account = require_account(db, settings)
        found = activity.orders(db, account, wanted, page, state=state, side=side)
        return OrderList(
            total=found.total,
            page_size=page.size,
            rows=[
                OrderRow(
                    symbol=row.symbol,
                    coin=row.coin,
                    price_in=row.price_in,
                    order_id=str(row.order_id),
                    side=row.side,
                    type=row.type,
                    status=row.status,
                    price=row.price,
                    stop_price=row.stop_price,
                    quantity=row.quantity,
                    executed_quantity=row.executed_quantity,
                    placed_at=row.placed_at,
                    average_price=row.average_price,
                    value=row.value,
                    fees=row.fees,
                    profit=row.profit,
                )
                for row in found.rows
            ],
        )
