"""Reads what you own right now: balances in Spot, Funding and Simple Earn, and open orders.

Demo Trading only has Spot.
"""

from collections import defaultdict
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as insert_or_update
from sqlalchemy.orm import Session

from app.binance import endpoints
from app.binance.client import Binance
from app.binance.endpoints import Endpoint
from app.binance.errors import UnexpectedAnswer
from app.core.settings import AccountKind
from app.portfolio.models import Balance, ExchangeAccount, OpenOrder, TradingPair, Wallet
from app.portfolio.records import (
    NotUnderstood,
    Record,
    moment,
    number,
    positive,
    spot_balances,
    text,
)
from app.risk.rules import rules_to_keep

PAIRS_LAST = timedelta(days=1)
PAGE = 100
TRIES = 5


@dataclass
class Holdings:
    # The moment, on Binance's clock, at which exactly this was in Spot.
    as_of: datetime
    # What Binance said about Spot, word for word.
    spot: Record
    # Per wallet and coin: what is free, and what is locked in orders or on its way out.
    amounts: dict[tuple[Wallet, str], tuple[Decimal, Decimal]]
    open_orders: list[dict[str, Any]] = field(default_factory=list)
    other_wallets: dict[str, str] = field(default_factory=dict)
    account_type: str | None = None
    maker_fee: Decimal | None = None
    taker_fee: Decimal | None = None


def read_holdings(binance: Binance, kind: AccountKind, known_coins: Collection[str]) -> Holdings:
    try:
        holdings = _read_spot(binance)
        if kind == "real":
            _leave_out_simple_earn(holdings, known_coins)
            _read_other_wallets(binance, holdings)
            _read_simple_earn(binance, holdings)
        holdings.open_orders = [
            _open_order(row) for row in _list(binance.get(endpoints.OPEN_ORDERS))
        ]
        return holdings
    except NotUnderstood as problem:
        raise UnexpectedAnswer(f"Your balances cannot be read: {problem.reason}.") from None


def _read_spot(binance: Binance) -> Holdings:
    """The balances in Spot, and a moment at which they were exactly this.

    The moment lies between two equal answers, so nothing happened in between. That makes it certain
    for every trade whether these balances include it.
    """
    before = spot_balances(binance.get(endpoints.ACCOUNT, omitZeroBalances="true"))
    for _ in range(TRIES):
        time = binance.get(endpoints.SERVER_TIME)
        account = binance.get(endpoints.ACCOUNT, omitZeroBalances="true")
        now = spot_balances(account)
        if now != before:
            before = now
            continue
        holdings = Holdings(
            as_of=moment(time, "serverTime"),
            spot=account,
            amounts={("spot", coin): amounts for coin, amounts in now.items()},
            account_type=str(account.get("accountType") or "") or None,
        )
        fees = account.get("commissionRates")
        if isinstance(fees, Mapping):
            holdings.maker_fee, holdings.taker_fee = number(fees, "maker"), number(fees, "taker")
        return holdings
    raise UnexpectedAnswer("They kept changing in the meantime.")


def _leave_out_simple_earn(holdings: Holdings, known_coins: Collection[str]) -> None:
    """Spot also lists coins that are in Simple Earn, with LD in front of their name.

    They are read from Simple Earn itself. LDO is a real coin.
    """
    for wallet, coin in list(holdings.amounts):
        if coin.startswith("LD") and coin not in known_coins and coin[2:] in known_coins:
            del holdings.amounts[wallet, coin]


def _read_other_wallets(binance: Binance, holdings: Holdings) -> None:
    """Funding in detail. The other wallets only by name and value, because they are not used."""
    wallets = _list(
        binance.get(endpoints.WALLETS, needBalanceDetail="true", quoteAsset="USDT"),
    )
    for wallet in wallets:
        name, value = text(wallet, "walletName"), number(wallet, "balance")
        if name == "Funding":
            coins = wallet.get("assetBalances")
            if value > 0 and not coins:
                raise UnexpectedAnswer("Binance did not say which coins are in Funding.")
            for row in _list(coins or []):
                holdings.amounts["funding", text(row, "asset")] = (
                    positive(row, "free"),
                    positive(row, "locked")
                    + positive(row, "freeze")
                    + positive(row, "withdrawing"),
                )
        elif name not in {"Spot", "Earn"} and value != 0:
            holdings.other_wallets[name] = str(value)


