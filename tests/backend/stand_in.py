"""A stand-in for Binance and its Demo Trading, so that tests never contact the real ones.

It keeps its own books: everything that happens changes a balance here and adds a record, like on
Binance. So when the history that the app builds from the records adds up to these balances, that
proves something. Limits, page sizes and formats follow Binance's documentation, and a request that
breaks one of them is refused and noted in `violations`. So is asking Demo Trading for something
that it does not have.
"""

import hmac
import json
import math
import random
import threading
from base64 import b64decode
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from typing import Any
from urllib.parse import parse_qsl, unquote, urlsplit

import httpx2
from nacl.exceptions import BadSignatureError
from nacl.signing import VerifyKey

from app.binance.client import new_http
from app.core.settings import AccountKind
from app.portfolio.worker import Worker
from app.strategies.interface import INTERVALS, length

DAY = timedelta(days=1)
MILLISECOND = timedelta(milliseconds=1)
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
UNITS: dict[str, timedelta] = {name: length(name) for name in INTERVALS}
OPEN = {"NEW", "PARTIALLY_FILLED"}
type Row = dict[str, Any]


def ms(moment: datetime) -> int:
    return round(moment.timestamp() * 1000)


@dataclass(frozen=True)
class Listing:
    """One of Binance's lists: how it is asked for, and what it refuses."""

    time: str
    shape: str
    longest: timedelta | None = None
    keeps: timedelta | None = None
    times: tuple[str, str] = ("startTime", "endTime")
    page: str | None = None
    size: str | None = "limit"
    most: int = 1000
    chosen_by: str | None = None


HOSTS: dict[str, AccountKind] = {"api.binance.com": "real", "demo-api.binance.com": "demo"}
_EARN = "/sapi/v1/simple-earn"
LISTINGS = {
    "/sapi/v1/capital/deposit/hisrec": Listing("insertTime", "list", 90 * DAY, page="offset"),
    "/sapi/v1/capital/withdraw/history": Listing("applyTime", "list", 90 * DAY, page="offset"),
    "/sapi/v1/convert/tradeFlow": Listing("createTime", "more", 30 * DAY),
    "/sapi/v1/fiat/orders": Listing(
        "createTime",
        "data",
        times=("beginTime", "endTime"),
        page="page",
        size="rows",
        most=500,
        chosen_by="transactionType",
    ),
    "/sapi/v1/fiat/payments": Listing(
        "createTime",
        "data, or nothing",
        times=("beginTime", "endTime"),
        page="page",
        size="rows",
        most=500,
        chosen_by="transactionType",
    ),
    "/sapi/v1/asset/assetDividend": Listing("divTime", "rows", 180 * DAY, most=500),
    "/sapi/v1/asset/dribblet": Listing("operateTime", "dust", size=None, most=100),
    "/sapi/v1/asset/transfer": Listing(
        "timestamp",
        "rows",
        keeps=183 * DAY,
        page="current",
        size="size",
        most=100,
        chosen_by="type",
    ),
    "/sapi/v1/pay/transactions": Listing(
        "transactionTime", "data without total", 90 * DAY, keeps=547 * DAY, most=100
    ),
    "/sapi/v1/c2c/orderMatch/listUserOrderHistory": Listing(
        "createTime",
        "data",
        30 * DAY,
        keeps=183 * DAY,
        times=("startTimestamp", "endTimestamp"),
        page="page",
        size="rows",
        most=100,
    ),
    "/sapi/v1/accountSnapshot": Listing(
        "updateTime", "snapshots", 30 * DAY, keeps=30 * DAY, most=30, chosen_by="type"
    ),
    **{
        f"{_EARN}/{product}/history/{kind}": Listing(
            "time", "rows", 30 * DAY, page="current", size="size", most=100
        )
        for product in ("flexible", "locked")
        for kind in ("subscriptionRecord", "redemptionRecord", "rewardsRecord")
    },
}


class Refusal(Exception):
    def __init__(self, status: int, code: int, message: str) -> None:
        super().__init__(message)
        self.answer = httpx2.Response(status, json={"code": code, "msg": message})


