"""Sending orders: only to Demo Trading, exactly once, and honest about what happened."""

import ast
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import httpx2
import pytest
from pydantic import SecretStr

from app.binance.client import new_http
from app.binance.errors import BinanceProblem, SlowDown
from app.binance.limits import THE_ENGINE, Pacer
from app.binance.signing import hmac_key
from app.core.clock import to_milliseconds
from app.execution import demo_orders
from app.execution.demo_orders import DemoOrders
from app.execution.sender import Both, FillNow, StopLoss, TakeProfit, is_clear_no

NOW = datetime(2026, 3, 2, 9, 0, 0, tzinfo=UTC)
KEY = hmac_key(SecretStr("my-api-key"), SecretStr("my-secret"))
BUY = FillNow("bnbot-1", "BTCUSDT", "buy", Decimal("0.01000"), Decimal("48300.10"))
# Those of a long sell it, and those of a short buy it back.
STOP = StopLoss("bnbot-2", "BTCUSDT", "sell", Decimal("0.00999"), Decimal(45000))
TAKE = TakeProfit("bnbot-3", "BTCUSDT", "sell", Decimal("0.00999"), Decimal(52000))
BOTH = Both("bnbot-4", STOP, TAKE)
STOP_OF_SHORT = StopLoss("bnbot-5", "BTCUSDT", "buy", Decimal("0.01002"), Decimal(52000))
TAKE_OF_SHORT = TakeProfit("bnbot-6", "BTCUSDT", "buy", Decimal("0.01002"), Decimal(45000))
BOTH_OF_SHORT = Both("bnbot-7", STOP_OF_SHORT, TAKE_OF_SHORT)


