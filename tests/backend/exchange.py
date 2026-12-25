"""Demo Trading for tests: the stand-in, with orders that are really carried out.

Every pair has an order book with what others offer. Orders follow Binance's documentation. When
the bot sends one that breaks a rule of the pair, it is refused and noted in `violations`, because
the bot has to know those rules itself.
"""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx2

from app.core.settings import AccountKind
from stand_in import OPEN, Customer, Refusal, Row, StandIn, ms

ZERO = Decimal(0)
# More than any test can use up.
PLENTY = Decimal(10) ** 9
SMALLEST_FEE = Decimal("0.00000001")

ORDER = "POST /api/v3/order"
TRY_OUT = "POST /api/v3/order/test"
BOTH = "POST /api/v3/orderList/oco"
CANCEL = "DELETE /api/v3/order"
CANCEL_BOTH = "DELETE /api/v3/orderList"

# Why an order that should wait is refused, when the price is there already.
AT_ONCE = {
    "STOP_LOSS": "Order would trigger immediately.",
    "LIMIT_MAKER": "Order would immediately match and take.",
}


@dataclass
class Book:
    """What others offer: prices with quantities, the best one first."""

    bids: list[tuple[Decimal, Decimal]]
    asks: list[tuple[Decimal, Decimal]]


class Lost(httpx2.ReadTimeout):
    """The answer never arrived."""

    def __init__(self) -> None:
        super().__init__("no answer")


class Crash(BaseException):
    """The engine ends here, as if its computer had lost power."""


def pair_rules(**changes: str) -> list[Row]:
    """Those of BTCUSDT in Demo Trading, on 24 December 2026."""
    found = {
        "tick": "0.01",
        "step": "0.00001",
        "smallest_value": "5",
        "largest_quantity": "9000",
        "stop_orders": "5",
        **changes,
    }
    return [
        {
            "filterType": "PRICE_FILTER",
            "minPrice": found["tick"],
            "maxPrice": "1000000.00000000",
            "tickSize": found["tick"],
        },
        {
            "filterType": "LOT_SIZE",
            "minQty": found["step"],
            "maxQty": found["largest_quantity"],
            "stepSize": found["step"],
        },
        {"filterType": "ICEBERG_PARTS", "limit": 100},
        {
            "filterType": "MARKET_LOT_SIZE",
            "minQty": "0.00000000",
            "maxQty": found["largest_quantity"],
            "stepSize": "0.00000000",
        },
        {"filterType": "TRAILING_DELTA", "minTrailingAboveDelta": 10},
        {
            "filterType": "PERCENT_PRICE_BY_SIDE",
            "bidMultiplierUp": "1.2",
            "bidMultiplierDown": "0.5",
            "askMultiplierUp": "2",
            "askMultiplierDown": "0.8",
            "avgPriceMins": 5,
        },
        {
            "filterType": "NOTIONAL",
            "minNotional": found["smallest_value"],
            "applyMinToMarket": True,
            "maxNotional": "9000000.00000000",
            "applyMaxToMarket": False,
            "avgPriceMins": 5,
        },
        {"filterType": "MAX_NUM_ORDERS", "maxNumOrders": 200},
        {"filterType": "MAX_NUM_ORDER_LISTS", "maxNumOrderLists": 20},
        {"filterType": "MAX_NUM_ALGO_ORDERS", "maxNumAlgoOrders": int(found["stop_orders"])},
        {"filterType": "MAX_NUM_ORDER_AMENDS", "maxNumOrderAmends": 10},
    ]


