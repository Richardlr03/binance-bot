"""What coins were worth at a moment, and what they are worth now."""

from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx2
import pytest

from app.binance.client import Binance
from app.binance.errors import RequestRefused, UnexpectedAnswer
from app.binance.limits import Pacer
from app.core.db import Database
from app.portfolio import prices
from app.portfolio.price_reader import PriceReader, batches
from app.portfolio.prices import Leg, Markets, PastPrice, PriceBook
from owner import Clock
from stand_in import StandIn

D = Decimal


def on(day: int, time: str = "00:00") -> datetime:
    hour, minute = time.split(":")
    return datetime(2026, 2, day, int(hour), int(minute), tzinfo=UTC)


@pytest.fixture
def clock() -> Clock:
    return Clock(on(28, "12:00"))


@pytest.fixture
def reader(stand_in: StandIn, clock: Clock) -> Callable[[], PriceReader]:
    """Knows the pairs that the stand-in has at that moment."""

    def reader() -> PriceReader:
        pacer = Pacer(lambda: 0, lambda _: None)
        binance = Binance("real", stand_in.http, pacer, lambda: clock.now)
        pairs = {symbol: (base, quote) for symbol, (base, quote, _) in stand_in.pairs.items()}
        return PriceReader(binance, Markets(pairs))

    return reader


type NewReader = Callable[[], PriceReader]


def values(found: dict[datetime, PastPrice | None]) -> list[str | None]:
    return [f"{price.usdt.normalize():f}" if price else None for _, price in sorted(found.items())]


def candle_requests(stand_in: StandIn) -> list[tuple[str, str]]:
    return [
        (params["symbol"], params["interval"])
        for path, params in stand_in.asked
        if path == "/api/v3/klines"
    ]


# --- Ways from a coin to USDT ---


def test_the_most_direct_way_comes_first() -> None:
    markets = Markets(
        {
            "SOLBTC": ("SOL", "BTC"),
            "SOLUSDC": ("SOL", "USDC"),
            "SOLUSDT": ("SOL", "USDT"),
            "SOLXYZ": ("SOL", "XYZ"),
            "BTCUSDT": ("BTC", "USDT"),
            "USDCUSDT": ("USDC", "USDT"),
            "USDTTRY": ("USDT", "TRY"),
            "XYZTRY": ("XYZ", "TRY"),
            "ABCEUR": ("ABC", "EUR"),
        }
    )
    assert markets.routes("SOL") == [
        (Leg("SOLUSDT"),),
        (Leg("SOLUSDC"), Leg("USDCUSDT")),
        (Leg("SOLBTC"), Leg("BTCUSDT")),
    ]
    assert markets.routes("TRY") == [(Leg("USDTTRY", is_inverted=True),)]
    assert markets.routes("XYZ") == [(Leg("XYZTRY"), Leg("USDTTRY", is_inverted=True))]
    # There is no way from EUR to USDT here.
    assert markets.routes("ABC") == []
    assert markets.routes("NEVER") == []


# --- Prices of the past ---


def test_the_last_price_before_a_minute(stand_in: StandIn, reader: NewReader) -> None:
    btc = stand_in.add_pair("BTC", "USDT")
    stand_in.set_prices(
        btc, {on(1): "50000", on(3, "10:15"): "51000", on(3, "10:16"): "52000", on(4): "60000"}
    )
    found = reader().past(
        "BTC", [on(3), on(3, "10:15"), on(3, "10:16"), on(3, "10:17"), on(4), on(5)]
    )
    # What changes at 10:15 can only be seen in the minute after it, and what changes at midnight
    # only at the end of the next day.
    assert values(found) == ["50000", "50000", "51000", "52000", "52000", "60000"]
    assert {price.pairs for price in found.values() if price} == {"BTCUSDT"}
    assert candle_requests(stand_in) == [("BTCUSDT", "1d"), ("BTCUSDT", "1m")]


def test_as_few_requests_as_possible(stand_in: StandIn, reader: NewReader) -> None:
    btc = stand_in.add_pair("BTC", "USDT")
    long_ago = datetime(2020, 1, 1, tzinfo=UTC)
    days = [long_ago + timedelta(days=number) for number in range(1, 2001)]
    stand_in.set_prices(btc, {day: str(number + 1) for number, day in enumerate(days)})
    found = reader().past("BTC", days[1:])
    assert values(found) == [str(number) for number in range(1, 2000)]
    assert len(candle_requests(stand_in)) == 2

    first = on(1, "00:01")
    minutes = [first, first + timedelta(minutes=999), first + timedelta(minutes=1000)]
    assert list(batches([*minutes, on(2)])) == [[on(2)], minutes[:2], minutes[2:]]