class Line:
    def __init__(self) -> None:
        self.requests: list[httpx2.Request] = []
        self.answer: httpx2.Response | Exception = httpx2.Response(200, json={"orderId": 1})
        self.waited: list[float] = []
        self.pacer = Pacer(lambda: 0.0, self.waited.append, THE_ENGINE)
        http = new_http(httpx2.MockTransport(self._take))
        self.orders = DemoOrders(http, self.pacer, KEY, lambda: NOW)

    def _take(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def sent(self) -> tuple[str, str, dict[str, str]]:
        """The method, the address without the question mark part, and what was in that part."""
        [request] = self.requests
        parts = urlsplit(str(request.url))
        params = dict(parse_qsl(parts.query))
        assert request.headers["x-mbx-apikey"] == "my-api-key"
        assert KEY.sign(parts.query.rpartition("&signature=")[0]) == params.pop("signature")
        assert params.pop("timestamp") == str(to_milliseconds(NOW))
        # So an order that got stuck on the way is never carried out later.
        assert params.pop("recvWindow") == "5000"
        return request.method, f"{parts.scheme}://{parts.netloc}{parts.path}", params


@pytest.fixture
def line() -> Line:
    return Line()


ORDER = "https://demo-api.binance.com/api/v3/order"
LIST = "https://demo-api.binance.com/api/v3/orderList"
COMMON = {"symbol": "BTCUSDT", "newOrderRespType": "RESULT"}
type Action = Callable[[DemoOrders], object]
ACTIONS: dict[str, tuple[Action, tuple[str, str, dict[str, str]]]] = {
    "a buy": (
        lambda orders: orders.place(BUY),
        (
            "POST",
            ORDER,
            COMMON
            | {
                "side": "BUY",
                "type": "LIMIT",
                "timeInForce": "IOC",
                "quantity": "0.01",
                "price": "48300.1",
                "newClientOrderId": "bnbot-1",
            },
        ),
    ),
    "a stop-loss": (
        lambda orders: orders.place(STOP),
        (
            "POST",
            ORDER,
            COMMON
            | {
                "side": "SELL",
                "type": "STOP_LOSS",
                "quantity": "0.00999",
                "stopPrice": "45000",
                "newClientOrderId": "bnbot-2",
            },
        ),
    ),
    "a take-profit": (
        lambda orders: orders.place(TAKE),
        (
            "POST",
            ORDER,
            COMMON
            | {
                "side": "SELL",
                "type": "LIMIT_MAKER",
                "quantity": "0.00999",
                "price": "52000",
                "newClientOrderId": "bnbot-3",
            },
        ),
    ),
    "a stop-loss with a take-profit": (
        lambda orders: orders.place_both(BOTH),
        (
            "POST",
            f"{LIST}/oco",
            COMMON
            | {
                "side": "SELL",
                "quantity": "0.00999",
                "listClientOrderId": "bnbot-4",
                "aboveType": "LIMIT_MAKER",
                "abovePrice": "52000",
                "aboveClientOrderId": "bnbot-3",
                "belowType": "STOP_LOSS",
                "belowStopPrice": "45000",
                "belowClientOrderId": "bnbot-2",
            },
        ),
    ),
    "the stop-loss of a short": (
        lambda orders: orders.place(STOP_OF_SHORT),
        (
            "POST",
            ORDER,
            COMMON
            | {
                "side": "BUY",
                "type": "STOP_LOSS",
                "quantity": "0.01002",
                "stopPrice": "52000",
                "newClientOrderId": "bnbot-5",
            },
        ),
    ),
    "the take-profit of a short": (
        lambda orders: orders.place(TAKE_OF_SHORT),
        (
            "POST",
            ORDER,
            COMMON
            | {
                "side": "BUY",
                "type": "LIMIT_MAKER",
                "quantity": "0.01002",
                "price": "45000",
                "newClientOrderId": "bnbot-6",
            },
        ),
    ),
    # The other way round: above the price it is a stop-loss, and below it a take-profit.
    "both of a short": (
        lambda orders: orders.place_both(BOTH_OF_SHORT),
        (
            "POST",
            f"{LIST}/oco",
            COMMON
            | {
                "side": "BUY",
                "quantity": "0.01002",
                "listClientOrderId": "bnbot-7",
                "aboveType": "STOP_LOSS",
                "aboveStopPrice": "52000",
                "aboveClientOrderId": "bnbot-5",
                "belowType": "LIMIT_MAKER",
                "belowPrice": "45000",
                "belowClientOrderId": "bnbot-6",
            },
        ),
    ),
    "cancelling one": (
        lambda orders: orders.cancel("BTCUSDT", 5),
        ("DELETE", ORDER, {"symbol": "BTCUSDT", "orderId": "5"}),
    ),
    "cancelling two that belong together": (
        lambda orders: orders.cancel_both("BTCUSDT", 6),
        ("DELETE", LIST, {"symbol": "BTCUSDT", "orderListId": "6"}),
    ),
    "trying one out": (
        lambda orders: orders.try_out(BUY),
        (
            "POST",
            f"{ORDER}/test",
            COMMON
            | {
                "side": "BUY",
                "type": "LIMIT",
                "timeInForce": "IOC",
                "quantity": "0.01",
                "price": "48300.1",
                "newClientOrderId": "bnbot-1",
            },
        ),
    ),
}
EVERY_ACTION = pytest.mark.parametrize("name", ACTIONS)


@EVERY_ACTION
def test_what_is_sent(line: Line, name: str) -> None:
    act, expected = ACTIONS[name]
    act(line.orders)
    assert line.sent() == expected


def test_the_address_is_written_into_the_code() -> None:
    """There is one web address in the file, and it is only used by the one function that sends."""
    source = Path(demo_orders.__file__).read_text(encoding="utf-8")
    texts = [
        node.value
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and "://" in node.value
    ]
    assert texts == ["https://demo-api.binance.com"]
    assert source.count("ADDRESS") == 2
    # Nothing about where to send can be handed in.
    parameters = DemoOrders.__init__.__annotations__
    assert set(parameters) == {"http", "pacer", "key", "time", "return"}


@EVERY_ACTION
@pytest.mark.parametrize(
    "elsewhere", ["https://api.binance.com/api/v3/order", "https://example.com/"]
)
def test_it_does_not_follow_anyone_to_another_address(
    line: Line, name: str, elsewhere: str
) -> None:
    line.answer = httpx2.Response(307, headers={"location": elsewhere})
    with pytest.raises(BinanceProblem):
        ACTIONS[name][0](line.orders)
    assert [request.url.host for request in line.requests] == ["demo-api.binance.com"]


def refusal(code: int, message: str = "no", status: int = 400) -> httpx2.Response:
    return httpx2.Response(status, json={"code": code, "msg": message})


CLEAR = {
    "not enough money": refusal(-2010, "Account has insufficient balance for requested action."),
    "against the rules of the pair": refusal(-1013, "Filter failure: NOTIONAL"),
    "gone already": refusal(-2011, "Unknown order sent."),
    "the key may not trade": refusal(-2015, "Invalid API-key, IP, or permissions for action."),
    "too many requests": httpx2.Response(429, headers={"retry-after": "7"}),
    "banned for a while": httpx2.Response(418, headers={"retry-after": "120"}),
}
UNCLEAR: dict[str, httpx2.Response | Exception] = {
    "no connection": httpx2.ConnectError("refused"),
    "no answer in time": httpx2.ReadTimeout("slow"),
    "the line broke": httpx2.RemoteProtocolError("closed"),
    "an error on their side": httpx2.Response(500, text="oops"),
    "nobody home": httpx2.Response(503, json={"code": -1008, "msg": "Server is busy."}),
    "a timeout on their side": refusal(-1007, "Timeout waiting for response."),
    "nothing known": refusal(-1006, "Execution status unknown."),
    "a clock that is off": refusal(-1021, "Timestamp is outside of the recvWindow."),
    "an answer that cannot be read": httpx2.Response(200, text="<html>"),
    "a list instead of an order": httpx2.Response(200, json=[]),
    "a refusal by something in between": httpx2.Response(407, json={"msg": "Proxy says no"}),
    "it is there already": refusal(-2010, "Duplicate order sent."),
}


@pytest.mark.parametrize("what", CLEAR)
def test_a_clear_no(line: Line, what: str) -> None:
    line.answer = CLEAR[what]
    with pytest.raises(BinanceProblem) as caught:
        line.orders.place(BUY)
    assert is_clear_no(caught.value)
    assert len(line.requests) == 1


@pytest.mark.parametrize("what", UNCLEAR)
def test_everything_else_may_have_been_carried_out(line: Line, what: str) -> None:
    """And it is still sent only once: whoever sends it again might buy twice."""
    line.answer = UNCLEAR[what]
    with pytest.raises(BinanceProblem) as caught:
        line.orders.place(BUY)
    assert not is_clear_no(caught.value)
    assert len(line.requests) == 1
    assert line.waited == []


def test_nothing_is_sent_while_binance_wants_quiet(line: Line) -> None:
    line.pacer.pause(60)
    with pytest.raises(SlowDown) as caught:
        line.orders.place(BUY)
    assert is_clear_no(caught.value)
    assert line.requests == []


def test_an_error_says_nothing_about_the_key(line: Line) -> None:
    line.answer = httpx2.ConnectError("https://demo-api.binance.com/?signature=abc my-api-key")
    with pytest.raises(BinanceProblem) as caught:
        line.orders.place(BUY)
    assert "my-api-key" not in str(caught.value)
    assert "signature" not in str(caught.value)


@pytest.mark.parametrize(
    ("amount", "text"),
    [("0.00001000", "0.00001"), ("1E+3", "1000"), ("1E-8", "0.00000001"), ("12.50", "12.5")],
)
def test_amounts_are_written_the_way_binance_reads_them(line: Line, amount: str, text: str) -> None:
    line.orders.place(FillNow("bnbot-1", "BTCUSDT", "sell", Decimal(amount), Decimal(amount)))
    _, _, params = line.sent()
    assert (params["quantity"], params["price"], params["side"]) == (text, text, "SELL")