@dataclass
class Customer:
    """One account at the stand-in, with everything that ever happened in it."""

    kind: AccountKind
    uid: int
    api_key: str
    is_signed: Callable[[str, str], bool]
    permissions: Row
    spot: dict[str, list[Decimal]] = field(default_factory=lambda: defaultdict(_nothing))
    funding: dict[str, list[Decimal]] = field(default_factory=lambda: defaultdict(_nothing))
    flexible: dict[str, Decimal] = field(default_factory=lambda: defaultdict(Decimal))
    locked: dict[str, Decimal] = field(default_factory=lambda: defaultdict(Decimal))
    other_wallets: dict[str, str] = field(default_factory=dict)
    lists: dict[tuple[str, str], list[Row]] = field(default_factory=lambda: defaultdict(list))
    trades: dict[str, list[Row]] = field(default_factory=lambda: defaultdict(list))
    orders: dict[str, list[Row]] = field(default_factory=lambda: defaultdict(list))
    # Two accounts use the same numbers, because nothing says that Binance's are unique.
    _last_number: int = 100

    def number(self) -> int:
        self._last_number += 1
        return self._last_number

    def add(self, path: str, row: Row, choice: str = "") -> Row:
        self.lists[f"/sapi/v1/{path}", choice].append(row)
        return row

    def total(self, coin: str) -> Decimal:
        wallets = (self.spot, self.funding)
        kept = sum((sum(wallet[coin]) for wallet in wallets if coin in wallet), Decimal(0))
        return kept + self.flexible.get(coin, Decimal(0)) + self.locked.get(coin, Decimal(0))

    def coins(self) -> set[str]:
        found = {*self.spot, *self.funding, *self.flexible, *self.locked}
        return {coin for coin in found if self.total(coin) != 0}

    def set_funds(self, **amounts: str) -> None:
        """What a reset in Demo Trading does, and opening an account there. It leaves no record."""
        self.spot.clear()
        for coin, amount in amounts.items():
            self.spot[coin][0] = Decimal(amount)

    # --- Things that can happen. Each one changes the balances and adds the record. ---

    def deposit(self, coin: str, amount: str, at: datetime, **changes: Any) -> Row:
        row = {
            "id": str(self.number()),
            "amount": amount,
            "coin": coin,
            "network": "ETH",
            "status": 1,
            "address": "0x0",
            "txId": "0xabc",
            "insertTime": ms(at),
            "transferType": 0,
            "walletType": 0,
            **changes,
        }
        if row["status"] == 1:
            self._wallet(row["walletType"])[coin][0] += Decimal(amount)
        return self.add("capital/deposit/hisrec", row)

    def withdraw(self, coin: str, amount: str, fee: str, at: datetime, **changes: Any) -> Row:
        row = {
            "id": f"w{self.number()}",
            "amount": amount,
            "transactionFee": fee,
            "coin": coin,
            "status": 6,
            "address": "0x0",
            "applyTime": f"{at.astimezone(UTC):%Y-%m-%d %H:%M:%S}",
            "network": "ETH",
            "transferType": 0,
            "walletType": 0,
            **changes,
        }
        if row["status"] not in {1, 3}:
            self._wallet(row["walletType"])[coin][0] -= Decimal(amount) + Decimal(fee)
        return self.add("capital/withdraw/history", row)

    def trade(
        self,
        pair: tuple[str, str],
        side: str,
        quantity: str,
        price: str,
        at: datetime,
        fee: tuple[str, str] = ("0", "BNB"),
    ) -> Row:
        base, quote = pair
        value = (Decimal(quantity) * Decimal(price)).normalize()
        sign = 1 if side == "BUY" else -1
        self.spot[base][0] += sign * Decimal(quantity)
        self.spot[quote][0] -= sign * value
        self.spot[fee[1]][0] -= Decimal(fee[0])
        symbol = base + quote
        order = self.order(symbol, side, quantity, price, at, status="FILLED")
        row = {
            "symbol": symbol,
            "id": self.number(),
            "orderId": order["orderId"],
            "price": price,
            "qty": quantity,
            "quoteQty": f"{value:f}",
            "commission": fee[0],
            "commissionAsset": fee[1],
            "time": ms(at),
            "isBuyer": side == "BUY",
            "isMaker": False,
            "isBestMatch": True,
        }
        self.trades[symbol].append(row)
        return row

    def order(
        self, symbol: str, side: str, quantity: str, price: str, at: datetime, status: str = "NEW"
    ) -> Row:
        row = {
            "symbol": symbol,
            "orderId": self.number(),
            "side": side,
            "type": "LIMIT",
            "price": price,
            "stopPrice": "0.00000000",
            "clientOrderId": f"web_{self._last_number}",
            "orderListId": -1,
            "origQty": quantity,
            "executedQty": quantity if status == "FILLED" else "0.00000000",
            "status": status,
            "time": ms(at),
            "updateTime": ms(at),
        }
        self.orders[symbol].append(row)
        return row

    def convert(self, given: tuple[str, str], received: tuple[str, str], at: datetime) -> Row:
        self.spot[given[1]][0] -= Decimal(given[0])
        self.spot[received[1]][0] += Decimal(received[0])
        return self.add(
            "convert/tradeFlow",
            {
                "quoteId": "q",
                "orderId": self.number(),
                "orderStatus": "SUCCESS",
                "fromAsset": given[1],
                "fromAmount": given[0],
                "toAsset": received[1],
                "toAmount": received[0],
                "createTime": ms(at),
            },
        )

    def dust(self, small: dict[str, tuple[str, str, str]], at: datetime) -> Row:
        """For every coin: its amount, what it is worth in BNB, and Binance's fee in BNB."""
        details = []
        number = self.number()
        for coin, (amount, worth, fee) in small.items():
            self.spot[coin][0] -= Decimal(amount)
            self.spot["BNB"][0] += Decimal(worth) - Decimal(fee)
            details.append(
                {
                    "transId": number,
                    "serviceChargeAmount": fee,
                    "amount": amount,
                    "operateTime": ms(at),
                    "transferedAmount": worth,
                    "fromAsset": coin,
                }
            )
        return self.add(
            "asset/dribblet",
            {"operateTime": ms(at), "transId": number, "userAssetDribbletDetails": details},
        )

    def bank(self, kind: str, currency: str, amount: str, fee: str, at: datetime) -> Row:
        paid = Decimal(amount) + Decimal(fee)
        self.spot[currency][0] += Decimal(amount) if kind == "deposit" else -paid
        return self.add(
            "fiat/orders",
            {
                "orderNo": f"b{self.number()}",
                "fiatCurrency": currency,
                "indicatedAmount": f"{paid:f}",
                "amount": amount,
                "totalFee": fee,
                "method": "BankAccount",
                "status": "Successful",
                "createTime": ms(at),
                "updateTime": ms(at),
            },
            "0" if kind == "deposit" else "1",
        )

    def card(self, coin: str, quantity: str, paid: str, fee: str, at: datetime, method: str) -> Row:
        self.spot[coin][0] += Decimal(quantity)
        if method == "Cash Balance":
            self.spot["EUR"][0] -= Decimal(paid)
        price = (Decimal(paid) - Decimal(fee)) / Decimal(quantity)
        return self.add(
            "fiat/payments",
            {
                "orderNo": f"c{self.number()}",
                "sourceAmount": paid,
                "fiatCurrency": "EUR",
                "obtainAmount": quantity,
                "cryptoCurrency": coin,
                "totalFee": fee,
                "price": f"{price:.8f}",
                "status": "Completed",
                "paymentMethod": method,
                "createTime": ms(at),
                "updateTime": ms(at),
            },
            "0",
        )

    def reward(self, coin: str, amount: str, at: datetime, info: str = "Launchpool") -> Row:
        self.spot[coin][0] += Decimal(amount)
        return self.list_reward(coin, amount, at, info)

    def list_reward(self, coin: str, amount: str, at: datetime, info: str) -> Row:
        """Only the record: Binance also lists some rewards that it lists elsewhere."""
        return self.add(
            "asset/assetDividend",
            {
                "id": self.number(),
                "amount": amount,
                "asset": coin,
                "divTime": ms(at),
                "enInfo": info,
                "tranId": 7,
                "direction": 1,
            },
        )

    def pay(self, coin: str, amount: str, at: datetime) -> Row:
        """A negative amount is paid to someone else."""
        self.funding[coin][0] += Decimal(amount)
        return self.add(
            "pay/transactions",
            {
                "orderType": "C2C",
                "transactionId": f"M_P_{self.number()}",
                "transactionTime": ms(at),
                "amount": amount,
                "currency": coin,
                "walletType": 1,
                "fundsDetail": [{"currency": coin, "amount": amount.lstrip("-")}],
                "payerInfo": {"name": "someone@example.com"},
            },
        )

    def p2p(self, coin: str, side: str, amount: str, price: str, at: datetime) -> Row:
        self.funding[coin][0] += Decimal(amount) if side == "BUY" else -Decimal(amount)
        return self.add(
            "c2c/orderMatch/listUserOrderHistory",
            {
                "orderNumber": f"2{self.number()}",
                "tradeType": side,
                "asset": coin,
                "fiat": "AUD",
                "amount": amount,
                "totalPrice": price,
                "unitPrice": "1.5",
                "orderStatus": "COMPLETED",
                "createTime": ms(at),
                "commission": "0",
                "takerCommission": "0",
                # Half of an emoji and a zero character, which the database cannot store.
                "counterPartNickName": "abc\ud83d\u0000***",
                "advertisementRole": "TAKER",
            },
        )

    def transfer(self, kind: str, coin: str, amount: str, at: datetime) -> Row:
        source, _, destination = kind.partition("_")
        wallets = {"MAIN": self.spot, "FUNDING": self.funding}
        if source in wallets:
            wallets[source][coin][0] -= Decimal(amount)
        if destination in wallets:
            wallets[destination][coin][0] += Decimal(amount)
        return self.add(
            "asset/transfer",
            {
                "asset": coin,
                "amount": amount,
                "type": kind,
                "status": "CONFIRMED",
                "tranId": self.number(),
                "timestamp": ms(at),
            },
            kind,
        )

    def subscribe(self, coin: str, amount: str, at: datetime, product: str = "flexible") -> Row:
        self.spot[coin][0] -= Decimal(amount)
        earning = self.flexible if product == "flexible" else self.locked
        earning[coin] += Decimal(amount)
        return self.add(
            f"simple-earn/{product}/history/subscriptionRecord",
            {
                "amount": amount,
                "asset": coin,
                "time": ms(at),
                "purchaseId": self.number(),
                "type": "NORMAL",
                "sourceAccount": "SPOT",
                "status": "SUCCESS",
            },
        )

    def redeem(self, coin: str, amount: str, at: datetime) -> Row:
        self.flexible[coin] -= Decimal(amount)
        self.spot[coin][0] += Decimal(amount)
        return self.add(
            "simple-earn/flexible/history/redemptionRecord",
            {
                "amount": amount,
                "asset": coin,
                "time": ms(at),
                "projectId": f"{coin}001",
                "redeemId": self.number(),
                "destAccount": "SPOT",
                "status": "PAID",
            },
        )

    def earn_reward(self, coin: str, amount: str, at: datetime) -> Row:
        self.flexible[coin] += Decimal(amount)
        return self.add(
            "simple-earn/flexible/history/rewardsRecord",
            {
                "asset": coin,
                "rewards": amount,
                "projectId": f"{coin}001",
                "type": "REALTIME",
                "time": ms(at),
            },
        )

    def _wallet(self, number: int) -> dict[str, list[Decimal]]:
        return self.funding if number == 1 else self.spot


