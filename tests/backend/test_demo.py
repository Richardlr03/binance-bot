"""Demo Trading: a history that begins with coins from nowhere, and after that only has trades."""

import secrets
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select

from app.core.models import AuditEntry
from app.core.settings import AccountKind, WorkerSettings
from app.portfolio import connection, ledger
from app.portfolio.compare import compare
from app.portfolio.connection import ConnectionProblem
from app.portfolio.models import (
    BalanceDifference,
    BinanceCredential,
    ExchangeAccount,
    RawRecord,
    SyncJob,
    SyncRun,
    Transaction,
)
from conftest import Only
from owner import Clock, Owner
from stand_in import Customer, QuickWorker, StandIn

DAY = timedelta(days=1)
NO_TRADE = "This app found no trade that explains it."
type Pair = tuple[str, str]


@pytest.fixture
def binance_account() -> AccountKind:
    return "demo"


@pytest.fixture
def btc(stand_in: StandIn) -> Pair:
    return stand_in.add_pair("BTC", "USDT")


@pytest.fixture
def me(owner: Owner) -> Customer:
    me = owner.open_account(1)
    me.set_funds(USDT="5000", BTC="0.05")
    return me


def account(owner: Owner) -> ExchangeAccount:
    with owner.database() as db:
        return db.scalars(select(ExchangeAccount)).one()


def types(owner: Owner) -> list[str]:
    with owner.database() as db:
        return list(db.scalars(select(Transaction.type).order_by(Transaction.occurred_at)))


def pairs_asked(stand_in: StandIn) -> list[str]:
    return [params["symbol"] for path, params in stand_in.asked if path == "/api/v3/myTrades"]


def start_again(owner: Owner) -> None:
    with owner.database.begin() as db:
        connection.start_again(db, owner.kind, owner.clock.now, actor="tester")


def assert_a_rebuild_changes_nothing(owner: Owner, me: Customer) -> None:
    before = types(owner)
    with owner.database.begin() as db:
        account_id = db.scalars(select(ExchangeAccount.id)).one()
        ledger.rebuild(db, account_id)
        compare(db, account_id, owner.clock.now)
    assert types(owner) == before
    owner.assert_adds_up(me)


# --- Where the history begins ---


def test_the_history_begins_with_what_you_have_when_you_connect(
    owner: Owner, stand_in: StandIn, clock: Clock, me: Customer, btc: Pair
) -> None:
    me.trade(btc, "BUY", "0.01", "50000", clock.now - DAY, fee=("0.5", "USDT"))
    me.spot["USDT"] = [me.spot["USDT"][0] - 100, Decimal(100)]  # Locked in an order.
    run = owner.connect(me)
    begins_at = stand_in.now()
    assert (run.trigger, run.status, run.error) == ("first", "finished", None)
    assert (account(owner).kind, account(owner).history_from) == ("demo", begins_at)
    assert types(owner) == ["starting funds"]
    owner.assert_adds_up(me)

    # It takes seconds: no pair is looked at before there is something to look for.
    assert pairs_asked(stand_in) == []
    assert stand_in.hosts == {"demo-api.binance.com"}
    with owner.database() as db:
        assert set(db.scalars(select(SyncJob.stream))) == {"trades", "orders"}

    # From here on, trades count. The one from yesterday is read as well, but it is in the funds.
    me.trade(btc, "SELL", "0.02", "51000", clock.advance(minutes=1), fee=("1.02", "USDT"))
    assert owner.sync(hours=1).error is None
    assert owner.count(RawRecord) == 5  # The funds, both trades and the orders behind them.
    assert types(owner) == ["starting funds", "trade"]
    owner.assert_adds_up(me)
    assert account(owner).history_from == begins_at
    before = owner.history()
    assert owner.sync(hours=1).error is None
    assert owner.count(RawRecord) == 5
    assert owner.history()["ledger_entries"] == before["ledger_entries"]
    assert_a_rebuild_changes_nothing(owner, me)


