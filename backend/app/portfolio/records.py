"""Turns what Binance sends into amounts that came in or went out.

Nothing here is guessed. A record that is not final yet is `Waiting`, and one that this app does not
understand raises `NotUnderstood`. Both stay visible until they are solved.

docs/decisions/0004-binance-history.md says which readings are confirmed, and which ones only your
real account can confirm.
"""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from app.core.clock import from_milliseconds
from app.portfolio.models import Role, TransactionType, Wallet

type Record = Mapping[str, Any]
# The two coins of every trading pair: the one that is traded, and the one it is priced in.
type Pairs = Mapping[str, tuple[str, str]]

DECIMALS = 18
TOO_LARGE = Decimal(10) ** 20


@dataclass(frozen=True)
class Entry:
    asset: str
    amount: Decimal
    wallet: Wallet | None
    role: Role


@dataclass(frozen=True)
class Event:
    type: TransactionType
    occurred_at: datetime
    entries: tuple[Entry, ...]
    symbol: str | None = None
    note: str | None = None
    # The order that a trade belongs to.
    order_id: int | None = None


@dataclass(frozen=True)
class Waiting:
    """Not final yet. The next sync looks at it again."""

    reason: str
    asset: str | None = None


# None means that it is final, but nothing changed hands. A cancelled withdrawal is one example.
type Reading = Event | Waiting | None
type Reader = Callable[[Record, str, Pairs], Reading]


@dataclass(frozen=True)
class Found:
    """A record, with the name that tells it apart from the others in its list."""

    binance_id: str
    record: Record
    occurred_at: datetime


