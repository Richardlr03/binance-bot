"""From a history on the stand-in for Binance to saved figures, and when that happens again."""

from datetime import timedelta
from decimal import Decimal
from typing import Any

import httpx2
import pytest
from sqlalchemy import select, text

from app.portfolio import figures, ledger
from app.portfolio.compare import compare
from app.portfolio.ledger import ByHand
from app.portfolio.models import (
    ExchangeAccount,
    FigureGap,
    Figures,
    LedgerEntry,
    Lot,
    LotDisposal,
    PortfolioSnapshot,
    Price,
    Transaction,
)
from app.portfolio.prices import load_current, load_past
from app.portfolio.profit import Results, work_out
from app.portfolio.worker import MISTAKE_IN_FIGURES
from conftest import Only
from owner import Clock, Owner
from stand_in import Customer, StandIn, live_a_little, live_wildly, move_prices

D = Decimal
DAY = timedelta(days=1)
RESULTS = ("lots", "lot_disposals", "portfolio_snapshots", "snapshot_assets", "figure_gaps")


@pytest.fixture
def trader(owner: Owner, stand_in: StandIn, clock: Clock, only: Only) -> Customer:
    """Bought 0.1 BTC for 5000 three days ago, and sold half of it for 3000 yesterday."""
    only("deposits", "trades")
    btc, now = stand_in.add_pair("BTC", "USDT"), clock.now
    stand_in.set_prices(btc, {now - 9 * DAY: "50000", now - DAY: "60000", now: "64000"})
    me = owner.open_account(1)
    me.deposit("USDT", "10000", now - 3 * DAY)
    me.trade(btc, "BUY", "0.1", "50000", now - 3 * DAY, fee=("5", "USDT"))
    me.trade(btc, "SELL", "0.05", "60000", now - DAY, fee=("3", "USDT"))
    return me


def rows(owner: Owner, *tables: str, version: bool = False) -> dict[str, list[Any]]:
    """Also which change of the database wrote each row, so that a needless one is noticed."""
    column = "xmin::text, " if version else ""
    with owner.database() as db:
        return {
            table: sorted(
                tuple(row)
                for row in db.execute(text(f"SELECT {column}{table}::text FROM {table}"))  # noqa: S608
            )
            for table in tables or RESULTS
        }


def by_hand(owner: Owner, coin: str, amount: str, ago: timedelta) -> int:
    """What the web API does with an entry that you add yourself."""
    with owner.database.begin() as db:
        account_id = db.scalars(select(ExchangeAccount.id)).one()
        entry = ByHand("deposit", owner.clock.now - ago, received=(coin, D(amount)))
        number = ledger.add_by_hand(db, account_id, entry)
        compare(db, account_id, owner.clock.now)
        return number


# --- What is worked out ---


def test_everything_that_can_happen_balances_for_every_day(
    owner: Owner, stand_in: StandIn, clock: Clock, short_history: None
) -> None:
    me = owner.open_account(1)
    live_a_little(me, stand_in, clock.now)
    for coin in ("EUR", "NEW"):
        stand_in.add_pair(coin, "USDT")
    move_prices(stand_in, clock.now)
    run = owner.connect(me)
    assert run.status == "finished"
    state = owner.figures()
    assert state.error is None
    assert state.done == state.wanted

    owner.assert_figures_balance(me)
    days = owner.days()
    assert (days[0].day, days[-1].day) == ((clock.now - 120 * DAY).date(), clock.now.date())
    last = days[-1]
    assert last.realised != 0
    # All of these happened, and nothing else ever counts as trading.
    assert min(last.rewards, last.withdrawal_fees, last.trading_fees, last.taken_out) > 0
    # Five orders and one convert.
    assert last.trades == 6
    with owner.database() as db:
        without_value = db.scalars(
            select(LedgerEntry.asset).where(
                LedgerEntry.usdt_value.is_(None), LedgerEntry.role != "moved"
            )
        ).all()
        # Binance stopped trading OLD a month ago. Its last price counts for one more day.
        (gap,) = db.scalars(select(FigureGap))
        stopped = clock.now - 30 * DAY
        assert (gap.kind, gap.asset, gap.from_day, gap.to_day) == (
            "no price",
            "OLD",
            (stopped + DAY).date(),
            clock.now.date(),
        )
        assert [day.day for day in days if day.complete] == [
            day.day for day in days if day.day <= stopped.date()
        ]
        assert {*db.scalars(select(LotDisposal.kind))} == {
            "sale",
            "fee",
            "withdrawal",
            "withdrawal fee",
        }
    # AUD has no price here. It paid for coins outside Binance, so their price decided.
    assert without_value == []