@pytest.mark.parametrize("position", range(7))
def test_a_trade_while_the_history_begins_counts_once(
    owner: Owner, stand_in: StandIn, clock: Clock, me: Customer, btc: Pair, position: int
) -> None:
    owner.enter_key(me)
    owner.work()
    stand_in.asked.clear()

    def trade_meanwhile(*_: object) -> None:
        clock.advance(milliseconds=50)
        if len(stand_in.asked) == position + 1:
            me.trade(btc, "BUY", "0.01", "50000", stand_in.now(), fee=("0.5", "USDT"))
            clock.advance(milliseconds=50)

    stand_in.interfere = trade_meanwhile
    owner.work()
    assert len(me.trades["BTCUSDT"]) == 1
    stand_in.interfere = lambda *_: None
    assert owner.sync(minutes=1).error is None
    owner.assert_adds_up(me)


def test_a_balance_that_keeps_changing_is_not_guessed(
    owner: Owner, stand_in: StandIn, clock: Clock, me: Customer, btc: Pair
) -> None:
    def trade_all_the_time(path: str, _: object) -> None:
        if path.endswith("account"):
            me.trade(btc, "BUY", "0.001", "50000", clock.advance(milliseconds=50))

    owner.enter_key(me)
    owner.work()
    stand_in.interfere = trade_all_the_time
    run = owner.work()
    assert (run.status, run.error) == (
        "finished",
        "Your balances could not be read. They kept changing in the meantime.",
    )
    assert (account(owner).history_from, account(owner).updated_at) == (None, None)
    assert types(owner) == []
    # Without a beginning there is nothing to look for either.
    assert pairs_asked(stand_in) == []

    stand_in.interfere = lambda *_: None
    assert owner.sync(minutes=1).error is None
    assert types(owner) == ["starting funds"]
    owner.assert_adds_up(me)


def test_an_account_without_any_funds(owner: Owner, me: Customer, clock: Clock, btc: Pair) -> None:
    me.set_funds()
    assert owner.connect(me).error is None
    owner.assert_adds_up(me)
    assert owner.differences() == {}


def test_a_new_key_goes_on_with_the_same_history(
    owner: Owner, stand_in: StandIn, clock: Clock, me: Customer, btc: Pair
) -> None:
    owner.connect(me)
    begins_at = account(owner).history_from
    owner.disconnect()
    me.trade(btc, "BUY", "0.01", "50000", clock.advance(hours=1))
    new_key = owner.open_account(1)
    stand_in.customers[new_key.api_key] = me
    me.api_key, me.is_signed = new_key.api_key, new_key.is_signed
    clock.advance(hours=1)
    assert owner.connect(me).error is None
    assert account(owner).history_from == begins_at
    assert types(owner) == ["starting funds", "trade"]
    owner.assert_adds_up(me)


# --- Finding trades on pairs that you never used before ---


def test_a_coin_that_was_bought_and_sold_again_is_found(
    owner: Owner, stand_in: StandIn, clock: Clock, me: Customer
) -> None:
    for coin in ("AAA", "SOL", "ZZZ"):
        stand_in.add_pair(coin, "USDT")
    stand_in.add_pair("AAB", "USDT", "BREAK")
    stand_in.add_pair("ETH", "BTC")
    owner.connect(me)
    me.trade(("SOL", "USDT"), "BUY", "10", "150", clock.advance(minutes=1), fee=("1.5", "USDT"))
    me.trade(("SOL", "USDT"), "SELL", "10", "149", clock.advance(minutes=1), fee=("1.49", "USDT"))
    assert owner.sync(hours=1).error is None
    owner.assert_adds_up(me)
    # Only pairs of the coin that did not add up, and not one more than necessary.
    assert pairs_asked(stand_in) == ["AAAUSDT", "BNBUSDT", "SOLUSDT"]
    with owner.database() as db:
        job = db.scalars(select(SyncJob).order_by(SyncJob.id.desc())).first()
        trades = db.scalars(
            select(SyncJob).where(SyncJob.stream == "trades").order_by(SyncJob.id.desc())
        ).first()
    assert job is not None
    assert trades is not None
    assert (trades.status, trades.steps_done, trades.steps_total) == ("finished", 5, 5)


