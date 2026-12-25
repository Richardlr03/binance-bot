"""The connection to Binance: what it may ask, how it signs, and how it reacts to trouble."""

import ast
import re
from base64 import b64decode
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

import httpx2
import pytest
from nacl.signing import VerifyKey
from pydantic import SecretStr

from app.binance import endpoints
from app.binance.client import RETRY_AFTER, Binance, new_http
from app.binance.endpoints import Endpoint
from app.binance.errors import (
    BinanceProblem,
    KeyRefused,
    RequestRefused,
    SlowDown,
    UnexpectedAnswer,
    Unreachable,
)
from app.binance.limits import BINANCE_ALLOWS, THE_ENGINE, THE_SYNC, Pacer
from app.binance.signing import ApiKey, ed25519_key, hmac_key, new_ed25519_pair
from app.core.settings import AccountKind

BACKEND = Path(__file__).parents[2] / "backend"

# Typed out on purpose. Anything new must be added here too, by someone who checked that it can
# only read.
ALLOWED = {
    "/api/v3/account",
    "/api/v3/account/commission",
    "/api/v3/allOrders",
    "/api/v3/avgPrice",
    "/api/v3/exchangeInfo",
    "/api/v3/klines",
    "/api/v3/myTrades",
    "/api/v3/openOrders",
    # Only with GET, which asks about an order.
    "/api/v3/order",
    "/api/v3/ticker/bookTicker",
    "/api/v3/ticker/price",
    "/api/v3/time",
    "/sapi/v1/account/apiRestrictions",
    "/sapi/v1/accountSnapshot",
    "/sapi/v1/asset/assetDividend",
    "/sapi/v1/asset/dribblet",
    "/sapi/v1/asset/transfer",
    "/sapi/v1/asset/wallet/balance",
    "/sapi/v1/c2c/orderMatch/listUserOrderHistory",
    "/sapi/v1/capital/deposit/hisrec",
    "/sapi/v1/capital/withdraw/history",
    "/sapi/v1/convert/tradeFlow",
    "/sapi/v1/fiat/orders",
    "/sapi/v1/fiat/payments",
    "/sapi/v1/pay/transactions",
    "/sapi/v1/simple-earn/flexible/history/redemptionRecord",
    "/sapi/v1/simple-earn/flexible/history/rewardsRecord",
    "/sapi/v1/simple-earn/flexible/history/subscriptionRecord",
    "/sapi/v1/simple-earn/flexible/position",
    "/sapi/v1/simple-earn/locked/history/redemptionRecord",
    "/sapi/v1/simple-earn/locked/history/rewardsRecord",
    "/sapi/v1/simple-earn/locked/history/subscriptionRecord",
    "/sapi/v1/simple-earn/locked/position",
}