def _read_simple_earn(binance: Binance, holdings: Holdings) -> None:
    flexible: dict[str, Decimal] = defaultdict(Decimal)
    locked: dict[str, Decimal] = defaultdict(Decimal)
    for row in _all_pages(binance, endpoints.EARN_FLEXIBLE):
        flexible[text(row, "asset")] += positive(row, "totalAmount")
    for row in _all_pages(binance, endpoints.EARN_LOCKED):
        locked[text(row, "asset")] += positive(row, "amount")
    for coin in flexible.keys() | locked.keys():
        holdings.amounts["earn", coin] = flexible[coin], locked[coin]


def _all_pages(binance: Binance, endpoint: Endpoint) -> list[Record]:
    rows: list[Record] = []
    page = 1
    while True:
        answer = binance.get(endpoint, current=page, size=PAGE)
        found = _list(answer.get("rows") if isinstance(answer, dict) else None)
        rows += found
        if len(found) < PAGE:
            return rows
        page += 1


def _open_order(row: Record) -> dict[str, Any]:
    return {
        "symbol": text(row, "symbol"),
        "order_id": int(text(row, "orderId")),
        "side": text(row, "side"),
        "type": text(row, "type"),
        "price": positive(row, "price"),
        "stop_price": positive(row, "stopPrice") if "stopPrice" in row else Decimal(0),
        "quantity": positive(row, "origQty"),
        "executed_quantity": positive(row, "executedQty"),
        "placed_at": moment(row, "time"),
    }


def _list(value: Any) -> list[Record]:
    if isinstance(value, list) and all(isinstance(row, dict) for row in value):
        return value
    raise UnexpectedAnswer("Binance's answer about your balances has no list.")


def save_holdings(db: Session, account_id: int, holdings: Holdings) -> None:
    """Replaces what was read before."""
    db.execute(delete(Balance).where(Balance.account_id == account_id))
    db.execute(delete(OpenOrder).where(OpenOrder.account_id == account_id))
    balances = [
        {
            "account_id": account_id,
            "wallet": wallet,
            "asset": asset,
            "free": free,
            "locked": locked,
            "as_of": holdings.as_of,
        }
        for (wallet, asset), (free, locked) in holdings.amounts.items()
        if free or locked
    ]
    if balances:
        db.execute(insert(Balance), balances)
    if holdings.open_orders:
        db.execute(
            insert(OpenOrder), [{"account_id": account_id, **row} for row in holdings.open_orders]
        )
    db.execute(
        update(ExchangeAccount)
        .where(ExchangeAccount.id == account_id)
        .values(
            account_type=holdings.account_type,
            maker_fee=holdings.maker_fee,
            taker_fee=holdings.taker_fee,
            other_wallets=holdings.other_wallets,
            updated_at=holdings.as_of,
        )
    )


def pairs_are_fresh(db: Session, now: datetime) -> bool:
    updated_at = db.scalar(select(func.max(TradingPair.updated_at)))
    return updated_at is not None and now - updated_at < PAIRS_LAST


def read_pairs(binance: Binance) -> list[dict[str, Any]]:
    """Every trading pair, also those that no longer trade, because you may have traded them."""
    answer = binance.get(endpoints.EXCHANGE_INFO, showPermissionSets="false")
    try:
        return [
            {
                "symbol": text(row, "symbol"),
                "base_asset": text(row, "baseAsset"),
                "quote_asset": text(row, "quoteAsset"),
                "status": text(row, "status"),
                "rules": rules_to_keep(row),
            }
            for row in _list(answer.get("symbols") if isinstance(answer, dict) else None)
        ]
    except NotUnderstood as problem:
        raise UnexpectedAnswer(f"The trading pairs cannot be read: {problem.reason}.") from None


def save_pairs(db: Session, pairs: list[dict[str, Any]], now: datetime) -> None:
    """A pair that Binance removed stays here, because old trades still refer to it."""
    if not pairs:
        raise UnexpectedAnswer("Binance's list of trading pairs is empty.")
    statement = insert_or_update(TradingPair)
    db.execute(
        statement.on_conflict_do_update(
            index_elements=["symbol"],
            set_={
                name: statement.excluded[name]
                for name in ("base_asset", "quote_asset", "status", "rules", "updated_at")
            },
        ),
        [{**pair, "updated_at": now} for pair in pairs],
    )