def test_pairs_that_explain_both_coins_come_first(
    owner: Owner, stand_in: StandIn, clock: Clock, me: Customer
) -> None:
    for coin in ("AAA", "SOL"):
        stand_in.add_pair(coin, "USDT")
    stand_in.add_pair("SOL", "BNB")
    me.set_funds(USDT="5000", BNB="1")
    owner.connect(me)
    me.trade(("SOL", "USDT"), "BUY", "10", "150", clock.advance(minutes=1), fee=("0.002", "BNB"))
    # A second one that only shows when the first is explained.
    me.trade(("AAA", "USDT"), "BUY", "10", "1", clock.advance(minutes=1))
    me.trade(("AAA", "USDT"), "SELL", "10", "0.9", clock.advance(minutes=1))
    assert owner.sync(hours=1).error is None
    owner.assert_adds_up(me)
    assert pairs_asked(stand_in) == ["BNBUSDT", "SOLBNB", "SOLUSDT", "AAAUSDT"]


def test_a_search_is_repeated_when_something_changed_and_otherwise_once_a_day(
    owner: Owner, stand_in: StandIn, clock: Clock, me: Customer, btc: Pair
) -> None:
    aaa = stand_in.add_pair("AAA", "USDT")
    stand_in.add_pair("ETH", "EUR")
    owner.connect(me)
    me.set_funds(USDT="6000", BTC="0.05")  # A change without a record.

    def asked_in_the_next_sync(**later: float) -> list[str]:
        stand_in.asked.clear()
        assert owner.sync(**later).error is None
        return pairs_asked(stand_in)

    every_pair_with_usdt = ["AAAUSDT", "BNBUSDT", "BTCUSDT"]
    assert asked_in_the_next_sync(hours=1) == every_pair_with_usdt
    assert owner.explanation("USDT") == NO_TRADE
    assert asked_in_the_next_sync(hours=1) == []
    assert asked_in_the_next_sync(hours=22) == []
    assert asked_in_the_next_sync(hours=1) == every_pair_with_usdt

    # AAAUSDT was just checked, but now there is something new to explain.
    me.trade(aaa, "BUY", "100", "2", clock.advance(minutes=1))
    assert asked_in_the_next_sync(hours=1) == ["AAAUSDT", "BNBUSDT", "BTCUSDT"]
    assert {coin for coin, row in owner.differences().items() if row.difference} == {"USDT"}


def test_every_pair_is_checked_once_a_week(
    owner: Owner, stand_in: StandIn, clock: Clock, me: Customer, btc: Pair
) -> None:
    owner.connect(me)
    owner.sync(days=6)
    assert pairs_asked(stand_in) == []
    owner.sync(days=1)
    assert pairs_asked(stand_in) == ["BTCUSDT", "BNBUSDT"]
    owner.sync(days=1)
    assert pairs_asked(stand_in) == ["BTCUSDT", "BNBUSDT"]


# --- After a reset of the virtual funds ---


