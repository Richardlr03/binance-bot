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
        above, below = both.take_profit, both.stop_loss
        return self._send(
            "POST",
            BOTH,
            {
                "symbol": above.symbol,
                "side": "SELL",
                "quantity": _plain(above.quantity),
                "listClientOrderId": both.client_id,
                "aboveType": "LIMIT_MAKER",
                "abovePrice": _plain(above.price),
                "aboveClientOrderId": above.client_id,
                "belowType": "STOP_LOSS",
                "belowStopPrice": _plain(below.stop_price),
                "belowClientOrderId": below.client_id,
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
        "quantity": _plain(order.quantity),
        "newClientOrderId": order.client_id,
        "newOrderRespType": "RESULT",
    }
    match order:
        case FillNow(side=side, price=price):
            return params | {
                "side": side.upper(),
                "type": "LIMIT",
                "timeInForce": "IOC",
                "price": _plain(price),
            }
        case StopLoss(stop_price=stop_price):
            return params | {"side": "SELL", "type": "STOP_LOSS", "stopPrice": _plain(stop_price)}
        case TakeProfit(price=price):
            return params | {"side": "SELL", "type": "LIMIT_MAKER", "price": _plain(price)}
        case _:
            assert_never(order)


def _plain(amount: Decimal) -> str:
    """Such as 0.00001, and never 1E-5."""
    return f"{amount.normalize():f}"