class Exchange(StandIn):
    changes = frozenset({ORDER, TRY_OUT, BOTH, CANCEL, CANCEL_BOTH})

    def __init__(self, now: Callable[[], datetime]) -> None:
        super().__init__(now)
        self.books: dict[str, Book] = {}
        self.rules: dict[str, list[Row]] = {}
        self.fee = Decimal("0.001")
        # Account numbers that pay their fees in BNB.
        self.pay_in_bnb: set[int] = set()
        # How much is locked for an order that waits to buy: this share of its highest price.
        # Binance does not say what it locks for a stop-loss at the market price, or whether it
        # locks anything. So the bot has to get along with every answer.
        self.locks = Decimal(1)
        # What is still locked of that, for each customer and order. Two that belong together
        # share the same money.
        self._waits: dict[tuple[int, int], Decimal] = {}
        self._last_list = 0
        self.open_market("BNB", "600")

    # --- The market ---

    def open_market(self, coin: str, price: str, ask: str | None = None, **rules: str) -> str:
        """A pair with USDT that has had this price for more than a year."""
        pair = self.add_pair(coin, "USDT")
        self.set_prices(pair, {self._now() - timedelta(days=500): price})
        symbol = f"{coin}USDT"
        self.rules[symbol] = pair_rules(**rules)
        self._make_book(symbol, Decimal(price), ask)
        return symbol

    def move(self, symbol: str, price: str, ask: str | None = None) -> None:
        """The price jumps, which carries out waiting orders on the way."""
        self.courses[symbol].steps.append((self.now(), Decimal(price)))
        self._make_book(symbol, Decimal(price), ask)
        for customer in {id(each): each for each in self.customers.values()}.values():
            for row in list(customer.orders[symbol]):
                if row["status"] in OPEN:
                    self._carry_out_waiting(customer, row, Decimal(price))

    def offer(
        self,
        symbol: str,
        bids: Mapping[str, str] | None = None,
        asks: Mapping[str, str] | None = None,
    ) -> None:
        """Only this much is offered, at these prices."""
        book = self.books[symbol]
        if bids is not None:
            book.bids = [(Decimal(price), Decimal(amount)) for price, amount in bids.items()]
        if asks is not None:
            book.asks = [(Decimal(price), Decimal(amount)) for price, amount in asks.items()]

    def _make_book(self, symbol: str, price: Decimal, ask: str | None) -> None:
        self.books[symbol] = Book([(price, PLENTY)], [(Decimal(ask or price), PLENTY)])

    def _last(self, symbol: str) -> Decimal:
        return self.courses[symbol].at(self.now())

    # --- What you do on Binance yourself ---

    def sell_by_hand(self, customer: Customer, symbol: str, quantity: str) -> Row:
        price = f"{self.books[symbol].bids[0][0]:f}"
        fee = f"{Decimal(quantity) * Decimal(price) * self.fee:.8f}"
        coin = symbol.removesuffix("USDT")
        return customer.trade(
            (coin, "USDT"), "SELL", quantity, price, self.now(), fee=(fee, "USDT")
        )

    def cancel_by_hand(self, customer: Customer, row: Row) -> None:
        self._end_waiting(customer, row, "CANCELED")

    def buy_by_hand(self, customer: Customer, symbol: str, quantity: str) -> Row:
        price = f"{self.books[symbol].asks[0][0]:f}"
        coin = symbol.removesuffix("USDT")
        fee = f"{Decimal(quantity) * self.fee:.8f}"
        return customer.trade((coin, "USDT"), "BUY", quantity, price, self.now(), fee=(fee, coin))

    def fill_part(self, customer: Customer, row: Row, quantity: str) -> None:
        """Somebody takes a part of a take-profit, and the rest keeps waiting."""
        self._end_others(customer, row)
        self._trade(customer, row, Decimal(quantity), Decimal(row["price"]))
        row["status"] = "PARTIALLY_FILLED"

    def reset(self, customer: Customer, **funds: str) -> None:
        """Demo Trading forgets everything and starts with new funds."""
        customer.orders.clear()
        customer.trades.clear()
        self._waits = {key: usdt for key, usdt in self._waits.items() if key[0] != customer.uid}
        customer.set_funds(**funds)

    # --- Answering ---

    def _find(
        self,
        kind: AccountKind,
        request: httpx2.Request,
        path: str,
        query: str,
        params: dict[str, str],
    ) -> Any:
        if path == "/api/v3/exchangeInfo":
            return self._info(params)
        if path == "/api/v3/ticker/bookTicker":
            return [self._best_price(symbol) for symbol in self._chosen(params)]
        if path == "/api/v3/avgPrice":
            [symbol] = self._chosen(params)
            price = f"{self._last(symbol):f}"
            return {"mins": 5, "price": price, "closeTime": ms(self.now())}
        answer: Callable[[Customer, dict[str, str]], Any] | None = {
            "/api/v3/order": self._one_order,
            "/api/v3/account/commission": self._fees,
            ORDER: self._place,
            TRY_OUT: self._try_out,
            BOTH: self._place_both,
            CANCEL: self._cancel,
            CANCEL_BOTH: self._cancel_both,
        }.get(path)
        if path == "/api/v3/myTrades" and "fromId" not in params:
            answer = self._trades_of_order
        if answer is None:
            return super()._find(kind, request, path, query, params)
        customer = self._customer(kind, request, query, params)
        if path in self.changes and not customer.permissions["enableSpotAndMarginTrading"]:
            raise Refusal(401, -2015, "Invalid API-key, IP, or permissions for action.")
        return answer(customer, params)

    def _chosen(self, params: dict[str, str]) -> list[str]:
        if "symbol" in params:
            symbols = [params["symbol"]]
        else:
            symbols = [name.strip('"') for name in params["symbols"][1:-1].split(",")]
        if any(symbol not in self.pairs for symbol in symbols):
            raise Refusal(400, -1121, "Invalid symbol.")
        return symbols

    def _info(self, params: dict[str, str]) -> Row:
        symbols = self._chosen(params) if "symbol" in params else list(self.pairs)
        return {
            "symbols": [
                {
                    "symbol": symbol,
                    "baseAsset": self.pairs[symbol][0],
                    "quoteAsset": self.pairs[symbol][1],
                    "status": self.pairs[symbol][2],
                    "filters": self.rules.get(symbol, pair_rules()),
                    "orderTypes": [
                        "LIMIT",
                        "LIMIT_MAKER",
                        "MARKET",
                        "STOP_LOSS",
                        "STOP_LOSS_LIMIT",
                        "TAKE_PROFIT",
                        "TAKE_PROFIT_LIMIT",
                    ],
                    "ocoAllowed": True,
                    "isSpotTradingAllowed": True,
                }
                for symbol in symbols
            ]
        }

    def _best_price(self, symbol: str) -> Row:
        """Nothing is offered for a pair that is closed."""
        book, open_now = self.books.get(symbol), self.pairs[symbol][2] == "TRADING"
        bids = book.bids if book and open_now else []
        asks = book.asks if book and open_now else []
        return {
            "symbol": symbol,
            "bidPrice": f"{bids[0][0]:f}" if bids else "0.00000000",
            "bidQty": f"{bids[0][1]:f}" if bids else "0.00000000",
            "askPrice": f"{asks[0][0]:f}" if asks else "0.00000000",
            "askQty": f"{asks[0][1]:f}" if asks else "0.00000000",
        }

    def _fees(self, _: Customer, params: dict[str, str]) -> Row:
        nothing = {name: "0.00000000" for name in ("maker", "taker", "buyer", "seller")}
        return {
            "symbol": params["symbol"],
            "standardCommission": nothing | {"maker": f"{self.fee:f}", "taker": f"{self.fee:f}"},
            "specialCommission": nothing,
            "taxCommission": nothing,
            "discount": {"enabledForAccount": True, "discountAsset": "BNB", "discount": "0.75"},
        }

    def _one_order(self, customer: Customer, params: dict[str, str]) -> Row:
        for row in reversed(customer.orders[params["symbol"]]):
            if _is_meant(row, params):
                return row
        raise Refusal(400, -2013, "Order does not exist.")

    def _trades_of_order(self, customer: Customer, params: dict[str, str]) -> list[Row]:
        number = int(params["orderId"])
        return [row for row in customer.trades[params["symbol"]] if row["orderId"] == number]

    # --- Placing ---

    def _place(self, customer: Customer, params: dict[str, str]) -> Row:
        if params["type"] == "LIMIT" and params["timeInForce"] == "IOC":
            row = self._new(customer, params, params["newClientOrderId"], params["type"])
            return self._fill_now(customer, row)
        [row] = self._wait_with(
            customer, [self._new(customer, params, params["newClientOrderId"], params["type"])]
        )
        return row

    def _try_out(self, customer: Customer, params: dict[str, str]) -> Row:
        """Checks the rules of the pair, but not the balance."""
        row = self._new(customer, params, params["newClientOrderId"], params["type"], keep=False)
        self._check_waiting([row])
        return {}

    def _place_both(self, customer: Customer, params: dict[str, str]) -> Row:
        self._last_list += 1
        rows = []
        for half in ("below", "above"):
            prices = {"price": f"{half}Price", "stopPrice": f"{half}StopPrice"}
            its_own = {name: params[given] for name, given in prices.items() if given in params}
            client_id, kind = params[f"{half}ClientOrderId"], params[f"{half}Type"]
            rows.append(self._new(customer, params | its_own, client_id, kind))
        lists = {
            row["orderListId"]
            for row in customer.orders[params["symbol"]]
            if row["status"] in OPEN and row["orderListId"] != -1
        }
        if len(lists) >= 20:
            raise self._broken("MAX_NUM_ORDER_LISTS")
        for row in rows:
            row["orderListId"] = self._last_list
        self._wait_with(customer, rows)
        return {
            "orderListId": self._last_list,
            "contingencyType": "OCO",
            "listStatusType": "EXEC_STARTED",
            "listOrderStatus": "EXECUTING",
            "listClientOrderId": params["listClientOrderId"],
            "transactionTime": ms(self.now()),
            "symbol": params["symbol"],
            "orders": [
                {name: row[name] for name in ("symbol", "orderId", "clientOrderId")} for row in rows
            ],
            "orderReports": rows,
        }

    def _new(
        self,
        customer: Customer,
        params: dict[str, str],
        client_id: str,
        kind: str,
        *,
        keep: bool = True,
    ) -> Row:
        symbol = params["symbol"]
        if symbol not in self.pairs:
            raise Refusal(400, -1121, "Invalid symbol.")
        if self.pairs[symbol][2] != "TRADING":
            raise Refusal(400, -1013, "Market is closed.")
        others = [row for row in customer.orders[symbol] if row["status"] in OPEN]
        if any(row["clientOrderId"] == client_id for row in others):
            raise Refusal(400, -2010, "Duplicate order sent.")
        row = {
            "symbol": symbol,
            "orderId": customer.number() if keep else 0,
            "orderListId": -1,
            "clientOrderId": client_id,
            "transactTime": ms(self.now()),
            "price": params.get("price", "0.00000000"),
            "origQty": params["quantity"],
            "executedQty": "0.00000000",
            "cummulativeQuoteQty": "0.00000000",
            "status": "NEW",
            "timeInForce": params.get("timeInForce", "GTC"),
            "type": kind,
            "side": params["side"],
            "stopPrice": params.get("stopPrice", "0.00000000"),
            "time": ms(self.now()),
            "updateTime": ms(self.now()),
        }
        self._check_rules(symbol, row, others)
        return row

    def _check_rules(self, symbol: str, row: Row, others: list[Row]) -> None:
        rules = {rule["filterType"]: rule for rule in self.rules[symbol]}
        quantity, price = Decimal(row["origQty"]), _price_of(row)
        lot, tick = rules["LOT_SIZE"], rules["PRICE_FILTER"]
        if quantity % Decimal(lot["stepSize"]) or not (
            Decimal(lot["minQty"]) <= quantity <= Decimal(lot["maxQty"])
        ):
            raise self._broken("LOT_SIZE", row)
        if price % Decimal(tick["tickSize"]) or price <= 0:
            raise self._broken("PRICE_FILTER", row)
        if quantity * price < Decimal(rules["NOTIONAL"]["minNotional"]):
            raise self._broken("NOTIONAL", row)
        limits = rules["PERCENT_PRICE_BY_SIDE"]
        side = "bid" if row["side"] == "BUY" else "ask"
        lowest, highest = (
            self._last(symbol) * Decimal(limits[f"{side}Multiplier{end}"]) for end in ("Down", "Up")
        )
        if row["type"] != "STOP_LOSS" and not lowest <= price <= highest:
            raise Refusal(400, -1013, "Filter failure: PERCENT_PRICE_BY_SIDE")
        if len(others) >= rules["MAX_NUM_ORDERS"]["maxNumOrders"]:
            raise self._broken("MAX_NUM_ORDERS", row)
        stops = sum(other["type"] == "STOP_LOSS" for other in others)
        if row["type"] == "STOP_LOSS" and stops >= rules["MAX_NUM_ALGO_ORDERS"]["maxNumAlgoOrders"]:
            raise self._broken("MAX_NUM_ALGO_ORDERS", row)

    def _broken(self, rule: str, row: Row | None = None) -> Refusal:
        self.violations.append(f"{rule}: {row}")
        return Refusal(400, -1013, f"Filter failure: {rule}")

    # --- Carrying out ---

    def _fill_now(self, customer: Customer, row: Row) -> Row:
        symbol, limit = row["symbol"], Decimal(row["price"])
        wanted = Decimal(row["origQty"])
        buying = row["side"] == "BUY"
        coin, needed = ("USDT", wanted * limit) if buying else (self.pairs[symbol][0], wanted)
        if customer.spot[coin][0] < needed:
            raise Refusal(400, -2010, "Account has insufficient balance for requested action.")
        customer.orders[symbol].append(row)
        book = self.books[symbol]
        self._take(customer, row, wanted, book.asks if buying else book.bids, limit)
        row["status"] = "FILLED" if Decimal(row["executedQty"]) == wanted else "EXPIRED"
        return row

    def _take(
        self,
        customer: Customer,
        row: Row,
        wanted: Decimal,
        levels: list[tuple[Decimal, Decimal]],
        limit: Decimal | None,
    ) -> None:
        for number, (price, offered) in enumerate(levels):
            too_far = limit is not None and (
                price > limit if row["side"] == "BUY" else price < limit
            )
            quantity = min(wanted, offered)
            if limit is None and row["side"] == "BUY":
                quantity = min(quantity, self._affordable(customer, row, price))
            if too_far or quantity <= 0:
                continue
            self._trade(customer, row, quantity, price)
            levels[number] = price, offered - quantity
            wanted -= quantity

    def _affordable(self, customer: Customer, row: Row, price: Decimal) -> Decimal:
        """An order at the market price ends when there is no money left."""
        money = customer.spot["USDT"][0] + self._waits.get(_together(customer, row), ZERO)
        lot = next(r for r in self.rules[row["symbol"]] if r["filterType"] == "LOT_SIZE")
        step = Decimal(lot["stepSize"])
        return max(money, ZERO) / price // step * step

    def _trade(self, customer: Customer, row: Row, quantity: Decimal, price: Decimal) -> None:
        """One trade: the balances, the fee and the record."""
        coin, quote, _ = self.pairs[row["symbol"]]
        value, buying = quantity * price, row["side"] == "BUY"
        if buying:
            # What is locked for it first, and then what is free.
            ours = _together(customer, row)
            locked = min(value, self._waits.get(ours, ZERO))
            if locked:
                self._waits[ours] -= locked
            customer.spot[quote][1] -= locked
            customer.spot[quote][0] -= value - locked
            customer.spot[coin][0] += quantity
        else:
            # What waits on Binance is locked.
            customer.spot[coin][1 if row["type"] != "LIMIT" else 0] -= quantity
            customer.spot[quote][0] += value
        fee, asset = quantity * self.fee if buying else value * self.fee, coin if buying else quote
        if customer.uid in self.pay_in_bnb:
            in_bnb = value * self.fee * Decimal("0.75") / self._last("BNBUSDT")
            if customer.spot["BNB"][0] >= in_bnb:
                fee, asset = in_bnb, "BNB"
        fee = fee.quantize(SMALLEST_FEE)
        customer.spot[asset][0] -= fee
        row["executedQty"] = f"{Decimal(row['executedQty']) + quantity:f}"
        row["cummulativeQuoteQty"] = f"{Decimal(row['cummulativeQuoteQty']) + value:f}"
        row["updateTime"] = ms(self.now())
        customer.trades[row["symbol"]].append(
            {
                "symbol": row["symbol"],
                "id": customer.number(),
                "orderId": row["orderId"],
                "orderListId": row["orderListId"],
                "price": f"{price:f}",
                "qty": f"{quantity:f}",
                "quoteQty": f"{value:f}",
                "commission": f"{fee:f}",
                "commissionAsset": asset,
                "time": ms(self.now()),
                "isBuyer": buying,
                "isMaker": row["type"] == "LIMIT_MAKER",
                "isBestMatch": True,
            }
        )
        if any(amount < 0 for amounts in customer.spot.values() for amount in amounts):
            self.violations.append(f"a negative balance after {row}")

    # --- Orders that wait ---

    def _check_waiting(self, rows: Iterable[Row]) -> None:
        for row in rows:
            if row["type"] in AT_ONCE and _is_reached(row, self._last(row["symbol"])):
                raise Refusal(400, -2010, AT_ONCE[row["type"]])

    def _wait_with(self, customer: Customer, rows: list[Row]) -> list[Row]:
        self._check_waiting(rows)
        first = rows[0]
        coin, quote, _ = self.pairs[first["symbol"]]
        # Two that belong together share the same coins, or the same money.
        amount = Decimal(first["origQty"])
        if first["side"] == "BUY":
            coin = quote
            amount *= max(_price_of(row) for row in rows) * self.locks
        amounts = customer.spot[coin]
        if amounts[0] < amount:
            raise Refusal(400, -2010, "Account has insufficient balance for requested action.")
        amounts[0], amounts[1] = amounts[0] - amount, amounts[1] + amount
        if first["side"] == "BUY":
            self._waits[_together(customer, first)] = amount
        customer.orders[first["symbol"]].extend(rows)
        return rows

    def _carry_out_waiting(self, customer: Customer, row: Row, price: Decimal) -> None:
        if row["type"] not in AT_ONCE or not _is_reached(row, price):
            return
        left = Decimal(row["origQty"]) - Decimal(row["executedQty"])
        self._end_others(customer, row)
        if row["type"] == "STOP_LOSS":
            book = self.books[row["symbol"]]
            self._take(customer, row, left, book.asks if row["side"] == "BUY" else book.bids, None)
        else:
            self._trade(customer, row, left, Decimal(row["price"]))
        if Decimal(row["executedQty"]) == Decimal(row["origQty"]):
            row["status"] = "FILLED"
            self._unlock(customer, row)
        else:
            self._end_waiting(customer, row, "EXPIRED")

    def _unlock(self, customer: Customer, row: Row) -> None:
        """What an order did not need of the money that waited with it."""
        rest = self._waits.pop(_together(customer, row), ZERO)
        amounts = customer.spot[self.pairs[row["symbol"]][1]]
        amounts[0], amounts[1] = amounts[0] + rest, amounts[1] - rest

    def _end_others(self, customer: Customer, row: Row) -> None:
        """The other one of the two ends as soon as this one begins to fill."""
        for other in self._list_of(customer, row):
            if other is not row and other["status"] in OPEN:
                other["status"], other["updateTime"] = "EXPIRED", ms(self.now())

    def _end_waiting(self, customer: Customer, row: Row, status: str) -> None:
        rows = [each for each in self._list_of(customer, row) if each["status"] in OPEN]
        if row["side"] == "BUY":
            self._unlock(customer, row)
        else:
            left = max(Decimal(each["origQty"]) - Decimal(each["executedQty"]) for each in rows)
            amounts = customer.spot[self.pairs[row["symbol"]][0]]
            amounts[0], amounts[1] = amounts[0] + left, amounts[1] - left
        for each in rows:
            each["status"], each["updateTime"] = status, ms(self.now())

    def _list_of(self, customer: Customer, row: Row) -> list[Row]:
        if row["orderListId"] == -1:
            return [row]
        same = customer.orders[row["symbol"]]
        return [each for each in same if each["orderListId"] == row["orderListId"]]

    def _cancel(self, customer: Customer, params: dict[str, str]) -> Row:
        for row in customer.orders[params["symbol"]]:
            if _is_meant(row, params) and row["status"] in OPEN:
                self._end_waiting(customer, row, "CANCELED")
                return row
        raise Refusal(400, -2011, "Unknown order sent.")

    def _cancel_both(self, customer: Customer, params: dict[str, str]) -> Row:
        for row in customer.orders[params["symbol"]]:
            if row["orderListId"] == int(params["orderListId"]) and row["status"] in OPEN:
                self._end_waiting(customer, row, "CANCELED")
                return {"orderListId": row["orderListId"], "listOrderStatus": "ALL_DONE"}
        raise Refusal(400, -2011, "Unknown order list sent.")


def _price_of(row: Row) -> Decimal:
    """The limit, or the price at which a stop-loss begins."""
    return Decimal(row["price"]) or Decimal(row["stopPrice"])


def _is_reached(row: Row, price: Decimal) -> bool:
    """A long has its stop-loss below the price and its take-profit above it. For a short, it is
    the other way round."""
    above = (row["type"] == "STOP_LOSS") == (row["side"] == "BUY")
    return price >= _price_of(row) if above else price <= _price_of(row)


def _together(customer: Customer, row: Row) -> tuple[int, int]:
    """The same for two orders that belong together."""
    in_list = row["orderListId"] != -1
    return customer.uid, row["orderListId"] if in_list else -row["orderId"]


def _is_meant(row: Row, params: dict[str, str]) -> bool:
    if "orderId" in params:
        return bool(row["orderId"] == int(params["orderId"]))
    return bool(row["clientOrderId"] == params["origClientOrderId"])