def _nothing() -> list[Decimal]:
    return [Decimal(0), Decimal(0)]


@dataclass
class Course:
    """How the price of a pair went: each price counts until the next one."""

    steps: list[tuple[datetime, Decimal]]
    # When the pair stopped trading.
    ends_at: datetime | None = None

    def at(self, moment: datetime) -> Decimal:
        """The first price also counts for the beginning of its own candle."""
        passed = bisect_right(self.steps, moment, key=lambda step: step[0])
        return self.steps[max(passed - 1, 0)][1]

    def candle(self, opens_at: datetime, unit: timedelta) -> list[Any]:
        closes_at = min(opens_at + unit, self.ends_at or datetime.max.replace(tzinfo=UTC))
        first, last = self.at(opens_at), self.at(closes_at - MILLISECOND)
        prices = [f"{price:f}" for price in (first, max(first, last), min(first, last), last)]
        return [ms(opens_at), *prices, "1", ms(closes_at) - 1, "1", 1, "1", "1", "0"]


READ_ONLY = {
    "ipRestrict": False,
    "createTime": 1_600_000_000_000,
    "enableReading": True,
    "enableWithdrawals": False,
    "enableInternalTransfer": False,
    "enableMargin": False,
    "enableFutures": False,
    "permitsUniversalTransfer": False,
    "enableVanillaOptions": False,
    "enableFixApiTrade": False,
    "enableFixReadOnly": False,
    "enableSpotAndMarginTrading": False,
    "enablePortfolioMarginTrading": False,
}