def test_a_small_history_in_numbers(owner: Owner, trader: Customer, clock: Clock) -> None:
    owner.connect(trader)
    state = owner.figures()
    assert state.as_of == owner.stand_in.now()
    assert state.worked_out_at == clock.now
    first, second, third, today = owner.days()

    # Until yesterday, 0.1 BTC was worth 5000 again, and only the fee of 5 was lost.
    assert (first.value, first.unrealised, first.trading_fees) == (D(9995), D(-5), D(5))
    assert second.value == 9995
    # 3000 - 3 for half of what had cost 5005. The other half is worth 3000.
    assert (third.realised, third.unrealised) == (D("494.5"), D("497.5"))
    assert third.value == 10992
    # Today BTC is at 64000.
    assert (today.realised, today.unrealised, today.trading_fees) == (D("494.5"), D("697.5"), D(8))
    assert (today.put_in, today.taken_out, today.trades) == (D(10000), D(0), 2)
    assert today.growth_index == D("1.1192")
    held = owner.assets()["BTC"]
    assert (held.quantity, held.price, held.value, held.cost) == (
        D("0.05"),
        D(64000),
        D(3200),
        D("2502.5"),
    )
    with owner.database() as db:
        (lot,) = db.scalars(select(Lot))
        (disposal,) = db.scalars(select(LotDisposal))
        entries = {
            (entry.asset, entry.role): (entry.usdt_value, entry.price_source)
            for entry in db.scalars(select(LedgerEntry).order_by(LedgerEntry.id))
        }
        orders = db.scalars(select(Transaction.order_id).order_by(Transaction.id)).all()
    assert (lot.quantity, lot.cost_usdt, lot.remaining) == (D("0.1"), D(5005), D("0.05"))
    assert (disposal.kind, disposal.symbol, disposal.lot_number) == ("sale", "BTCUSDT", lot.number)
    assert (disposal.proceeds_usdt, disposal.fee_usdt) == (D(3000), D(3))
    assert (disposal.cost_usdt, disposal.realised_pnl) == (D("2502.5"), D("494.5"))
    assert disposal.held_seconds == 2 * 86400
    assert entries["BTC", "given"] == (D(-3000), "trade")
    assert entries["USDT", "fee"] == (D(-3), "usdt")
    assert disposal.order_id in orders


def test_a_coin_that_nobody_prices(owner: Owner, trader: Customer, clock: Clock) -> None:
    trader.deposit("JUNK", "1000", clock.now - DAY)
    owner.connect(trader)
    owner.figures()
    owner.assert_figures_balance(trader)
    yesterday = (clock.now - DAY).date()
    with owner.database() as db:
        found = db.scalars(select(FigureGap).order_by(FigureGap.kind)).all()
        assert [(gap.kind, gap.asset, gap.from_day, gap.to_day) for gap in found] == [
            ("no price", "JUNK", yesterday, clock.now.date()),
            ("no value", "JUNK", yesterday, None),
        ]
    assert [day.complete for day in owner.days()] == [True, True, False, False]
    junk = owner.assets()["JUNK"]
    assert junk.price is None
    assert junk.value == 0


def test_what_happened_after_the_last_look_waits_for_the_next_one(
    owner: Owner, stand_in: StandIn, clock: Clock, trader: Customer
) -> None:
    """The balances do not include it yet, so the figures do not either."""
    owner.connect(trader)
    with owner.database.begin() as db:
        account = db.scalars(select(ExchangeAccount)).one()
        # As if the balances were read just before the sale.
        account.updated_at = clock.now - DAY - timedelta(minutes=1)
        compare(db, account.id, clock.now)
    owner.figures()
    assert (owner.days()[-1].day, owner.days()[-1].trades) == ((clock.now - DAY).date(), 1)