def test_the_history_can_start_again_after_a_reset(
    owner: Owner, stand_in: StandIn, clock: Clock, me: Customer, btc: Pair
) -> None:
    owner.connect(me)
    first_beginning = account(owner).history_from
    me.trade(btc, "BUY", "0.02", "50000", clock.advance(minutes=1))
    owner.sync(hours=1)
    owner.assert_adds_up(me)
    me.set_funds(USDT="5000", BTC="0.05")
    owner.sync(hours=1)
    assert {coin: row.difference for coin, row in owner.differences().items()} == {
        "BTC": Decimal("-0.02"),
        "USDT": Decimal(1000),
    }
    assert owner.explanation("BTC") == owner.explanation("USDT") == NO_TRADE

    records = owner.count(RawRecord)
    clock.advance(minutes=1)
    start_again(owner)
    assert (types(owner), owner.differences()) == ([], {})
    assert (account(owner).history_from, account(owner).updated_at) == (None, None)
    stand_in.asked.clear()
    run = owner.work()
    assert (run.trigger, run.status, run.error) == ("manual", "finished", None)
    assert types(owner) == ["starting funds"]
    assert pairs_asked(stand_in) == ["BTCUSDT"]
    owner.assert_adds_up(me)
    # What happened before is not deleted, it only does not count any more.
    assert owner.count(RawRecord) == records + 1
    begins_at = account(owner).history_from
    assert begins_at is not None
    assert first_beginning is not None
    assert begins_at > first_beginning

    me.trade(btc, "SELL", "0.01", "50000", clock.advance(minutes=1))
    assert owner.sync(hours=1).error is None
    assert types(owner) == ["starting funds", "trade"]
    owner.assert_adds_up(me)
    assert_a_rebuild_changes_nothing(owner, me)
    with owner.database() as db:
        noted = db.scalars(select(AuditEntry).where(AuditEntry.actor == "tester")).all()
    assert [entry.event for entry in noted] == [
        "Binance key entered",
        "Demo Trading history started again",
    ]
    assert all(entry.details == {"account": "demo"} for entry in noted)


def test_the_figures_begin_with_the_virtual_funds(
    owner: Owner, me: Customer, clock: Clock, btc: Pair, stand_in: StandIn, signed_in: TestClient
) -> None:
    """They count as put in, so only what happens after that is a profit or a loss."""
    later = clock.now + timedelta(hours=1)
    stand_in.set_prices(btc, {clock.now - 9 * DAY: "90000", later: "100000"})
    me.trade(btc, "BUY", "0.01", "80000", clock.now - DAY)
    owner.connect(me)
    owner.figures()
    today = signed_in.get("/api/dashboard").json()["today"]
    worth = me.spot["USDT"][0] + me.spot["BTC"][0] * 90000
    assert (Decimal(today["net_invested"]), Decimal(today["portfolio_value"])) == (worth, worth)
    assert (today["trades"], today["overall_return"]) == (0, "0")

    me.trade(btc, "SELL", "0.02", "100000", clock.advance(hours=2), ("2", "USDT"))
    owner.sync(minutes=1)
    owner.figures()
    today = signed_in.get("/api/dashboard").json()["today"]
    assert Decimal(today["realised"]) == 2000 - 1800 - 2
    assert Decimal(today["unrealised"]) == me.spot["BTC"][0] * 10000
    # Orders from before the history began do not belong to it.
    orders = signed_in.get("/api/orders").json()["rows"]
    assert [(row["side"], row["profit"]) for row in orders] == [("SELL", "198")]
    # Every coin that it began with has its own line, with its own price.
    rows = signed_in.get("/api/transactions").json()["rows"]
    lines = [(row["type"], row["coin"], row["price"], len(row["amounts"])) for row in rows]
    assert lines[0] == ("sell", "BTC", "100000", 3)
    assert set(lines[1:]) == {
        ("starting funds", "BTC", "90000", 1),
        ("starting funds", "USDT", "1", 1),
    }
    of_btc = signed_in.get("/api/transactions", params={"coin": "BTC"}).json()
    assert [row["type"] for row in of_btc["rows"]] == ["sell", "starting funds"]
    choices = signed_in.get("/api/transactions/choices").json()
    assert choices["types"] == [
        {"type": "starting funds", "count": 2},
        {"type": "sell", "count": 1},
    ]
    owner.assert_figures_balance(me)

    # After a reset everything begins again.
    me.set_funds(USDT="7000")
    start_again(owner)
    shown = signed_in.get("/api/dashboard").json()
    assert (shown["today"], shown["figures"]["as_of"]) == (None, None)
    clock.advance(minutes=1)
    owner.work()
    owner.figures()
    today = signed_in.get("/api/dashboard").json()["today"]
    assert (today["portfolio_value"], today["net_invested"], today["trades"]) == ("7000", "7000", 0)
    assert signed_in.get("/api/orders").json()["total"] == 0
    assert signed_in.get("/api/transactions").json()["total"] == 1