class StandIn:
    """Use `http` instead of a real connection."""

    # What may change something, such as "POST /api/v3/order". Nothing here: see exchange.py.
    changes: frozenset[str] = frozenset()

    def __init__(self, now: Callable[[], datetime]) -> None:
        self._now = now
        self.pairs: dict[str, tuple[str, str, str]] = {}
        self.courses: dict[str, Course] = {}
        self.customers: dict[str, Customer] = {}
        self.violations: list[str] = []
        self.hosts: set[str] = set()
        self.asked: list[tuple[str, dict[str, str]]] = []
        # Called for every request. It may return another answer, or raise an error.
        self.interfere: Callable[[str, dict[str, str]], httpx2.Response | None] = lambda *_: None
        # The same after everything was carried out, so that only the answer gets lost.
        self.interfere_after: Callable[[str, dict[str, str]], httpx2.Response | None] = lambda *_: (
            None
        )
        self._lock = threading.Lock()
        self.http = new_http(httpx2.MockTransport(self._answer))
        self.add_pair("BNB", "USDT")

    def now(self) -> datetime:
        """Real clocks never agree completely, so this one is two seconds ahead."""
        return self._now() + timedelta(seconds=2)

    def add_pair(self, base: str, quote: str, status: str = "TRADING") -> tuple[str, str]:
        self.pairs[base + quote] = (base, quote, status)
        return base, quote

    def set_prices(
        self, pair: tuple[str, str], steps: Mapping[datetime, str], ends_at: datetime | None = None
    ) -> None:
        """The pair is traded from the first of these moments on."""
        self.courses["".join(pair)] = Course(
            [(since, Decimal(price)) for since, price in sorted(steps.items())], ends_at
        )

    def add_customer(
        self,
        kind: AccountKind,
        uid: int,
        api_key: str,
        *,
        secret: str | None = None,
        public_key: str | None = None,
    ) -> Customer:
        """With the secret of a classic key, or with the public half of an Ed25519 pair."""
        if secret is not None:
            checks = _checks_hmac(secret)
        else:
            assert public_key is not None
            checks = _checks_ed25519(public_key)
        self.customers[api_key] = Customer(kind, uid, api_key, checks, dict(READ_ONLY))
        return self.customers[api_key]

    def paths(self) -> list[str]:
        return [path for path, _ in self.asked]

    # --- Answering ---

    def _answer(self, request: httpx2.Request) -> httpx2.Response:
        parts = urlsplit(str(request.url))
        params = dict(parse_qsl(parts.query, keep_blank_values=True))
        host = parts.hostname or ""
        asked = parts.path if request.method == "GET" else f"{request.method} {parts.path}"
        with self._lock:
            self.hosts.add(host)
            self.asked.append((asked, params))
        try:
            may_change = asked in self.changes and HOSTS.get(host) == "demo"
            if host not in HOSTS or not (request.method == "GET" or may_change):
                raise self._violation(f"{request.method} {host}{parts.path}")
            if HOSTS[host] == "demo" and not parts.path.startswith("/api/"):
                raise self._violation(f"Demo Trading has no {parts.path}")
            unusual = self.interfere(asked, params)
            if unusual is not None:
                return unusual
            body = self._find(HOSTS[host], request, asked, parts.query, params)
            unusual = self.interfere_after(asked, params)
            if unusual is not None:
                return unusual
        except Refusal as refusal:
            return refusal.answer
        # Not `json=`, which would refuse the broken characters that Binance really sends.
        return httpx2.Response(200, content=json.dumps(body).encode())

    def _violation(self, what: str) -> Refusal:
        self.violations.append(what)
        return Refusal(400, -1100, f"Not allowed: {what}")

    def _find(
        self,
        kind: AccountKind,
        request: httpx2.Request,
        path: str,
        query: str,
        params: dict[str, str],
    ) -> Any:
        if path == "/api/v3/time":
            return {"serverTime": ms(self.now())}
        if path == "/api/v3/exchangeInfo":
            return {
                "symbols": [
                    {"symbol": symbol, "baseAsset": base, "quoteAsset": quote, "status": status}
                    for symbol, (base, quote, status) in self.pairs.items()
                ]
            }
        if path == "/api/v3/klines":
            return self._candles(params)
        if path == "/api/v3/ticker/price":
            return self._latest_prices(params)
        customer = self._customer(kind, request, query, params)
        if path == "/sapi/v1/account/apiRestrictions":
            return customer.permissions
        if path in LISTINGS:
            return self._list(customer, path, LISTINGS[path], params)
        answer = {
            "/api/v3/account": self._account,
            "/api/v3/openOrders": self._open_orders,
            "/api/v3/myTrades": self._trades,
            "/api/v3/allOrders": self._orders,
            "/sapi/v1/asset/wallet/balance": self._wallets,
            f"{_EARN}/flexible/position": self._flexible,
            f"{_EARN}/locked/position": self._locked,
        }.get(path)
        if answer is None:
            raise self._violation(f"unknown request {path}")
        return answer(customer, params)

    def _candles(self, params: dict[str, str]) -> list[list[Any]]:
        """Also of a pair that stopped trading. A minute without any trade has a candle as well."""
        symbol, unit, limit = params["symbol"], UNITS[params["interval"]], int(params["limit"])
        if symbol not in self.pairs:
            raise Refusal(400, -1121, "Invalid symbol.")
        if not 1 <= limit <= 1000 or ("startTime" in params) == ("endTime" in params):
            raise self._violation(f"candles of {symbol} with {params}")
        course = self.courses.get(symbol)
        if course is None:
            return []
        begins_at = _floor(course.steps[0][0], unit)
        latest = _floor(min(course.ends_at or self.now(), self.now()) - MILLISECOND, unit)
        if "startTime" in params:
            asked = _moment(params["startTime"])
            first = max(begins_at, _floor(asked + unit - MILLISECOND, unit))
        else:
            latest = min(latest, _floor(_moment(params["endTime"]), unit))
            first = max(begins_at, latest - (limit - 1) * unit)
        found = max((latest - first) // unit + 1, 0)
        return [course.candle(first + step * unit, unit) for step in range(min(found, limit))]

    def _latest_prices(self, params: dict[str, str]) -> list[Row]:
        symbols = json.loads(params["symbols"]) if "symbols" in params else list(self.pairs)
        if any(symbol not in self.pairs for symbol in symbols):
            raise Refusal(400, -1121, "Invalid symbol.")
        return [
            {
                "symbol": symbol,
                "price": f"{self.courses[symbol].at(self.now()):f}"
                if symbol in self.courses
                else "0.00000000",
            }
            for symbol in symbols
        ]

    def _customer(
        self, kind: AccountKind, request: httpx2.Request, query: str, params: dict[str, str]
    ) -> Customer:
        customer = self.customers.get(request.headers.get("x-mbx-apikey", ""))
        if customer is None or customer.kind != kind:
            raise Refusal(401, -2015, "Invalid API-key, IP, or permissions for action.")
        signed, _, signature = query.rpartition("&signature=")
        if not customer.is_signed(signed, unquote(signature)):
            raise Refusal(400, -1022, "Signature for this request is not valid.")
        age = ms(self.now()) - int(params["timestamp"])
        if not -1000 < age <= int(params.get("recvWindow", "5000")):
            raise Refusal(400, -1021, "Timestamp for this request is outside of the recvWindow.")
        if not customer.permissions["enableReading"]:
            raise Refusal(401, -2015, "Invalid API-key, IP, or permissions for action.")
        return customer

    def _list(self, customer: Customer, path: str, listing: Listing, params: dict[str, str]) -> Any:
        first, last = (int(params[name]) for name in listing.times)
        period = timedelta(milliseconds=last - first)
        if listing.longest is not None and period >= listing.longest:
            raise self._violation(f"{path}: a period of {period}")
        if listing.keeps is not None and first < ms(self.now() - listing.keeps):
            raise self._violation(f"{path}: older than Binance keeps")
        size = int(params[listing.size]) if listing.size else listing.most
        if size > listing.most:
            raise self._violation(f"{path}: a page of {size}")
        choice = params[listing.chosen_by] if listing.chosen_by else ""
        rows = [
            row
            for row in customer.lists.get((path, choice), [])
            if first <= _milliseconds(row[listing.time]) <= last
        ]
        rows.sort(key=lambda row: _milliseconds(row[listing.time]), reverse=True)
        total = len(rows)
        if listing.page == "offset":
            skip = int(params.get("offset", "0"))
        else:
            skip = (int(params.get(listing.page, "1")) - 1) * size if listing.page else 0
        page = rows[skip : skip + size]
        match listing.shape:
            case "list":
                return page
            case "rows":
                return {"rows": page, "total": total}
            case "dust":
                return {"total": total, "userAssetDribblets": page}
            case "more":
                return {"list": page, "moreData": total > len(page), "limit": size}
            case "snapshots":
                return {"code": 200, "msg": "", "snapshotVos": page}
        answer = {"code": "000000", "message": "success", "success": True}
        if listing.shape != "data, or nothing" or page:
            answer["data"] = page
        return answer if listing.shape == "data without total" else {**answer, "total": total}

    def _account(self, customer: Customer, _: dict[str, str]) -> Row:
        spot = {coin: tuple(amounts) for coin, amounts in customer.spot.items() if any(amounts)}
        # Binance shows what is in flexible Simple Earn a second time, under another name.
        spot |= {
            f"LD{coin}": (held, Decimal(0)) for coin, held in customer.flexible.items() if held
        }
        return {
            "uid": customer.uid,
            "accountType": "SPOT",
            "commissionRates": {"maker": "0.00100000", "taker": "0.00100000"},
            "balances": [
                {"asset": coin, "free": f"{free:f}", "locked": f"{locked:f}"}
                for coin, (free, locked) in spot.items()
            ],
        }

    def _open_orders(self, customer: Customer, params: dict[str, str]) -> list[Row]:
        return [
            row
            for symbol, rows in customer.orders.items()
            for row in rows
            if row["status"] in OPEN and params.get("symbol", symbol) == symbol
        ]

    def _trades(self, customer: Customer, params: dict[str, str]) -> list[Row]:
        return self._by_number(customer.trades, params, "id", "fromId")

    def _orders(self, customer: Customer, params: dict[str, str]) -> list[Row]:
        return self._by_number(customer.orders, params, "orderId", "orderId")

    def _by_number(
        self, rows: dict[str, list[Row]], params: dict[str, str], name: str, from_name: str
    ) -> list[Row]:
        symbol, limit = params["symbol"], int(params["limit"])
        if symbol not in self.pairs:
            raise Refusal(400, -1121, "Invalid symbol.")
        if limit > 1000 or from_name not in params:
            raise self._violation(f"trades or orders of {symbol} with {params}")
        found = [row for row in rows.get(symbol, []) if row[name] >= int(params[from_name])]
        return sorted(found, key=lambda row: row[name])[:limit]

    def _wallets(self, customer: Customer, params: dict[str, str]) -> list[Row]:
        assert params["needBalanceDetail"] == "true"
        funding = [
            {
                "asset": coin,
                "free": f"{free:f}",
                "locked": f"{locked:f}",
                "freeze": "0",
                "withdrawing": "0",
            }
            for coin, (free, locked) in customer.funding.items()
            if free or locked
        ]
        return [
            {"activate": True, "balance": "1", "walletName": "Spot", "assetBalances": []},
            {
                "activate": True,
                "balance": "1" if funding else "0",
                "walletName": "Funding",
                "assetBalances": funding,
            },
            *(
                {"activate": True, "balance": value, "walletName": name}
                for name, value in customer.other_wallets.items()
            ),
        ]

    def _flexible(self, customer: Customer, params: dict[str, str]) -> Row:
        rows = [
            {"asset": coin, "totalAmount": f"{held:f}"}
            for coin, held in customer.flexible.items()
            if held
        ]
        return _paged(rows, params)

    def _locked(self, customer: Customer, params: dict[str, str]) -> Row:
        rows = [
            {"asset": coin, "amount": f"{held:f}", "positionId": number}
            for number, (coin, held) in enumerate(customer.locked.items())
            if held
        ]
        return _paged(rows, params)


def _moment(value: str) -> datetime:
    return EPOCH + timedelta(milliseconds=int(value))


def _floor(moment: datetime, unit: timedelta) -> datetime:
    return moment - (moment - EPOCH) % unit


def _paged(rows: list[Row], params: dict[str, str]) -> Row:
    size = int(params["size"])
    skip = (int(params["current"]) - 1) * size
    return {"rows": rows[skip : skip + size], "total": len(rows)}


def _milliseconds(value: int | str) -> int:
    if isinstance(value, int):
        return value
    return ms(datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC))