class NotUnderstood(Exception):
    def __init__(self, reason: str, asset: str | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.asset = asset


# --- Reading single fields ---


def text(record: Record, name: str) -> str:
    value = record.get(name)
    if value is None or value == "" or isinstance(value, dict | list | bool):
        raise NotUnderstood(f'"{name}" is missing')
    return str(value)


def number(record: Record, name: str) -> Decimal:
    """An amount, exactly as Binance wrote it. It is never rounded."""
    value = text(record, name)
    try:
        amount = Decimal(value)
    except InvalidOperation:
        raise NotUnderstood(f'"{name}" is not a number: {value[:40]}') from None
    if not amount.is_finite() or abs(amount) >= TOO_LARGE:
        raise NotUnderstood(f'"{name}" is not a usable number: {value[:40]}')
    if round(amount, DECIMALS) != amount:
        raise NotUnderstood(f'"{name}" has more than {DECIMALS} decimals: {value[:60]}')
    return amount


def positive(record: Record, name: str) -> Decimal:
    amount = number(record, name)
    if amount < 0:
        raise NotUnderstood(f'"{name}" is negative: {amount}')
    return amount


def spot_balances(account: Record) -> dict[str, tuple[Decimal, Decimal]]:
    """For every coin in Spot, how much of it is free and how much is locked in orders."""
    rows = account.get("balances")
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise NotUnderstood('"balances" is not a list of coins')
    return {text(row, "asset"): (positive(row, "free"), positive(row, "locked")) for row in rows}


def yes_or_no(record: Record, name: str) -> bool:
    value = record.get(name)
    if not isinstance(value, bool):
        raise NotUnderstood(f'"{name}" is not yes or no')
    return value


def moment(record: Record, name: str) -> datetime:
    """Binance writes most times as milliseconds, and some as text in UTC."""
    value = record.get(name)
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return from_milliseconds(value)
    try:
        return datetime.strptime(str(value), "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
    except ValueError:
        raise NotUnderstood(f'"{name}" is not a time') from None


def _event(
    kind: TransactionType,
    occurred_at: datetime,
    entries: Iterable[Entry],
    *,
    symbol: str | None = None,
    note: str | None = None,
    order_id: int | None = None,
) -> Event:
    # A fee of zero, for example, did not change anything.
    changed = tuple(entry for entry in entries if entry.amount != 0)
    return Event(kind, occurred_at, changed, symbol, note, order_id)


def _unknown_status(status: object, asset: str | None) -> NotUnderstood:
    return NotUnderstood(f"unknown status: {str(status)[:40]}", asset)


# --- One reader for each kind of record ---


def starting_funds(record: Record, _: str, __: Pairs) -> Reading:
    """What a Demo Trading history begins with. Binance does not say where those coins came from."""
    balances = spot_balances(record["account"])
    return _event(
        "starting funds",
        moment(record, "serverTime"),
        [
            Entry(coin, free + locked, "spot", "received")
            for coin, (free, locked) in balances.items()
        ],
    )


def trade(record: Record, symbol: str, pairs: Pairs) -> Reading:
    """The coin that was bought or sold comes first."""
    if symbol not in pairs:
        raise NotUnderstood(f"unknown trading pair: {symbol}")
    base, quote = pairs[symbol]
    quantity, value = positive(record, "qty"), positive(record, "quoteQty")
    bought = yes_or_no(record, "isBuyer")
    received = Entry(base, quantity, "spot", "received"), Entry(quote, -value, "spot", "given")
    given = Entry(base, -quantity, "spot", "given"), Entry(quote, value, "spot", "received")
    fee = positive(record, "commission")
    paid = [Entry(text(record, "commissionAsset"), -fee, "spot", "fee")] if fee else []
    return _event(
        "trade",
        moment(record, "time"),
        [*(received if bought else given), *paid],
        symbol=symbol,
        order_id=int(positive(record, "orderId")),
    )


def order(record: Record, symbol: str, _: Pairs) -> Reading:
    """Orders change nothing by themselves: the trades they lead to do."""
    status = text(record, "status")
    if status in {"NEW", "PARTIALLY_FILLED", "PENDING_NEW", "PENDING_CANCEL"}:
        return Waiting(f"An order on {symbol} is still open.")
    if status not in {"FILLED", "CANCELED", "REJECTED", "EXPIRED", "EXPIRED_IN_MATCH"}:
        raise _unknown_status(status, None)
    return None


def deposit(record: Record, _: str, __: Pairs) -> Reading:
    coin, amount, status = text(record, "coin"), positive(record, "amount"), record.get("status")
    if status in {0, 6, 8}:
        return Waiting(f"A deposit of {plain(amount)} {coin} is not final yet.", coin)
    if status == 7:
        return Waiting(
            f"Binance marked a deposit of {plain(amount)} {coin} as sent in the wrong way.", coin
        )
    if status == 2:
        return None
    if status != 1:
        raise _unknown_status(status, coin)
    # Binance only gives the time when it was credited since March 2025.
    credited = record.get("completeTime")
    return _event(
        "deposit",
        moment(record, "completeTime" if credited else "insertTime"),
        [Entry(coin, amount, _spot_or_funding(record), "received")],
        note="From another Binance account" if record.get("transferType") == 1 else None,
    )


def withdrawal(record: Record, _: str, __: Pairs) -> Reading:
    """Binance takes the network fee on top of the amount, in the same coin."""
    coin, amount, status = text(record, "coin"), positive(record, "amount"), record.get("status")
    if status in {0, 2, 4, 7}:
        return Waiting(f"A withdrawal of {plain(amount)} {coin} is not finished yet.", coin)
    if status in {1, 3, 5}:
        return None
    if status != 6:
        raise _unknown_status(status, coin)
    wallet = _spot_or_funding(record)
    return _event(
        "withdrawal",
        moment(record, "applyTime"),
        [
            Entry(coin, -amount, wallet, "given"),
            Entry(coin, -positive(record, "transactionFee"), wallet, "fee"),
        ],
        note="To another Binance account" if record.get("transferType") == 1 else None,
    )


def _spot_or_funding(record: Record) -> Wallet | None:
    wallets: dict[object, Wallet] = {0: "spot", 1: "funding"}
    return wallets.get(record.get("walletType"))


def convert(record: Record, _: str, __: Pairs) -> Reading:
    given, received = text(record, "fromAsset"), text(record, "toAsset")
    status = text(record, "orderStatus")
    if status in {"PROCESS", "ACCEPT_SUCCESS"}:
        return Waiting(f"A convert from {given} to {received} is not finished yet.", given)
    if status == "FAIL":
        return None
    if status != "SUCCESS":
        raise _unknown_status(status, given)
    return _event(
        "convert",
        moment(record, "createTime"),
        [
            Entry(given, -positive(record, "fromAmount"), None, "given"),
            Entry(received, positive(record, "toAmount"), None, "received"),
        ],
    )


def dust(record: Record, _: str, __: Pairs) -> Reading:
    """Small balances turned into BNB. Binance states the amount received before its fee."""
    details = record.get("userAssetDribbletDetails")
    if not isinstance(details, list) or not details:
        raise NotUnderstood('"userAssetDribbletDetails" is missing')
    entries: list[Entry] = []
    for detail in details:
        # Older records do not name the coin, because it could only be BNB.
        target = str(detail.get("targetAsset") or "BNB")
        entries += [
            Entry(text(detail, "fromAsset"), -positive(detail, "amount"), None, "given"),
            Entry(target, positive(detail, "transferedAmount"), None, "received"),
            Entry(target, -positive(detail, "serviceChargeAmount"), None, "fee"),
        ]
    return _event("dust", moment(record, "operateTime"), entries)


def fiat(record: Record, scope: str, _: Pairs) -> Reading:
    """Money to and from a bank. `amount` is what arrived, after the fee."""
    currency, amount = text(record, "fiatCurrency"), positive(record, "amount")
    status, what = text(record, "status"), "deposit" if scope == "deposits" else "withdrawal"
    if status in {"Processing", "Refunding"}:
        return Waiting(f"A {what} of {plain(amount)} {currency} is not finished yet.", currency)
    if status in {"Failed", "Expired", "Refunded"}:
        return None
    if status not in {"Successful", "Finished"}:
        raise _unknown_status(status, currency)
    fee, occurred_at = positive(record, "totalFee"), moment(record, "createTime")
    if scope == "deposits":
        # The fee was taken before the money arrived, so it never touched the balance.
        return _event(
            "fiat deposit",
            occurred_at,
            [Entry(currency, amount, None, "received")],
            note=f"A fee of {plain(fee)} {currency} was taken before it arrived" if fee else None,
        )
    return _event(
        "fiat withdrawal",
        occurred_at,
        [Entry(currency, -amount, None, "given"), Entry(currency, -fee, None, "fee")],
    )


def card(record: Record, scope: str, _: Pairs) -> Reading:
    """Coins bought or sold for ordinary money. For a purchase, `sourceAmount` includes the fee."""
    currency, coin = text(record, "fiatCurrency"), text(record, "cryptoCurrency")
    status, what = text(record, "status"), "purchase" if scope == "purchases" else "sale"
    if status == "Processing":
        return Waiting(f"A {what} of {coin} is not finished yet.", coin)
    if status in {"Failed", "Refunded"}:
        return None
    if status != "Completed":
        raise _unknown_status(status, coin)
    quantity, occurred_at = positive(record, "obtainAmount"), moment(record, "createTime")
    total, fee = positive(record, "sourceAmount"), positive(record, "totalFee")
    if scope == "purchases":
        method = text(record, "paymentMethod")
        entries = [
            Entry(coin, quantity, None, "received"),
            Entry(currency, -(total - fee), None, "given"),
            Entry(currency, -fee, None, "fee"),
        ]
        if method != "Cash Balance":
            # Paid from outside Binance, so the money was never in your balance.
            entries.append(Entry(currency, total, None, "paid in"))
        return _event("card purchase", occurred_at, entries, note=f"Paid with: {method}")
    # Binance does not say whether the amount of a sale is before or after the fee. The price does.
    full_price = quantity * positive(record, "price")
    if abs(total + fee - full_price) < abs(total - full_price):
        total += fee
    return _event(
        "card sale",
        occurred_at,
        [
            Entry(coin, -quantity, None, "given"),
            Entry(currency, total, None, "received"),
            Entry(currency, -fee, None, "fee"),
        ],
    )


def p2p(record: Record, _: str, __: Pairs) -> Reading:
    """Coins bought from or sold to another person, who is paid outside Binance."""
    coin, currency = text(record, "asset"), text(record, "fiat")
    status = text(record, "orderStatus")
    if status in {"PENDING", "TRADING", "BUYER_PAYED", "DISTRIBUTING", "IN_APPEAL"}:
        return Waiting(f"A P2P trade of {coin} is not finished yet.", coin)
    if status in {"CANCELLED", "CANCELLED_BY_SYSTEM"}:
        return None
    if status != "COMPLETED":
        raise _unknown_status(status, coin)
    amount, price = positive(record, "amount"), positive(record, "totalPrice")
    maker = text(record, "advertisementRole") == "MAKER"
    fee_name = "commission" if maker else "takerCommission"
    fee = positive(record, fee_name) if record.get(fee_name) is not None else Decimal(0)
    side = text(record, "tradeType")
    if side not in {"BUY", "SELL"}:
        raise NotUnderstood(f"neither bought nor sold: {side[:20]}", coin)
    sign = 1 if side == "BUY" else -1
    return _event(
        "p2p",
        moment(record, "createTime"),
        [
            Entry(coin, sign * amount, "funding", "received" if sign > 0 else "given"),
            Entry(coin, -fee, "funding", "fee"),
            Entry(currency, -sign * price, None, "given" if sign > 0 else "received"),
            Entry(currency, sign * price, None, "paid in" if sign > 0 else "paid out"),
        ],
    )


_PAID = {
    "PAY": "To a merchant",
    "PAY_REFUND": "Refund from a merchant",
    "C2C": "Between two people",
    "C2C_HOLDING": "To someone new on Binance",
    "C2C_HOLDING_RF": "Refund from someone new on Binance",
    "CRYPTO_BOX": "Crypto box",
    "CRYPTO_BOX_RF": "Refund of a crypto box",
    "PAYOUT": "From a company",
    "REMITTANCE": "Remittance",
}


def pay(record: Record, _: str, __: Pairs) -> Reading:
    """Binance Pay. When you pay, `fundsDetail` says which coins it was paid with."""
    amount, currency = number(record, "amount"), text(record, "currency")
    kind, occurred_at = text(record, "orderType"), moment(record, "transactionTime")
    entries = []
    if amount > 0:
        entries = [Entry(currency, amount, None, "received")]
    elif amount < 0:
        parts = record.get("fundsDetail") or [{"currency": currency, "amount": str(-amount)}]
        entries = [
            Entry(text(part, "currency"), -abs(number(part, "amount")), None, "given")
            for part in parts
        ]
    return _event("pay", occurred_at, entries, note=_PAID.get(kind, kind))


def reward(record: Record, _: str, __: Pairs) -> Reading:
    amount, coin = positive(record, "amount"), text(record, "asset")
    # Binance added the direction later. Before that, everything came in.
    direction = record.get("direction", 1)
    if direction not in {1, -1}:
        raise NotUnderstood(f"unknown direction: {str(direction)[:20]}", coin)
    entry = Entry(coin, direction * amount, None, "received" if direction == 1 else "given")
    return _event(
        "reward",
        moment(record, "divTime"),
        [entry],
        note=str(record.get("enInfo") or "") or None,
    )


_EARNED = {
    "REALTIME": "Simple Earn interest",
    "BONUS": "Simple Earn bonus",
    "REWARDS": "Simple Earn rewards",
}


def earn(record: Record, scope: str, _: Pairs) -> Reading:
    """Simple Earn. Coins that go in or come out stay yours, so they only change wallets."""
    coin = text(record, "asset")
    if scope in {"flexible rewards", "locked rewards"}:
        name = "rewards" if scope == "flexible rewards" else "amount"
        kind = text(record, "type")
        # Real-time rewards are added to what is in Simple Earn. The others are paid to Spot.
        wallet: Wallet = "earn" if kind == "REALTIME" else "spot"
        return _event(
            "reward",
            moment(record, "time"),
            [Entry(coin, positive(record, name), wallet, "received")],
            note=_EARNED.get(kind, f"Simple Earn ({kind})"),
        )

    amount, status = positive(record, "amount"), text(record, "status")
    if status in {"PURCHASING", "CREATED"}:
        return Waiting(f"Simple Earn is still moving {plain(amount)} {coin}.", coin)
    if status == "FAILED":
        return None
    if scope.endswith("subscriptions"):
        if status != "SUCCESS":
            raise _unknown_status(status, coin)
        if record.get("type") == "TRIAL":
            return None  # Paid with a trial fund, which is not yours.
        source: dict[object, Wallet] = {"SPOT": "spot", "FUNDING": "funding"}
        moved = [Entry(coin, -amount, source.get(record.get("sourceAccount")), "moved")]
        return _event(
            "earn",
            moment(record, "time"),
            [*moved, Entry(coin, amount, "earn", "moved")],
            note="Into Simple Earn",
        )

    if status != "PAID":
        raise _unknown_status(status, coin)
    destination: dict[object, Wallet] = {"SPOT": "spot", "FUNDING": "funding", "EARN": "earn"}
    # Taking coins out of a locked product early can cost some of them, like a fee.
    left = positive(record, "originalAmount") if "originalAmount" in record else amount
    if left < amount:
        raise NotUnderstood("more came out of Simple Earn than went in", coin)
    return _event(
        "earn",
        moment(record, "time"),
        [
            Entry(coin, -left, "earn", "moved"),
            Entry(coin, left, destination.get(record.get("destAccount", "SPOT")), "moved"),
            Entry(coin, amount - left, "spot", "fee"),
        ],
        note="Out of Simple Earn",
    )


# What Binance calls the wallets in the names of its transfer types.
_WALLETS = {
    "MAIN": "Spot",
    "FUNDING": "Funding",
    "UMFUTURE": "USD-M Futures",
    "CMFUTURE": "COIN-M Futures",
    "MARGIN": "Cross Margin",
    "OPTION": "Options",
    "PORTFOLIO_MARGIN": "Portfolio Margin",
}
_OURS: dict[str, Wallet] = {"MAIN": "spot", "FUNDING": "funding"}


def transfer(record: Record, scope: str, _: Pairs) -> Reading:
    """Between your own wallets. Wallets other than Spot and Funding are outside this app."""
    coin, amount, status = text(record, "asset"), positive(record, "amount"), record.get("status")
    if status == "PENDING":
        return Waiting(f"A transfer of {plain(amount)} {coin} is not finished yet.", coin)
    if status == "FAILED":
        return None
    if status != "CONFIRMED":
        raise _unknown_status(status, coin)
    source, destination = next(
        (first, second)
        for first in _WALLETS
        for second in _WALLETS
        if scope == f"{first}_{second}" and first != second
    )
    stays = source in _OURS and destination in _OURS
    entries = []
    if source in _OURS:
        entries.append(Entry(coin, -amount, _OURS[source], "moved" if stays else "given"))
    if destination in _OURS:
        entries.append(Entry(coin, amount, _OURS[destination], "moved" if stays else "received"))
    return _event(
        "transfer",
        moment(record, "timestamp"),
        entries,
        note=f"From {_WALLETS[source]} to {_WALLETS[destination]}",
    )


def snapshot(_: Record, __: str, ___: Pairs) -> Reading:
    """Binance's own daily picture of the Spot wallet. Kept for later checks."""
    return None


def plain(amount: Decimal) -> str:
    """Without trailing zeros, and never as 1E-8."""
    written = f"{amount:f}"
    return written.rstrip("0").rstrip(".") if "." in written else written