def test_a_pair_that_stopped_trading(stand_in: StandIn, reader: NewReader) -> None:
    old = stand_in.add_pair("OLD", "USDT", "BREAK")
    stand_in.set_prices(old, {on(1): "3"}, ends_at=on(10, "03:00"))
    found = reader().past("OLD", [on(10), on(10, "02:30"), on(10, "20:00"), on(11), on(12)])
    # The last price counts for one more day.
    assert values(found) == ["3", "3", "3", "3", None]


def test_the_next_way_when_a_pair_has_no_price(stand_in: StandIn, reader: NewReader) -> None:
    direct, through_btc = stand_in.add_pair("SOL", "USDT"), stand_in.add_pair("SOL", "BTC")
    btc = stand_in.add_pair("BTC", "USDT")
    stand_in.set_prices(btc, {on(1): "50000", on(4): "60000"})
    stand_in.set_prices(through_btc, {on(2): "0.002"})
    stand_in.set_prices(direct, {on(5): "130"})
    found = reader().past("SOL", [on(3), on(4), on(5), on(6)])
    assert values(found) == ["100", "100", "120", "130"]
    assert [price.pairs for price in found.values() if price] == [
        "SOLBTC, BTCUSDT",
        "SOLBTC, BTCUSDT",
        "SOLBTC, BTCUSDT",
        "SOLUSDT",
    ]


def test_money_that_is_priced_the_other_way_round(stand_in: StandIn, reader: NewReader) -> None:
    lira, tether = stand_in.add_pair("USDT", "TRY"), stand_in.add_pair("XYZ", "TRY")
    stand_in.set_prices(lira, {on(1): "30"})
    stand_in.set_prices(tether, {on(1): "60"})
    assert values(reader().past("TRY", [on(3)])) == ["0.033333333333333333"]
    # Rounded only at the end.
    assert values(reader().past("XYZ", [on(3)])) == ["2"]


def test_a_coin_that_came_before_it_was_traded(stand_in: StandIn, reader: NewReader) -> None:
    new, through_bnb = stand_in.add_pair("NEW", "USDT"), stand_in.add_pair("NEW", "BNB")
    begins_at = on(10, "08:00")
    # The very first price is often far off. The price after one minute counts.
    stand_in.set_prices(new, {begins_at: "0.01", begins_at + timedelta(seconds=30): "2"})
    stand_in.set_prices(("BNB", "USDT"), {on(1): "600"})
    stand_in.set_prices(through_bnb, {on(9): "0.005"})
    moments = [on(3, "08:00"), on(3, "09:30"), on(9), on(9, "00:01"), on(10)]
    found = reader().past("NEW", moments)
    # Until the pair with BNB opened, the first price in USDT counts.
    assert values(found) == ["2", "2", "2", "3", "3"]
    # After more than seven days it does not, and then neither does the first one in BNB.
    found = reader().past("NEW", [on(1, "12:00"), on(3, "07:59")])
    assert values(found) == [None, "3"]


def test_a_new_coin_that_is_only_priced_in_another_one(
    stand_in: StandIn, reader: NewReader
) -> None:
    new = stand_in.add_pair("NEW", "BNB")
    stand_in.set_prices(new, {on(5, "10:00"): "0.01"})
    stand_in.set_prices(("BNB", "USDT"), {on(1): "500", on(5): "600"})
    found = reader().past("NEW", [on(4, "11:00"), on(5)])
    assert values(found) == ["6", "6"]


def test_a_pair_that_binance_removed(stand_in: StandIn, reader: NewReader) -> None:
    gone = stand_in.add_pair("OLD", "USDT")
    stand_in.set_prices(gone, {on(1): "3"})
    knows_it = reader()
    del stand_in.pairs["OLDUSDT"]
    assert knows_it.past("OLD", [on(5)]) == {on(5): None}


def test_a_refusal_is_not_taken_for_a_missing_price(stand_in: StandIn, reader: NewReader) -> None:
    btc = stand_in.add_pair("BTC", "USDT")
    stand_in.set_prices(btc, {on(1): "50000"})
    refusal = httpx2.Response(400, json={"code": -1100, "msg": "Illegal characters."})
    stand_in.interfere = lambda path, _: refusal if path == "/api/v3/klines" else None
    with pytest.raises(RequestRefused, match="Illegal characters"):
        reader().past("BTC", [on(5)])


@pytest.mark.parametrize(
    "rows", [[[1]], [["x", "1", "1", "1", "1", "1", 5]], [[1, "1", "1", "1", "0", "1", 5]], [None]]
)
def test_prices_that_cannot_be_read(
    stand_in: StandIn, reader: NewReader, rows: list[object]
) -> None:
    stand_in.add_pair("BTC", "USDT")
    stand_in.interfere = lambda path, _: (
        httpx2.Response(200, json=rows) if path == "/api/v3/klines" else None
    )
    with pytest.raises(UnexpectedAnswer, match="The prices of BTCUSDT cannot be read"):
        reader().past("BTC", [on(5)])


# --- Prices of now ---