def _checks_hmac(secret: str) -> Callable[[str, str], bool]:
    def check(signed: str, signature: str) -> bool:
        expected = hmac.new(secret.encode(), signed.encode(), sha256).hexdigest()
        return hmac.compare_digest(expected, signature)

    return check


def _checks_ed25519(public_key: str) -> Callable[[str, str], bool]:
    lines = public_key.strip().splitlines()
    assert lines[0] == "-----BEGIN PUBLIC KEY-----"
    key = VerifyKey(b64decode("".join(lines[1:-1]))[-32:])

    def check(signed: str, signature: str) -> bool:
        try:
            key.verify(signed.encode(), b64decode(signature))
        except (BadSignatureError, ValueError):
            return False
        return True

    return check


def live_a_little(me: Customer, stand_in: StandIn, now: datetime) -> None:
    """One of everything that this app reads, within the time that Binance keeps all of it."""
    btc, eth = stand_in.add_pair("BTC", "USDT"), stand_in.add_pair("ETH", "BTC")
    old, odd = stand_in.add_pair("OLD", "USDT", "BREAK"), stand_in.add_pair("币安人生", "USDT")
    start = now - 120 * DAY
    me.bank("deposit", "EUR", "5000", "2.5", start)
    me.deposit("USDT", "10000", start + DAY)
    me.deposit("BNB", "2", start + 2 * DAY, walletType=1, completeTime=0)
    me.card("ETH", "0.5", "1000.00", "18.5", start + 3 * DAY, "Cash Balance")
    me.card("ETH", "0.25", "500.00", "9.25", start + 4 * DAY, "Credit Card")
    me.transfer("FUNDING_MAIN", "BNB", "1.5", start + 5 * DAY)
    me.trade(btc, "BUY", "0.1", "30000.10", start + 6 * DAY, fee=("0.0075", "BNB"))
    me.trade(btc, "SELL", "0.03", "31000", start + 7 * DAY, fee=("0.93", "USDT"))
    me.trade(eth, "BUY", "0.4", "0.05", start + 8 * DAY, fee=("0.0004", "ETH"))
    me.trade(old, "BUY", "1000", "0.123456", start + 9 * DAY)
    me.trade(odd, "BUY", "12345", "0.0001", start + 10 * DAY)
    me.convert(("100", "USDT"), ("0.00312", "BTC"), start + 11 * DAY)
    small = {"OLD": ("0.5", "0.0002", "0.000004"), "ETH": ("0.001", "0.005", "0.0001")}
    me.dust(small, start + 12 * DAY)
    me.p2p("USDT", "BUY", "250", "375", start + 13 * DAY)
    me.pay("USDT", "-20", start + 14 * DAY)
    me.transfer("MAIN_UMFUTURE", "USDT", "300", start + 15 * DAY)
    me.transfer("UMFUTURE_MAIN", "USDT", "280", start + 40 * DAY)
    me.subscribe("USDT", "2000", start + 16 * DAY)
    me.subscribe("BTC", "0.02", start + 17 * DAY, "locked")
    me.earn_reward("USDT", "0.12345678", start + 18 * DAY)
    me.redeem("USDT", "500.12345678", start + 19 * DAY)
    me.reward("NEW", "42", start + 20 * DAY)
    me.withdraw("USDT", "1000", "1", start + 21 * DAY)
    me.withdraw("BTC", "0.01", "0.0001", start + 22 * DAY, status=1)
    me.bank("withdrawal", "EUR", "28.49", "1.5", start + 23 * DAY)