@pytest.mark.parametrize("position", range(8))
def test_starting_again_while_a_sync_runs(
    owner: Owner, stand_in: StandIn, clock: Clock, me: Customer, btc: Pair, position: int
) -> None:
    owner.connect(me)
    me.trade(btc, "BUY", "0.02", "50000", clock.advance(minutes=1))
    owner.sync(hours=1)
    me.trade(btc, "BUY", "0.01", "50000", clock.advance(minutes=1))
    me.set_funds(USDT="5000", BTC="0.05")
    owner.ask_for_sync(hours=1)
    stand_in.asked.clear()

    def interrupt(*_: object) -> None:
        clock.advance(milliseconds=50)
        if len(stand_in.asked) == position + 1:
            start_again(owner)

    stand_in.interfere = interrupt
    owner.work()
    assert len(stand_in.asked) > position
    stand_in.interfere = lambda *_: None
    clock.advance(minutes=1)
    run = owner.work()
    assert (run.status, run.error) == ("finished", None)
    with owner.database() as db:
        assert list(db.scalars(select(SyncRun.status).order_by(SyncRun.id))) == [
            "finished",
            "finished",
            "stopped",
            "finished",
        ]
    assert types(owner) == ["starting funds"]
    owner.assert_adds_up(me)


# --- Demo Trading next to your real account ---


def test_a_key_of_your_real_account_is_refused(owner: Owner, stand_in: StandIn) -> None:
    api_key, secret = secrets.token_hex(32), secrets.token_hex(32)
    owner.secrets[api_key] = secret
    owner.enter_key(stand_in.add_customer("real", 1, api_key, secret=secret))
    owner.worker.do_what_is_due()
    credential = owner.credential()
    assert credential is not None
    assert credential.status == "refused"
    assert credential.status_reason is not None
    assert credential.status_reason.startswith("Demo Trading does not accept the key.")
    assert "or a key of your real account." in credential.status_reason
    assert (credential.sealed_api_key, credential.sealed_secret) == (None, None)
    # It was not tried anywhere else.
    assert stand_in.hosts == {"demo-api.binance.com"}


def test_a_demo_key_may_be_able_to_trade(owner: Owner, me: Customer) -> None:
    """Demo Trading cannot say what a key may do, and only virtual money is at stake there."""
    me.permissions["enableSpotAndMarginTrading"] = True
    owner.connect(me)
    credential = owner.credential()
    assert credential is not None
    assert (credential.status, credential.permissions) == ("connected", None)


