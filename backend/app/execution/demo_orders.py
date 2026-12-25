"""Places and cancels orders in Demo Trading. Nothing else in this program can do that.

The address is written down here on purpose, and there is no way to hand this another one. So the
bot cannot reach your real account from this computer, whatever its settings and its key are.
"""

from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from typing import Any, assert_never

import httpx2

from app.binance.answers import read_answer
from app.binance.errors import SlowDown, UnexpectedAnswer, Unreachable
from app.binance.limits import Pacer
from app.binance.signing import ApiKey, signed
from app.core.clock import to_milliseconds
from app.execution.sender import VALID_FOR, Both, FillNow, NewOrder, StopLoss, TakeProfit

ADDRESS = "https://demo-api.binance.com"
ORDER = "/api/v3/order"
TRY_OUT = "/api/v3/order/test"
BOTH = "/api/v3/orderList/oco"
CANCEL_BOTH = "/api/v3/orderList"


class DemoOrders:
    def __init__(
        self, http: httpx2.Client, pacer: Pacer, key: ApiKey, time: Callable[[], datetime]
    ) -> None:
        """`time` is Binance's clock."""
        self._http = http
        self._pacer = pacer
        self._key = key
        self._time = time

    def place(self, order: NewOrder) -> dict[str, Any]:
        return self._send("POST", ORDER, _params(order))

    def place_both(self, both: Both) -> dict[str, Any]:
        stop_loss = {
            "Type": "STOP_LOSS",
            "StopPrice": _plain(both.stop_loss.stop_price),
            "ClientOrderId": both.stop_loss.client_id,
        }
        take_profit = {
            "Type": "LIMIT_MAKER",
            "Price": _plain(both.take_profit.price),
            "ClientOrderId": both.take_profit.client_id,
        }
        # Of the current price. A long sells for more above it, and a short buys back for less
        # below it.
        long = both.stop_loss.side == "sell"
        above, below = (take_profit, stop_loss) if long else (stop_loss, take_profit)
        return self._send(
            "POST",
            BOTH,
            {
                "symbol": both.stop_loss.symbol,
                "side": both.stop_loss.side.upper(),
                "quantity": _plain(both.stop_loss.quantity),
                "listClientOrderId": both.client_id,
                **{f"above{name}": value for name, value in above.items()},
                **{f"below{name}": value for name, value in below.items()},
                "newOrderRespType": "RESULT",
            },
        )

    def cancel(self, symbol: str, order_id: int) -> dict[str, Any]:
        return self._send("DELETE", ORDER, {"symbol": symbol, "orderId": order_id})

    def cancel_both(self, symbol: str, list_id: int) -> dict[str, Any]:
        return self._send("DELETE", CANCEL_BOTH, {"symbol": symbol, "orderListId": list_id})

    def try_out(self, order: NewOrder) -> None:
        self._send("POST", TRY_OUT, _params(order))

    def _send(self, method: str, path: str, params: dict[str, str | int]) -> dict[str, Any]:
        """Exactly once. Nothing here, and nothing that calls this, sends the same order again."""
        self._pacer.now_or_never("trading", 1)
        query = signed(self._key, params, to_milliseconds(self._time()), VALID_FOR)
        headers = {"X-MBX-APIKEY": self._key.key.get_secret_value()}
        try:
            answer = self._http.request(method, f"{ADDRESS}{path}?{query}", headers=headers)
        except httpx2.RequestError as error:
            # Only the kind of error, because the whole error knows the address and the key.
            raise Unreachable(f"Binance did not answer ({type(error).__name__}).") from None
        try:
            body = read_answer("demo", path, answer)
        except SlowDown as problem:
            self._pacer.pause(max(problem.seconds, 60))
            raise
        if not isinstance(body, dict):
            raise UnexpectedAnswer(f"Binance's answer to {path} cannot be read.")
        return body


def _params(order: NewOrder) -> dict[str, str | int]:
    params: dict[str, str | int] = {
        "symbol": order.symbol,
        "side": order.side.upper(),
        "quantity": _plain(order.quantity),
        "newClientOrderId": order.client_id,
        "newOrderRespType": "RESULT",
    }
    match order:
        case FillNow(price=price):
            return params | {"type": "LIMIT", "timeInForce": "IOC", "price": _plain(price)}
        case StopLoss(stop_price=stop_price):
            return params | {"type": "STOP_LOSS", "stopPrice": _plain(stop_price)}
        case TakeProfit(price=price):
            return params | {"type": "LIMIT_MAKER", "price": _plain(price)}
        case _:
            assert_never(order)


def _plain(amount: Decimal) -> str:
    """Such as 0.00001, and never 1E-5."""
    return f"{amount.normalize():f}"