def move_prices(stand_in: StandIn, now: datetime, days: int = 420) -> None:
    """A price for every pair, that goes up and down over the weeks and a little every day.

    A pair that Binance has stopped has none during the last month.
    """
    typical = {
        "BNBUSDT": "600",
        "BTCUSDT": "95000",
        "ETHBTC": "0.035",
        "EURUSDT": "1.08",
        "NEWUSDT": "2.5",
        "OLDUSDT": "0.12",
        "SOLUSDT": "150",
        "USDCUSDT": "0.9998",
        "币安人生USDT": "0.0001",
    }
    start = _floor(now, DAY) - days * DAY
    for number, (symbol, (base, quote, status)) in enumerate(sorted(stand_in.pairs.items())):
        middle = Decimal(typical[symbol])
        size = 0.0002 if symbol == "USDCUSDT" else 0.2
        steps = {}
        for step in range(days * 4):
            wave = math.sin(step / 90 + number) + 0.2 * math.sin(step * 1.7 + number)
            price = middle * Decimal(str(round(1 + size * wave, 6)))
            steps[start + step * DAY / 4] = f"{price:.8f}"
        ends_at = now - 30 * DAY if status == "BREAK" else None
        stand_in.set_prices((base, quote), steps, ends_at)


def live_wildly(me: Customer, stand_in: StandIn, now: datetime, seed: int) -> int:
    """Two months in which anything can happen. Binance loses some records, and this counts them."""
    chance = random.Random(seed)  # noqa: S311 (nothing secret)
    pairs = [
        stand_in.add_pair(*pair) for pair in (("BTC", "USDT"), ("SOL", "USDT"), ("ETH", "BTC"))
    ]
    move_prices(stand_in, now)
    me.deposit("USDT", "50000", now - 60 * DAY)
    lost = 0
    for step in range(120):
        known = {path: len(found) for path, found in me.lists.items()}
        at = now - 59 * DAY + step * timedelta(hours=11, minutes=chance.randint(0, 40))
        _anything(me, stand_in, pairs, chance, at)
        if chance.random() < 0.08:
            for path, found in me.lists.items():
                lost += len(found[known.get(path, 0) :])
                del found[known.get(path, 0) :]
    return lost