def test_the_histories_of_two_accounts_never_mix(
    owner: Owner, trader: Customer, clock: Clock, stand_in: StandIn
) -> None:
    owner.connect(trader)
    owner.figures()
    before = rows(owner, version=True)
    owner.disconnect()

    other = owner.open_account(2)
    other.deposit("USDT", "70", clock.now - 5 * DAY)
    owner.connect(other)
    owner.figures()
    with owner.database() as db:
        numbers = db.scalars(select(ExchangeAccount.id).order_by(ExchangeAccount.id)).all()
        values = db.execute(
            select(PortfolioSnapshot.account_id, PortfolioSnapshot.value).where(
                PortfolioSnapshot.day == clock.now.date()
            )
        ).all()
    assert {number: value for number, value in values} == {numbers[0]: 11192, numbers[1]: 70}
    after = rows(owner, version=True)
    assert all(set(before[table]) <= set(after[table]) for table in RESULTS)


# --- When it happens again ---


def test_doing_it_again_writes_nothing(
    owner: Owner, trader: Customer, stand_in: StandIn, clock: Clock
) -> None:
    owner.connect(trader)
    first = owner.figures()
    saved = rows(owner, *RESULTS, "ledger_entries", "prices", version=True)
    asked = len(stand_in.asked)
    # Nothing has changed, so nothing is asked for.
    owner.figures()
    assert len(stand_in.asked) == asked

    # A sync a minute later finds nothing new, so only the time is different.
    owner.sync(minutes=1)
    again = owner.figures()
    assert again.wanted == first.wanted + 1
    assert again.as_of is not None
    assert first.as_of is not None
    assert again.as_of > first.as_of
    assert rows(owner, *RESULTS, "ledger_entries", "prices", version=True) == saved


def test_only_new_prices_are_asked_for(
    owner: Owner, trader: Customer, stand_in: StandIn, clock: Clock
) -> None:
    owner.connect(trader)
    owner.figures()

    def candles_after(count: int) -> list[dict[str, str]]:
        return [params for path, params in stand_in.asked[count:] if path == "/api/v3/klines"]

    # The end of three days, in one request.
    assert [params["limit"] for params in candles_after(0)] == ["3"]
    asked = len(stand_in.asked)
    owner.sync(days=1)
    owner.figures()
    assert [params["limit"] for params in candles_after(asked)] == ["1"]
    assert [day.value for day in owner.days()][-2:] == [11192, 11192]


def test_an_entry_by_hand_counts_and_can_be_taken_back(
    owner: Owner, trader: Customer, clock: Clock
) -> None:
    owner.connect(trader)
    owner.figures()
    before = rows(owner)
    number = by_hand(owner, "BTC", "0.01", 5 * DAY)
    # The old figures stay until the new ones are there.
    assert rows(owner) == before
    owner.figures()
    days = owner.days()
    assert days[0].day == (clock.now - 5 * DAY).date()
    assert days[0].value == 500
    # Binance does not know about it, so as of now it is gone again. That is no loss from trading:
    # the oldest coins are now those that you added, so other ones were sold.
    assert owner.differences()["BTC"].difference == D("-0.01")
    owner.assert_figures_balance(trader)

    with owner.database.begin() as db:
        account_id = db.scalars(select(ExchangeAccount.id)).one()
        assert ledger.remove_by_hand(db, account_id, number)
        compare(db, account_id, clock.now)
    owner.figures()
    assert rows(owner) == before


def test_a_rebuild_leads_to_the_same_figures(owner: Owner, trader: Customer) -> None:
    owner.connect(trader)
    owner.figures()

    def without_numbers() -> object:
        with owner.database() as db:
            lots = [(lot.asset, lot.cost_usdt, lot.remaining) for lot in db.scalars(select(Lot))]
            values = db.scalars(select(LedgerEntry.usdt_value).order_by(LedgerEntry.id)).all()
        return lots, values, rows(owner, "portfolio_snapshots", "snapshot_assets")

    before = without_numbers()
    with owner.database.begin() as db:
        ledger.rebuild(db, db.scalars(select(ExchangeAccount.id)).one())
    with owner.database() as db:
        assert set(db.scalars(select(LedgerEntry.usdt_value))) == {None}
    owner.figures()
    assert without_numbers() == before