def test_what_coins_are_worth_now(stand_in: StandIn, reader: NewReader) -> None:
    prices_now = {"BTCUSDT": "97000.12", "SOLBTC": "0.002", "USDTTRY": "40", "BNBUSDT": "600"}
    pairs = ("BTC", "USDT"), ("SOL", "BTC"), ("USDT", "TRY"), ("NEW", "USDT"), ("USDT", "BRL")
    for base, quote in pairs:
        stand_in.add_pair(base, quote)
    for symbol, price in prices_now.items():
        base, quote, _ = stand_in.pairs[symbol]
        stand_in.set_prices((base, quote), {on(1): price})
    found = reader().current(["BTC", "SOL", "TRY", "USDT", "NEW", "BRL", "NEVER"])
    assert found == {
        "BTC": D("97000.12"),
        "SOL": D("194.00024"),
        "TRY": D("0.025"),
        # Two pairs that are not traded yet, and a coin without any.
        "NEW": None,
        "BRL": None,
        "NEVER": None,
    }
    (asked,) = stand_in.asked
    assert asked == (
        "/api/v3/ticker/price",
        {"symbols": '["BTCUSDT","NEWUSDT","SOLBTC","USDTBRL","USDTTRY"]'},
    )


def test_a_pair_that_was_removed_a_moment_ago(stand_in: StandIn, reader: NewReader) -> None:
    for coin in ("BTC", "OLD"):
        stand_in.set_prices(stand_in.add_pair(coin, "USDT"), {on(1): "5"})
    knows_both = reader()
    del stand_in.pairs["OLDUSDT"]
    assert knows_both.current(["BTC", "OLD"]) == {"BTC": 5, "OLD": None}
    assert len(stand_in.asked) == 2


def test_many_coins_at_once(stand_in: StandIn, reader: NewReader) -> None:
    coins = [f"C{number}" for number in range(101)]
    for coin in coins:
        stand_in.set_prices(stand_in.add_pair(coin, "USDT"), {on(1): "5"})
    assert reader().current(coins) == dict.fromkeys(coins, D(5))
    assert stand_in.asked == [("/api/v3/ticker/price", {})]


def test_nothing_to_ask_for(stand_in: StandIn, reader: NewReader) -> None:
    assert reader().current(["USDT", "NEVER"]) == {"NEVER": None}
    assert reader().past("NEVER", [on(1)]) == {on(1): None}
    assert stand_in.asked == []


# --- Prices that are known already ---


def test_an_unknown_price_is_noted() -> None:
    markets = Markets({"BTCUSDT": ("BTC", "USDT")})
    book = PriceBook(markets, {("BTC", on(1)): D(50000), ("BTC", on(2)): None})
    assert book("BTC", on(1)) == 50000
    assert book("BTC", on(1) + timedelta(seconds=59)) == 50000
    assert book("BTC", on(2)) is None
    # Nobody can say what a coin without any pair is worth, so there is nothing to ask for.
    assert book("NEVER", on(1)) is None
    assert book.unknown == set()
    assert book("BTC", on(3) + timedelta(seconds=30)) == 1
    assert book.unknown == {("BTC", on(3))}
    book.learn("BTC", {on(3): PastPrice(D(51000), "BTCUSDT")})
    assert book("BTC", on(3)) == 51000
    assert book.unknown == set()


def test_prices_are_saved_once(database: Database) -> None:
    found = {on(1): PastPrice(D("50000.12345678"), "BTCUSDT"), on(2): None}
    with database.begin() as db:
        prices.save_past(db, "demo", "BTC", found)
        prices.save_past(db, "demo", "BTC", found | {on(1): PastPrice(D(1), "BTCUSDT")})
        prices.save_past(db, "demo", "BTC", {})
        prices.save_past(db, "real", "BTC", {on(1): PastPrice(D(3), "BTCEUR, EURUSDT")})
    with database() as db:
        assert prices.load_past(db, "demo") == {
            ("BTC", on(1)): D("50000.12345678"),
            ("BTC", on(2)): None,
        }
        assert prices.load_past(db, "real") == {("BTC", on(1)): 3}


def test_only_the_newest_prices_of_now_are_kept(database: Database) -> None:
    def saved(*assets: str, at: datetime) -> None:
        with database.begin() as db:
            prices.save_current(db, "real", dict.fromkeys(assets, D(at.day)), at)

    def known(kind: Iterable[str] = ("real",)) -> dict[str, tuple[Decimal | None, datetime]]:
        with database() as db:
            rows = prices.load_current(db, "real")
            return {asset: (row.usdt, row.at) for asset, row in rows.items()}

    saved("BTC", "SOL", at=on(1))
    with database.begin() as db:
        prices.save_current(db, "demo", {"BTC": D(9)}, on(1))
    saved("BTC", "ETH", at=on(2))
    assert known() == {"BTC": (D(2), on(2)), "ETH": (D(2), on(2))}
    saved(at=on(3))
    assert known() == {}
    with database() as db:
        assert prices.load_current(db, "demo")["BTC"].usdt == 9