def test_the_two_accounts_are_kept_apart(
    owner: Owner,
    stand_in: StandIn,
    clock: Clock,
    me: Customer,
    btc: Pair,
    engine: Engine,
    worker_settings: WorkerSettings,
    only: Only,
) -> None:
    only("trades", "deposits")
    owner.connect(me)
    my_history = owner.history()

    # The same program with the other setting. Both accounts even have the same number.
    settings = worker_settings.model_copy(update={"binance_account": "real"})
    worker = QuickWorker(settings, engine, http=stand_in.http, now=lambda: clock.now)
    real = Owner(owner.database, settings, stand_in, clock, worker)
    you = real.open_account(1)
    you.deposit("ETH", "3", clock.now - DAY)
    you.deposit("USDT", "7", clock.now - DAY)
    assert real.connect(you).error is None
    assert stand_in.hosts == {"demo-api.binance.com", "api.binance.com"}

    def ledger_of(kind: AccountKind) -> dict[str, Decimal]:
        with owner.database() as db:
            rows = db.execute(
                select(BalanceDifference.asset, BalanceDifference.ledger_amount)
                .join(ExchangeAccount, ExchangeAccount.id == BalanceDifference.account_id)
                .where(ExchangeAccount.kind == kind)
            )
            return {asset: amount for asset, amount in rows}

    assert ledger_of("demo") == {"BTC": Decimal("0.05"), "USDT": 5000}
    assert ledger_of("real") == {"ETH": 3, "USDT": 7}
    assert owner.count(ExchangeAccount) == owner.count(BinanceCredential) == 2
    history = owner.history()
    assert {name: rows[: len(my_history[name])] for name, rows in history.items()} == my_history

    # Each program only does its own work, and disconnecting one leaves the other.
    owner.ask_for_sync(minutes=1)
    stand_in.asked.clear()
    real.worker.do_what_is_due()
    assert stand_in.asked == []
    owner.disconnect()
    assert owner.credential() is None
    left = real.credential()
    assert left is not None
    assert left.status == "connected"
    # The page about Demo Trading still shows that account, and not the one that is connected.
    with owner.database() as db:
        shown = connection.current_account(db, "demo"), connection.current_account(db, "real")
    assert [(it.kind, it.disconnected_at is None) for it in shown if it is not None] == [
        ("demo", False),
        ("real", True),
    ]


def test_only_a_connected_demo_history_starts_again(owner: Owner, me: Customer) -> None:
    with pytest.raises(ConnectionProblem, match="Binance is not connected"):
        start_again(owner)
    owner.enter_key(me)
    with pytest.raises(ConnectionProblem, match="Binance is not connected"):
        start_again(owner)
    with owner.database.begin() as db, pytest.raises(ConnectionProblem, match="Only a history in"):
        connection.start_again(db, "real", owner.clock.now, actor="tester")


# --- The pages ---


def test_demo_trading_through_the_web_api(
    signed_in: TestClient, owner: Owner, stand_in: StandIn, clock: Clock, me: Customer, btc: Pair
) -> None:
    status = signed_in.get("/api/status").json()
    assert (status["binance_account"], status["binance"]) == ("demo", "not connected")
    refused = signed_in.post("/api/portfolio/start-again")
    assert (refused.status_code, refused.json()) == (409, {"detail": "Binance is not connected."})

    owner.connect(me)
    streams = signed_in.get("/api/sync").json()["streams"]
    assert [stream["title"] for stream in streams] == ["Trades", "Orders"]
    assert signed_in.get("/api/binance").json()["restricted_to_address"] is None
    shown = signed_in.get("/api/portfolio").json()
    assert shown["history_from"] == shown["as_of"] == _in_json(stand_in.now())
    assert (shown["coins_that_add_up"], shown["differences"]) == (2, [])
    assert (shown["gaps"], shown["other_wallets"], shown["by_hand"]) == ([], [], [])

    entry = {
        "type": "deposit",
        "occurred_at": _in_json(clock.now),
        "received": {"asset": "USDT", "amount": "1"},
    }
    refused = signed_in.post("/api/portfolio/entries", json=entry)
    assert (refused.status_code, refused.json()["detail"]) == (
        409,
        "In Demo Trading there is nothing to add by hand.",
    )

    me.set_funds(USDT="4000")
    clock.advance(minutes=1)
    assert signed_in.post("/api/portfolio/start-again").status_code == 202
    waiting = signed_in.get("/api/portfolio").json()
    assert (waiting["as_of"], waiting["history_from"], waiting["compared_at"]) == (None, None, None)
    owner.work()
    shown = signed_in.get("/api/portfolio").json()
    assert shown["history_from"] == _in_json(stand_in.now())
    assert (shown["coins_that_add_up"], shown["differences"]) == (1, [])


def _in_json(moment: datetime) -> str:
    return f"{moment:%Y-%m-%dT%H:%M:%SZ}"