def test_a_change_in_the_middle_is_not_overwritten(
    owner: Owner, trader: Customer, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner.connect(trader)
    numbers: list[int] = []

    def slowly(*arguments: Any) -> Results:
        results = work_out(*arguments)
        if not numbers:
            numbers.append(by_hand(owner, "USDT", "7", 2 * DAY))
        return results

    monkeypatch.setattr("app.portfolio.refresh.work_out", slowly)
    # The first attempt does not know about the new entry, so it is not saved.
    state = owner.figures()
    assert (state.wanted, state.done) == (2, 0)
    assert owner.days() == []
    state = owner.figures()
    assert (state.wanted, state.done) == (2, 2)
    assert owner.days()[1].value == 9995 + 7


def test_starting_again_removes_the_old_figures_at_once(owner: Owner, trader: Customer) -> None:
    owner.connect(trader)
    owner.figures()
    with owner.database.begin() as db:
        ledger.end_demo(db, db.scalars(select(ExchangeAccount.id)).one())
    assert rows(owner) == {table: [] for table in RESULTS}
    state = owner.figures()
    assert (state.done, state.as_of, state.error) == (state.wanted, None, None)
    assert rows(owner) == {table: [] for table in RESULTS}


def test_after_disconnecting_the_figures_stay_as_they_were(
    owner: Owner, trader: Customer, stand_in: StandIn, clock: Clock
) -> None:
    stand_in.set_prices(stand_in.add_pair("USDT", "TRY"), {clock.now - 30 * DAY: "40"})
    owner.connect(trader)
    owner.figures()
    before = rows(owner, "portfolio_snapshots", "snapshot_assets")
    owner.disconnect()
    later = clock.advance(days=20)
    course = {41: "50000", 21: "60000", 20: "64000", 0: "1"}
    stand_in.set_prices(
        ("BTC", "USDT"), {later - ago * DAY: price for ago, price in course.items()}
    )
    # An entry by hand still counts. It is worked out with the prices of the last sync, not with
    # those of now.
    number = by_hand(owner, "USDT", "0.5", 21 * DAY)
    owner.figures()
    assert owner.days()[-1].day == (later - 20 * DAY).date()
    assert owner.assets()["BTC"].price == 60000
    with owner.database.begin() as db:
        # Everything is measured in USDT, so nobody has to ask what that is worth.
        assert {asset for asset, _ in load_past(db, "real")} == {"BTC"}
        account_id = db.scalars(select(ExchangeAccount.id)).one()
        ledger.remove_by_hand(db, account_id, number)
        compare(db, account_id, clock.now)
    owner.figures()
    assert len(before["portfolio_snapshots"]) == len(owner.days())


# --- When something goes wrong ---


def test_binance_cannot_be_reached(
    owner: Owner, trader: Customer, stand_in: StandIn, clock: Clock
) -> None:
    owner.connect(trader)
    owner.figures()
    before = rows(owner)
    owner.sync(days=1)

    def interfere(path: str, _: dict[str, str]) -> httpx2.Response | None:
        return httpx2.Response(503) if path == "/api/v3/klines" else None

    stand_in.interfere = interfere
    state = owner.figures()
    assert state.error == "Binance has a problem on its side (error 503)."
    # The old figures stay until there are new ones.
    assert rows(owner) == before
    asked = len(stand_in.asked)
    stand_in.interfere = lambda *_: None
    assert owner.figures().error is not None
    assert len(stand_in.asked) == asked
    clock.advance(minutes=1)
    state = owner.figures()
    assert (state.error, state.done) == (None, state.wanted)
    assert len(owner.days()) == 5


def test_a_mistake_of_this_app_is_shown(
    owner: Owner, trader: Customer, monkeypatch: pytest.MonkeyPatch, clock: Clock
) -> None:
    owner.connect(trader)

    def broken(*_: Any) -> None:
        raise ZeroDivisionError

    with monkeypatch.context() as patch:
        patch.setattr("app.portfolio.refresh.work_out", broken)
        state = owner.figures()
        assert (state.error, state.done) == (MISTAKE_IN_FIGURES, 0)
    clock.advance(minutes=9)
    assert owner.figures().done == 0
    clock.advance(minutes=2)
    state = owner.figures()
    assert (state.error, state.done) == (None, state.wanted)


def test_a_sync_goes_before_old_prices(
    owner: Owner, trader: Customer, stand_in: StandIn, clock: Clock, database: Any
) -> None:
    eth, now = stand_in.add_pair("ETH", "USDT"), clock.now
    stand_in.set_prices(eth, {now - 9 * DAY: "3000"})
    trader.deposit("ETH", "1", now - 2 * DAY)
    owner.connect(trader)
    progress: list[tuple[int, int | None]] = []

    def interfere(path: str, params: dict[str, str]) -> None:
        if path != "/api/v3/klines":
            return
        with owner.database() as db:
            state = db.scalars(select(Figures)).one()
            progress.append((state.prices_done, state.prices_total))
        if len(progress) == 2:
            owner.ask_for_sync()

    stand_in.interfere = interfere
    state = owner.figures()
    # The end of three days for BTC and of two for ETH. Then a sync was asked for, so the price of
    # ETH when it came in has to wait.
    assert progress == [(0, 6), (3, 6)]
    assert (state.done, state.error) == (0, None)
    assert owner.count(Price) == 5
    owner.work()
    assert owner.figures().done == state.wanted + 1
    # What was read before was saved.
    assert progress[2:] == [(0, 1)]


def test_prices_that_can_still_change_are_not_kept(
    owner: Owner, trader: Customer, stand_in: StandIn, clock: Clock
) -> None:
    new = stand_in.add_pair("NEW", "USDT")
    trader.deposit("NEW", "10", clock.now - 5 * DAY)
    owner.connect(trader)
    owner.figures()
    assert not owner.days()[-1].complete
    # Two days later the coin can be traded. That is soon enough for its first price to count.
    clock.advance(days=2)
    stand_in.set_prices(new, {clock.now - timedelta(hours=1): "3"})
    owner.sync()
    owner.figures()
    assert owner.days()[0].value == 30
    assert owner.days()[-1].complete


def test_a_coin_that_stays_without_a_price_is_not_asked_for_again(
    owner: Owner, trader: Customer, stand_in: StandIn, clock: Clock
) -> None:
    stand_in.add_pair("DEAD", "USDT", "BREAK")
    trader.deposit("DEAD", "10", clock.now - 20 * DAY)
    owner.connect(trader)
    owner.figures()
    with owner.database() as db:
        without = db.scalars(select(Price.at).where(Price.usdt.is_(None)).order_by(Price.at)).all()
    assert without[0] == (clock.now - 20 * DAY)
    assert without[-1] < clock.now - 8 * DAY


# --- Prices of now ---


def test_prices_of_now(
    owner: Owner, trader: Customer, stand_in: StandIn, clock: Clock, caplog: Any
) -> None:
    def current() -> dict[str, Decimal | None]:
        with owner.database() as db:
            return {asset: price.usdt for asset, price in load_current(db, "real").items()}

    # Nothing to do before there is an account.
    owner.worker.refresh_prices()
    assert stand_in.asked == []
    owner.connect(trader)
    owner.worker.refresh_prices()
    assert current() == {"BTC": 64000}
    stand_in.set_prices(("BTC", "USDT"), {clock.now - DAY: "64000", clock.now: "65000"})
    stand_in.interfere = lambda *_: httpx2.Response(503)
    owner.worker.refresh_prices()
    assert "The current prices could not be read. Binance has a problem" in caplog.text
    assert current() == {"BTC": 64000}
    stand_in.interfere = lambda *_: None
    owner.worker.refresh_prices()
    assert current() == {"BTC": 65000}
    # The figures of the past do not move with them.
    owner.figures()
    owner.disconnect()
    asked = len(stand_in.asked)
    owner.worker.refresh_prices()
    assert len(stand_in.asked) == asked


# --- Random histories ---


@pytest.mark.parametrize("seed", range(4))
def test_random_histories(
    owner: Owner, stand_in: StandIn, clock: Clock, only: Only, seed: int
) -> None:
    """The stand-in keeps its own books. Whatever happens, the figures must arrive at the same."""
    only("deposits", "withdrawals", "converts", "trades", "rewards")
    me = owner.open_account(1)
    lost = live_wildly(me, stand_in, clock.now, seed)
    assert owner.connect(me).status == "finished"
    assert owner.figures().error is None
    owner.assert_figures_balance(me)
    assert lost > 0


# --- Loading and saving ---


def test_unknown_accounts_have_no_figures(owner: Owner) -> None:
    with owner.database() as db:
        assert figures.load_history(db, 5) is None
    owner.worker.work_out_figures()
    assert owner.count(Figures) == 0