class Line:
    """The other end of the line, with a clock of its own. Answers in the order they are given."""

    def __init__(self, ahead: timedelta = timedelta(0)) -> None:
        self.moment = 1000.0
        self.waited: list[float] = []
        self.requests: list[httpx2.Request] = []
        self.answers: list[httpx2.Response | Exception] = []
        self.ahead = ahead
        self.pacer = Pacer(lambda: self.moment, self.wait)

    def wait(self, seconds: float) -> None:
        self.waited.append(seconds)
        self.moment += seconds

    def now(self) -> datetime:
        return datetime(2026, 1, 1, tzinfo=UTC) + timedelta(seconds=self.moment)

    def binance(self, key: ApiKey | None = None, account: AccountKind = "real") -> Binance:
        http = new_http(httpx2.MockTransport(self._answer))
        return Binance(account, http, self.pacer, self.now, key)

    def _answer(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if request.url.path == endpoints.SERVER_TIME.path:
            moment = self.now() + self.ahead
            return httpx2.Response(200, json={"serverTime": int(moment.timestamp() * 1000)})
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def asked(self) -> list[str]:
        return [request.url.path for request in self.requests]


@pytest.fixture
def line() -> Line:
    return Line()


KEY = hmac_key(SecretStr("my-api-key"), SecretStr("my-secret"))


# --- What it may ask ---


def test_the_list_of_requests_is_exactly_this() -> None:
    assert {endpoint.path for endpoint in endpoints.READ_ONLY} == ALLOWED


def test_nothing_outside_the_list_can_be_sent(line: Line) -> None:
    binance = line.binance(KEY)
    for path in ("/api/v3/order", "/sapi/v1/capital/withdraw/apply", "/api/v3/account "):
        with pytest.raises(ValueError, match="is not a request this app may send"):
            binance.get(Endpoint(path, "trading", 1))
    assert line.requests == []


def texts_in(program: str) -> list[str]:
    """Everything between quotation marks."""
    found = (node.value for node in ast.walk(ast.parse(program)) if isinstance(node, ast.Constant))
    return [value for value in found if isinstance(value, str)]


def test_only_one_file_can_place_an_order_and_nothing_can_withdraw() -> None:
    """Checks the text of the whole program, so that this also holds for what is added later."""
    never = re.compile(
        r"withdraw/apply|/sor/|asset/dust\b|fapi|dapi|papi|/margin|convert/acceptQuote|/subscribe"
        r"|/redeem\b|/loan|sub-?account|cancelReplace|amend"
        # The same things have other names when they are sent through a WebSocket.
        r"|\border(List)?\.\w|\bsor\.|session\.logon"
    )
    orders = re.compile(r"/api/v3/order\w*(?:/\w+)*")
    # Every place that sends something goes through one of these.
    sends = re.compile(r"\.(post|put|patch|delete|request|send|stream)\(")
    files = {
        file.relative_to(BACKEND).as_posix(): file.read_text(encoding="utf-8")
        for file in BACKEND.rglob("*.py")
        if "migrations" not in file.parts
    }
    assert len(files) > 40
    for name, program in files.items():
        assert [text for text in texts_in(program) if never.search(text)] == [], name
    assert {
        name: found for name, program in files.items() if (found := orders.findall(program))
    } == {
        "app/binance/endpoints.py": ["/api/v3/order"],
        "app/execution/demo_orders.py": [
            "/api/v3/order",
            "/api/v3/order/test",
            "/api/v3/orderList/oco",
            "/api/v3/orderList",
        ],
    }
    with_http = {name: program for name, program in files.items() if "httpx2" in program}
    assert {
        name: found for name, program in with_http.items() if (found := sends.findall(program))
    } == {"app/execution/demo_orders.py": ["request"]}
    # The only programs that hold the connection.
    assert {name for name, program in files.items() if "import httpx2" in program} == {
        "app/binance/answers.py",
        "app/binance/client.py",
        "app/engine/program.py",
        "app/execution/demo_orders.py",
        "app/portfolio/checks.py",
        "app/portfolio/listener.py",
        "app/portfolio/live_prices.py",
        "app/portfolio/refresh.py",
        "app/portfolio/worker.py",
    }
    # The only program that opens a WebSocket, and the only thing that it asks for there.
    assert {name for name, program in files.items() if "websockets" in program} == {
        "app/binance/stream.py"
    }
    stream = files["app/binance/stream.py"]
    asked_for = [text for text in texts_in(stream) if re.fullmatch(r"\w+(\.\w+)+", text)]
    assert asked_for == ["userDataStream.subscribe.signature"]
    assert len(sends.findall(stream)) == 1


# --- Signing ---


def test_a_classic_key_signs_like_the_example_in_binances_documentation() -> None:
    secret = "NhqPtmdSJYdKjVHjA7PZj4Mge3R5YNiP1e3UZjInClVN65XAbvqqM6A7H5fATj0j"  # pragma: allowlist secret  # noqa: E501
    text = (
        "symbol=LTCBTC&side=BUY&type=LIMIT&timeInForce=GTC&quantity=1&price=0.1"
        "&recvWindow=5000&timestamp=1499827319559"
    )
    signature = "c8db56825ae71d6d79447849e617115f4a920fa2acdcab2b053c4b2838bd6b71"  # pragma: allowlist secret  # noqa: E501
    assert hmac_key(SecretStr("key"), SecretStr(secret)).sign(text) == signature


def test_a_modern_key_signs_what_its_public_half_can_check() -> None:
    private, public = new_ed25519_pair()
    first, middle, last = public.splitlines()
    assert (first, last) == ("-----BEGIN PUBLIC KEY-----", "-----END PUBLIC KEY-----")
    signature = ed25519_key(SecretStr("key"), private).sign("symbol=币安人生USDT")
    VerifyKey(b64decode(middle)[-32:]).verify("symbol=币安人生USDT".encode(), b64decode(signature))
    assert private.get_secret_value() not in public
    assert new_ed25519_pair()[1] != public


@pytest.mark.parametrize("ahead", [timedelta(0), timedelta(hours=-3), timedelta(seconds=9)])
def test_a_signed_request_is_complete_and_uses_binances_clock(ahead: timedelta) -> None:
    line = Line(ahead)
    private, public = new_ed25519_pair()
    line.answers = [httpx2.Response(200, json=[])]
    line.binance(ed25519_key(SecretStr("my-api-key"), private)).get(
        endpoints.TRADES, symbol="币安人生USDT", limit=1000
    )
    request = line.requests[-1]
    assert (request.method, request.url.host) == ("GET", "api.binance.com")
    assert request.headers["x-mbx-apikey"] == "my-api-key"
    query = urlsplit(str(request.url)).query
    signed, _, signature = query.rpartition("&signature=")
    assert signed.isascii()
    VerifyKey(b64decode(public.splitlines()[1])[-32:]).verify(
        signed.encode(), b64decode(unquote(signature))
    )
    params = dict(parse_qsl(signed))
    assert (params["symbol"], params["limit"]) == ("币安人生USDT", "1000")
    assert int(params["timestamp"]) == int((line.now() + ahead).timestamp() * 1000)


def test_a_public_question_carries_no_key(line: Line) -> None:
    line.answers = [httpx2.Response(200, json={})]
    line.binance(KEY).get(endpoints.EXCHANGE_INFO)
    assert "x-mbx-apikey" not in line.requests[0].headers
    assert "signature" not in str(line.requests[0].url)


def test_a_signed_question_needs_a_key(line: Line) -> None:
    with pytest.raises(ValueError, match="needs a key"):
        line.binance().get(endpoints.ACCOUNT)


@pytest.mark.parametrize(
    ("account", "host"), [("demo", "demo-api.binance.com"), ("real", "api.binance.com")]
)
def test_a_key_is_only_ever_sent_to_its_own_place(
    line: Line, account: AccountKind, host: str
) -> None:
    line.answers = [httpx2.Response(200, json={})] * 2
    binance = line.binance(KEY, account)
    binance.get(endpoints.ACCOUNT)
    binance.get(endpoints.EXCHANGE_INFO)
    assert len(line.requests) == 3
    assert {(request.url.scheme, request.url.host) for request in line.requests} == {
        ("https", host)
    }


@pytest.mark.parametrize(
    ("account", "message"),
    [
        (
            "demo",
            "Demo Trading does not accept the key. It may be .* or a key of your real account.",
        ),
        ("real", "Binance does not accept the key. It may be .* or a key of Demo Trading."),
    ],
)
def test_a_refused_key_may_belong_to_the_other_place(
    line: Line, account: AccountKind, message: str
) -> None:
    line.answers = [httpx2.Response(401, json={"code": -2015, "msg": "Invalid API-key."})]
    with pytest.raises(KeyRefused, match=message):
        line.binance(KEY, account).get(endpoints.ACCOUNT)


def test_the_key_is_never_shown_by_accident() -> None:
    key = hmac_key(SecretStr("my-api-key"), SecretStr("my-secret"))
    assert "my-" not in repr(key)
    assert "my-" not in str(key)


def test_a_redirect_is_not_followed(line: Line) -> None:
    line.answers = [httpx2.Response(302, headers={"Location": "https://example.com/"})]
    with pytest.raises(BinanceProblem):
        line.binance(KEY).get(endpoints.ACCOUNT)
    assert {request.url.host for request in line.requests} == {"api.binance.com"}


# --- Reading the answers ---


def test_no_digit_is_lost(line: Line) -> None:
    line.answers = [
        httpx2.Response(200, content=b'{"a": 0.10000000000000000001, "b": 12345678901234567890}')
    ]
    assert line.binance().get(endpoints.EXCHANGE_INFO) == {
        "a": "0.10000000000000000001",
        "b": 12345678901234567890,
    }


def test_text_that_the_database_cannot_store_is_cleaned(line: Line) -> None:
    # Half of an emoji, and the character zero.
    line.answers = [httpx2.Response(200, content=b'{"a\\u0000": ["x\\ud83dy", "\\ud83d\\ude00"]}')]
    assert line.binance().get(endpoints.EXCHANGE_INFO) == {"a": ["x\ufffdy", "\U0001f600"]}


@pytest.mark.parametrize("body", [{"code": "000000"}, {"code": 200, "success": True}, {}, []])
def test_success(line: Line, body: object) -> None:
    line.answers = [httpx2.Response(200, json=body)]
    assert line.binance().get(endpoints.EXCHANGE_INFO) == body


@pytest.mark.parametrize(
    ("status", "body", "kind", "message"),
    [
        (400, {"code": -1121, "msg": "Bad symbol."}, RequestRefused, "Bad symbol. (code -1121)"),
        (200, {"code": -9000, "msg": "No."}, RequestRefused, "No. (code -9000)"),
        (200, {"code": "PAY4001", "message": "No."}, RequestRefused, "No. (code PAY4001)"),
        (200, {"success": False, "msg": "No."}, RequestRefused, "No. (code 200)"),
        (404, {}, RequestRefused, "no reason given (code 404)"),
        (400, {"code": -2008, "msg": "Invalid Api-Key ID."}, KeyRefused, '"Invalid Api-Key ID."'),
        (401, {"code": -2015, "msg": "Invalid IP."}, KeyRefused, '"Invalid IP."'),
        (401, {}, KeyRefused, "Binance does not accept the key"),
        (400, {"code": -1022, "msg": "x"}, KeyRefused, "do not belong together"),
    ],
)  # fmt: skip
def test_a_refusal_is_final(
    line: Line, status: int, body: object, kind: type[BinanceProblem], message: str
) -> None:
    line.answers = [httpx2.Response(status, json=body)]
    with pytest.raises(kind) as problem:
        line.binance(KEY).get(endpoints.EXCHANGE_INFO)
    assert message in str(problem.value)
    assert len(line.requests) == 1


def test_an_answer_that_is_not_json(line: Line) -> None:
    line.answers = [httpx2.Response(200, text="<html>Welcome to our hotel network</html>")]
    with pytest.raises(UnexpectedAnswer, match=r"answer to /api/v3/exchangeInfo cannot be read"):
        line.binance().get(endpoints.EXCHANGE_INFO)


# --- Trouble that passes ---

ERROR_502 = httpx2.Response(502, text="<html>")


@pytest.mark.parametrize(
    "trouble",
    [
        lambda: httpx2.ConnectError("no internet"),
        lambda: httpx2.ReadTimeout("too slow"),
        lambda: httpx2.Response(502, text="<html>"),
        lambda: httpx2.Response(400, json={"code": -1021, "msg": "Timestamp..."}),
        lambda: httpx2.Response(400, json={"code": -1001, "msg": "DISCONNECTED"}),
    ],
)
def test_it_tries_again_and_then_gives_up(
    line: Line, trouble: Callable[[], httpx2.Response | Exception]
) -> None:
    line.answers = [trouble(), trouble(), httpx2.Response(200, json=["fine"])]
    assert line.binance(KEY).get(endpoints.ACCOUNT) == ["fine"]
    # The clocks are compared again before every new try.
    account = endpoints.ACCOUNT.path
    assert line.asked() == ["/api/v3/time", account] * 3

    line.answers = [trouble() for _ in range(5)]
    before = line.moment
    with pytest.raises(Unreachable):
        line.binance(KEY).get(endpoints.ACCOUNT)
    assert line.answers == []
    assert line.moment - before >= sum(RETRY_AFTER)


def test_an_error_says_nothing_about_the_key(line: Line) -> None:
    line.answers = [httpx2.ConnectError("https://api.binance.com/?signature=abc")] * 5
    with pytest.raises(Unreachable) as problem:
        line.binance(KEY).get(endpoints.ACCOUNT)
    assert str(problem.value) == "Binance did not answer (ConnectError)."
    assert problem.value.__suppress_context__


def test_a_place_that_binance_does_not_serve(line: Line) -> None:
    line.answers = [httpx2.Response(451, json={"code": 0, "msg": "Service unavailable"})] * 5
    with pytest.raises(Unreachable, match="does not serve the place"):
        line.binance(KEY).get(endpoints.ACCOUNT)


@pytest.mark.parametrize(
    ("answer", "pause"),
    [
        (httpx2.Response(429, headers={"Retry-After": "90"}), 90),
        # Binance has been seen to say zero.
        (httpx2.Response(429, headers={"Retry-After": "0"}), 60),
        (httpx2.Response(418), 60),
        (httpx2.Response(400, json={"code": -1003, "msg": "Too many requests"}), 60),
    ],
)
def test_it_is_quiet_for_as_long_as_binance_asks(
    line: Line, answer: httpx2.Response, pause: int
) -> None:
    line.answers = [answer, httpx2.Response(200, json=[])]
    line.binance().get(endpoints.EXCHANGE_INFO)
    assert max(line.waited) == pause


@pytest.mark.parametrize(
    ("answer", "minutes"),
    [
        (httpx2.Response(418, headers={"Retry-After": "259200"}), 4320),
        (httpx2.Response(403, text="<html>firewall</html>"), 10),
    ],
)
def test_a_long_ban_is_reported_and_nothing_more_is_sent(
    line: Line, answer: httpx2.Response, minutes: int
) -> None:
    line.answers = [answer]
    binance = line.binance()
    for _ in range(3):
        with pytest.raises(SlowDown, match=f"send nothing for {minutes} minutes"):
            binance.get(endpoints.EXCHANGE_INFO)
    assert len(line.requests) == 1


# --- Pacing ---


def test_both_programs_together_stay_below_the_limits() -> None:
    for name, allowed in BINANCE_ALLOWS.items():
        assert THE_SYNC.steady[name] <= allowed * 0.75
    for_the_engine = THE_ENGINE.steady["trading"] + THE_ENGINE.at_once
    assert THE_SYNC.steady["trading"] + for_the_engine <= BINANCE_ALLOWS["trading"]


def test_requests_are_spread_out_below_the_limits(line: Line) -> None:
    line.answers = [httpx2.Response(200, json=[]) for _ in range(40)]
    binance = line.binance(KEY)
    begin = line.moment
    for _ in range(40):
        binance.get(endpoints.WITHDRAWAL_HISTORY)
    # 135,000 a minute at 18,000 each is one every eight seconds.
    assert line.moment - begin == pytest.approx(39 * 8)


def test_the_kinds_of_limits_do_not_wait_for_each_other(line: Line) -> None:
    for _ in range(3):
        line.pacer.wait_for_turn("wallet", 6_000)
    line.waited.clear()
    line.pacer.wait_for_turn("trading", 20)
    assert line.waited == [0]


def test_it_steps_back_when_binance_says_that_little_is_left(line: Line) -> None:
    def used(weight: int) -> httpx2.Response:
        return httpx2.Response(200, json=[], headers={"x-mbx-used-weight-1m": str(weight)})

    line.answers = [used(4_000), used(5_000), used(100)]
    binance = line.binance()
    waits = []
    for _ in range(3):
        line.waited.clear()
        binance.get(endpoints.EXCHANGE_INFO)
        waits.append(sum(line.waited))
    assert waits[0] == 0
    assert waits[1] < 1
    # Another program at this address used most of this minute.
    assert waits[2] == pytest.approx(60, abs=1)


def test_the_engine_may_ask_several_things_at_once_but_not_more_than_its_share(line: Line) -> None:
    pacer = Pacer(lambda: line.moment, line.wait, THE_ENGINE)
    begin = line.moment
    for _ in range(11):
        pacer.wait_for_turn("trading", 100)
    assert line.moment == begin
    used = 1_100
    while line.moment - begin < 60:
        pacer.wait_for_turn("trading", 100)
        used += 100
    assert used <= 3_100
    # After a quiet minute there is room again.
    line.moment += 60
    line.waited.clear()
    pacer.wait_for_turn("trading", 1_000)
    assert line.waited == [0]


def test_an_order_never_waits_for_its_turn(line: Line) -> None:
    pacer = Pacer(lambda: line.moment, line.wait, THE_ENGINE)
    for _ in range(50):
        pacer.now_or_never("trading", 100)
    assert line.waited == []
    # What it used still counts for the others.
    pacer.wait_for_turn("trading", 1)
    assert line.waited[-1] > 60
    pacer.pause(30)
    with pytest.raises(SlowDown):
        pacer.now_or_never("trading", 1)


def test_the_sync_steps_back_before_the_engine_does(line: Line) -> None:
    sync = Pacer(lambda: line.moment, line.wait, THE_SYNC)
    engine = Pacer(lambda: line.moment, line.wait, THE_ENGINE)
    for pacer in (sync, engine):
        pacer.heard("trading", 5_000)
        pacer.wait_for_turn("trading", 1)
    assert line.waited == [60, 0]
    engine.heard("trading", 5_900)
    engine.wait_for_turn("trading", 1)
    assert line.waited[-1] == pytest.approx(60, abs=0.1)