def _anything(
    me: Customer,
    stand_in: StandIn,
    pairs: Sequence[tuple[str, str]],
    chance: random.Random,
    at: datetime,
) -> None:
    coins = ("USDT", "BTC", "SOL", "ETH", "BNB")

    def part_of(coin: str) -> str:
        return f"{me.spot[coin][0] * chance.randint(1, 99) / 100:.6f}"

    what = chance.choice(["trade", "trade", "trade", "convert", "deposit", "withdrawal", "reward"])
    coin = chance.choice(coins)
    amount = part_of(coin)
    if what == "deposit":
        me.deposit(coin, f"{chance.randint(1, 300) / 100}", at)
    elif what == "reward":
        me.reward(coin, f"{chance.randint(1, 99) / 1000}", at)
    elif what == "withdrawal" and Decimal(amount) > Decimal("0.1"):
        me.withdraw(coin, amount, "0.0001", at)
    elif what == "convert" and Decimal(amount) > 0:
        other = chance.choice([name for name in coins if name != coin])
        me.convert((amount, coin), (f"{chance.randint(1, 900) / 100}", other), at)
    elif what == "trade":
        base, quote = pair = chance.choice(pairs)
        price = f"{stand_in.courses[base + quote].at(at):.4f}"
        fee = ("0.0001" if me.spot["BNB"][0] > Decimal("0.01") else "0", "BNB")
        side = "SELL" if me.spot[base][0] > 0 and chance.random() < 0.5 else "BUY"
        most = Decimal(part_of(base if side == "SELL" else quote))
        quantity = f"{most if side == 'SELL' else most / Decimal(price):.6f}"
        if Decimal(quantity) > 0:
            me.trade(pair, side, quantity, price, at, fee)


class QuickWorker(Worker):
    """The real sync program, without the pauses between requests and without messages.

    test_listener.py and test_live_prices.py are about the messages.
    """

    def _wait(self, seconds: float) -> None:
        super()._wait(0)

    def _notice_what_happens(self, done: threading.Event) -> None:
        pass

    def _hear_prices(self, done: threading.Event) -> None:
        pass
