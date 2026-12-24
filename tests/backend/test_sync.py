"""The sync against a stand-in for Binance: from a key to a history that adds up."""

from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from itertools import pairwise

import httpx2
import pytest
from sqlalchemy import Engine, select, text

from app.core.models import AuditEntry
from app.core.settings import WorkerSettings
from app.portfolio import ledger, streams, sync
from app.portfolio.compare import compare
from app.portfolio.models import (
    ExchangeAccount,
    LedgerEntry,
    RawRecord,
    SyncCoverage,
    SyncJob,
    Transaction,
)
from app.portfolio.records import NotUnderstood, Reading
from app.portfolio.report import gaps, holdings, open_records
from app.portfolio.streams import BY_NAME, LAUNCH, STREAMS
from conftest import Only
from owner import Clock, Owner
from stand_in import QuickWorker, StandIn, live_a_little

DAY = timedelta(days=1)


def test_history_adds_up_to_the_real_balance_of_every_coin(
    owner: Owner, stand_in: StandIn, clock: Clock, short_history: None
) -> None:
    me = owner.open_account(1)
    live_a_little(me, stand_in, clock.now)
    run = owner.connect(me)

    assert (run.trigger, run.status, run.error) == ("first", "finished", None)
    with owner.database() as db:
        jobs = {job.stream: job for job in db.scalars(select(SyncJob))}
        types = set(db.scalars(select(Transaction.type)))
    assert {job.status for job in jobs.values()} == {"finished"}
    assert all(job.steps_done == job.steps_total for job in jobs.values())
    assert types == {
        "trade", "convert", "dust", "deposit", "withdrawal", "fiat deposit", "fiat withdrawal",
        "card purchase", "p2p", "pay", "reward", "earn", "transfer",
    }  # fmt: skip
    assert len(me.coins()) == 8
    owner.assert_adds_up(me)

    # A second time, a little later, reads the last days again and changes nothing.
    before = owner.history()
    again = owner.sync(hours=1)
    assert (again.trigger, again.status, again.error) == ("manual", "finished", None)
    assert owner.history() == before
    owner.assert_adds_up(me)

    # Working everything out again from the saved records gives the same history.
    with owner.database.begin() as db:
        account_id = db.scalars(select(ExchangeAccount.id)).one()
        assert ledger.rebuild(db, account_id) == len(before["raw_records"])
    assert _without_numbers(owner) == _without_numbers(owner, before)


def _without_numbers(
    owner: Owner, history: dict[str, list[tuple[object, ...]]] | None = None
) -> object:
    """Entries by the record they came from, because a rebuild gives them new numbers."""
    history = history or owner.history()
    record = {row[0]: row[2] for row in history["transactions"]}
    transactions = sorted(row[2:8] for row in history["transactions"])
    return transactions, sorted((record[row[1]], *row[2:]) for row in history["ledger_entries"])


@pytest.mark.parametrize("stops_after", [60, 140, 205])
def test_an_interrupted_sync_goes_on_where_it_stopped(
    owner: Owner,
    stand_in: StandIn,
    clock: Clock,
    engine: Engine,
    worker_settings: WorkerSettings,
    short_history: None,
    stops_after: int,
) -> None:
    me = owner.open_account(1)
    live_a_little(me, stand_in, clock.now)
    owner.enter_key(me)
    owner.work()

    def stop(_: str, __: dict[str, str]) -> None:
        if len(stand_in.asked) == stops_after:
            owner.worker.stop()

    stand_in.interfere = stop
    interrupted = owner.work()
    assert interrupted.status == "running"
    assert owner.count(SyncCoverage) > 0
    first_part = _periods(stand_in)

    # The program starts again, for example after the computer was restarted.
    stand_in.asked.clear()
    clock.advance(minutes=5)
    new_worker = QuickWorker(worker_settings, engine, http=stand_in.http, now=lambda: clock.now)
    finished = owner.work(new_worker)
    assert (finished.id, finished.status, finished.error) == (interrupted.id, "finished", None)
    owner.assert_adds_up(me)

    # Apart from the last week before it stopped, nothing that was saved is read a second time.
    for name, starts in _periods(stand_in).items():
        if len(first_part.get(name, [])) > 2:
            assert min(starts) >= first_part[name][-2] - 7 * DAY / timedelta(milliseconds=1)


def _periods(stand_in: StandIn) -> dict[tuple[str, ...], list[int]]:
    """When the periods began that were asked for, for each of the lists."""
    found: dict[tuple[str, ...], list[int]] = {}
    for path, params in stand_in.asked:
        start = next((params[name] for name in params if name in _STARTS), None)
        if start is not None:
            name = path, params.get("type", ""), params.get("transactionType", "")
            found.setdefault(name, []).append(int(start))
    return found


_STARTS = {"startTime", "beginTime", "startTimestamp"}


def test_a_mistake_while_saving_leaves_nothing_half_done(
    owner: Owner, stand_in: StandIn, clock: Clock, only: Only, monkeypatch: pytest.MonkeyPatch
) -> None:
    only("deposits")
    me = owner.open_account(1)
    me.deposit("BTC", "1", clock.now - 200 * DAY)
    me.deposit("BTC", "2", clock.now - DAY)
    real = sync._step_done
    calls = []

    def fail_once(*args: object, **more: int) -> None:
        calls.append(args)
        if len(calls) == 5:
            raise RuntimeError("the program has a mistake")
        real(*args, **more)  # type: ignore[arg-type]

    monkeypatch.setattr(sync, "_step_done", fail_once)
    run = owner.connect(me)
    assert (run.status, run.error) == ("finished", "Some records could not be read: Deposits.")
    # The record of the failed step was not saved without its place in the history.
    assert owner.count(RawRecord) == owner.count(Transaction) == 1
    assert "Not everything has been read yet: Deposits." in owner.explanation("BTC")

    assert owner.sync(minutes=1).error is None
    assert owner.count(RawRecord) == 2
    owner.assert_adds_up(me)


def test_the_histories_of_two_accounts_never_mix(
    owner: Owner, stand_in: StandIn, clock: Clock, only: Only
) -> None:
    only("trades", "deposits", "rewards")
    btc = stand_in.add_pair("BTC", "USDT")
    mine, other = owner.open_account(1), owner.open_account(2)
    # Both use the same record numbers for different things.
    mine.deposit("USDT", "1000", clock.now - 50 * DAY)
    mine.trade(btc, "BUY", "0.01", "50000", clock.now - 40 * DAY)
    mine.reward("AAA", "1", clock.now - 30 * DAY)
    other.deposit("USDT", "77", clock.now - 50 * DAY)
    other.trade(btc, "BUY", "0.0001", "60000", clock.now - 40 * DAY)
    other.reward("BBB", "2", clock.now - 30 * DAY)

    owner.connect(mine)
    owner.assert_adds_up(mine)
    my_history = owner.history()
    owner.disconnect()

    clock.advance(minutes=1)
    owner.connect(other)
    with owner.database() as db:
        first, second = db.scalars(select(ExchangeAccount).order_by(ExchangeAccount.id)).all()
        assert (first.exchange_user_id, second.exchange_user_id) == ("1", "2")
        assert first.disconnected_at is not None
        assert second.disconnected_at is None
        assert [row.asset for row in holdings(db, second.id)] == ["BBB", "BTC", "USDT"]
        assert holdings(db, second.id)[2].total == other.total("USDT")
        assert [row.asset for row in holdings(db, first.id)] == ["AAA", "BTC", "USDT"]
        numbers = select(RawRecord.binance_id).order_by(RawRecord.stream, RawRecord.binance_id)
        of_first = db.scalars(numbers.where(RawRecord.account_id == first.id)).all()
        of_second = db.scalars(numbers.where(RawRecord.account_id == second.id)).all()
    assert of_first == of_second
    history = owner.history()
    assert {name: rows[: len(my_history[name])] for name, rows in history.items()} == my_history
    owner.disconnect()

    # A new key for the first account goes on with its history.
    mine.deposit("USDT", "5", clock.advance(minutes=1))
    new_key = owner.open_account(3)
    stand_in.customers[new_key.api_key] = mine
    mine.is_signed = new_key.is_signed
    mine.api_key = new_key.api_key
    clock.advance(minutes=1)
    owner.connect(mine)
    assert owner.count(ExchangeAccount) == 2
    assert owner.count(RawRecord) == len(history["raw_records"]) + 1
    with owner.database() as db:
        first = db.get_one(ExchangeAccount, first.id)
        assert first.disconnected_at is None
        assert {row.asset: row.total for row in holdings(db, first.id)} == {
            coin: mine.total(coin) for coin in mine.coins()
        }


def test_disconnecting_stops_a_sync_and_keeps_the_history(
    owner: Owner, stand_in: StandIn, clock: Clock, only: Only
) -> None:
    only("deposits", "withdrawals")
    me = owner.open_account(1)
    me.deposit("BTC", "1", clock.now - 390 * DAY)
    me.deposit("BTC", "1", clock.now - 5 * DAY)
    owner.enter_key(me)
    owner.work()

    def disconnect(path: str, params: dict[str, str]) -> None:
        if path.endswith("hisrec") and int(params["startTime"]) > stand_in_time(clock, -200):
            stand_in.interfere = lambda *_: None
            owner.disconnect()

    stand_in.interfere = disconnect
    run = owner.work()
    assert run.status == "stopped"
    with owner.database() as db:
        assert set(db.scalars(select(SyncJob.status))) <= {"stopped", "finished"}
    assert owner.count(RawRecord) == 1
    assert owner.credential() is None

    # Nothing is left to do, and nothing is asked any more.
    stand_in.asked.clear()
    owner.work()
    assert stand_in.asked == []


def stand_in_time(clock: Clock, days: int) -> int:
    return int((clock.now + days * DAY).timestamp() * 1000)


def test_the_first_trade_on_a_new_pair_is_found_in_the_same_sync(
    owner: Owner, stand_in: StandIn, clock: Clock, only: Only
) -> None:
    only("trades", "orders", "deposits")
    btc, sol = stand_in.add_pair("BTC", "USDT"), stand_in.add_pair("SOL", "USDT")
    for number in range(20):
        stand_in.add_pair(f"OTHER{number}", "USDT")
    me = owner.open_account(1)
    me.deposit("USDT", "1000", clock.now - 50 * DAY)
    me.trade(btc, "BUY", "0.001", "50000", clock.now - 40 * DAY)
    owner.connect(me)
    assert _pairs_asked(stand_in) == {*stand_in.pairs}

    # Only the pairs in use are checked now.
    owner.sync(hours=1)
    stand_in.asked.clear()
    owner.sync(days=2)
    assert _pairs_asked(stand_in) == {"BTCUSDT"}

    me.trade(sol, "BUY", "2", "150", clock.advance(minutes=1))
    stand_in.asked.clear()
    assert owner.sync(hours=1).error is None
    assert _pairs_asked(stand_in) == {"BTCUSDT", "SOLUSDT"}
    # Together with the order that it belongs to.
    assert _pairs_asked(stand_in, "/api/v3/allOrders") == {"BTCUSDT", "SOLUSDT"}
    owner.assert_adds_up(me)

    # Once a week every pair is checked, because a trade can also hide without a difference.
    stand_in.asked.clear()
    owner.sync(days=7)
    assert _pairs_asked(stand_in) == {*stand_in.pairs}


def _pairs_asked(stand_in: StandIn, about: str = "/api/v3/myTrades") -> set[str]:
    return {params["symbol"] for path, params in stand_in.asked if path == about}


def test_a_record_that_is_not_final_is_followed_until_it_is(
    owner: Owner, stand_in: StandIn, clock: Clock, only: Only
) -> None:
    only("deposits", "withdrawals")
    me = owner.open_account(1)
    me.deposit("ETH", "10", clock.now - 50 * DAY)
    slow = me.withdraw("ETH", "3", "0.01", clock.now - DAY, status=4)
    arriving = me.deposit("BTC", "1", clock.now - DAY, status=0)
    owner.connect(me)
    assert owner.differences()["ETH"].difference == Decimal("-3.01")
    assert owner.explanation("ETH") == "A withdrawal of 3 ETH is not finished yet."
    with owner.database() as db:
        listed = open_records(db, db.scalars(select(ExchangeAccount.id)).one())
    assert [(row.title, row.needs_attention) for row in listed] == [
        ("Deposits", False),
        ("Withdrawals", False),
    ]

    # It takes much longer than the week that is read again every time.
    owner.sync(days=30)
    assert owner.explanation("ETH") == "A withdrawal of 3 ETH is not finished yet."
    slow["status"] = 6
    arriving["status"], arriving["completeTime"] = 1, stand_in_time(clock, 0)
    me.spot["BTC"][0] += 1
    owner.sync(hours=1)
    owner.assert_adds_up(me)
    with owner.database() as db:
        assert open_records(db, db.scalars(select(ExchangeAccount.id)).one()) == []


def test_what_is_not_understood_is_shown_and_never_guessed(
    owner: Owner, clock: Clock, only: Only
) -> None:
    only("deposits", "converts")
    me = owner.open_account(1)
    strange = me.deposit("BTC", "1", clock.now - 90 * DAY)
    me.deposit("ETH", "1", clock.now - 90 * DAY)
    strange["status"] = 99
    owner.connect(me)
    assert owner.count(RawRecord) == 1
    assert owner.explanation("BTC") == (
        'A record under "Deposits" is not understood (unknown status: 99).'
    )
    with owner.database() as db:
        shown = open_records(db, db.scalars(select(ExchangeAccount.id)).one())
    assert [row.needs_attention for row in shown] == [True]

    strange["status"] = 1
    owner.sync(hours=1)
    owner.assert_adds_up(me)


def test_a_change_after_saving_is_noticed(owner: Owner, clock: Clock, only: Only) -> None:
    only("deposits")
    me = owner.open_account(1)
    row = me.deposit("BTC", "1", clock.now - DAY)
    owner.connect(me)
    saved = owner.history()

    row["confirmTimes"] = "12/12"  # This does not change what it did.
    owner.sync(hours=1)
    owner.assert_adds_up(me)

    row["amount"] = "0.9"
    me.spot["BTC"][0] = Decimal("0.9")
    owner.sync(hours=1)
    assert owner.history() == saved
    changed = 'A record under "Deposits" was changed by Binance after it was saved.'
    assert owner.explanation("BTC") == changed
    _rebuild(owner)
    assert owner.explanation("BTC") == changed


def test_a_saved_record_that_cannot_be_read_gets_a_new_chance(
    owner: Owner, clock: Clock, only: Only, monkeypatch: pytest.MonkeyPatch
) -> None:
    """For example when a later version of this app makes a mistake, and the next one repairs it."""
    only("deposits")
    me = owner.open_account(1)
    me.deposit("BTC", "1", clock.now - DAY)
    owner.connect(me)
    before = owner.history()

    def refuse(*_: object) -> Reading:
        raise NotUnderstood("a mistake", "BTC")

    with monkeypatch.context() as version:
        version.setitem(BY_NAME, "deposits", replace(BY_NAME["deposits"], read=refuse))
        _rebuild(owner)
    assert owner.differences()["BTC"].difference == 1
    assert owner.explanation("BTC") == 'A record under "Deposits" is not understood (a mistake).'

    _rebuild(owner)
    assert _without_numbers(owner) == _without_numbers(owner, before)
    owner.assert_adds_up(me)
    with owner.database() as db:
        assert open_records(db, _account(owner)) == []


def _rebuild(owner: Owner) -> None:
    account = _account(owner)
    with owner.database.begin() as db:
        ledger.rebuild(db, account)
        compare(db, account, owner.clock.now)


def test_what_binance_cannot_supply_is_a_gap(owner: Owner, clock: Clock, only: Only) -> None:
    only("trades", "p2p", "transfers", "withdrawals")
    owner.stand_in.add_pair("BTC", "USDT")
    me = owner.open_account(1)
    # Bought from another person a year ago. Binance has forgotten it, but not that it was sent on.
    me.p2p("USDT", "BUY", "500", "750", clock.now - 365 * DAY)
    me.withdraw("USDT", "400", "1", clock.now - 300 * DAY, walletType=1)
    start = clock.now
    owner.connect(me)

    account = _account(owner)
    with owner.database() as db:
        found = {gap.title: gap for gap in gaps(db, account)}
    assert set(found) == {"P2P trades", "Transfers between your wallets"}
    gap = found["P2P trades"]
    assert (gap.after, gap.reason) == (LAUNCH, "Binance only keeps the last 6 months.")
    assert abs(gap.before - (start - 180 * DAY)) < timedelta(minutes=1)
    row = owner.differences()["USDT"]
    assert (row.ledger_amount, row.binance_amount) == (Decimal(-401), Decimal(99))
    assert row.explanation == (
        "On 6 May 2025 your records add up to less than nothing, so something that you received "
        "before then is missing."
    )

    # The app is not used for eight months. What Binance forgot in the meantime is a second gap.
    owner.sync(days=240)
    with owner.database() as db:
        periods = db.execute(
            select(SyncCoverage.from_time, SyncCoverage.to_time)
            .where(SyncCoverage.stream == "p2p", SyncCoverage.status == "unavailable")
            .order_by(SyncCoverage.from_time)
        ).all()
    assert len(periods) == 2
    assert abs(periods[1][0] - start) < timedelta(minutes=1)
    assert abs(periods[1][1] - (clock.now - 180 * DAY)) < timedelta(minutes=1)


def _account(owner: Owner) -> int:
    with owner.database() as db:
        return db.scalars(select(ExchangeAccount.id)).one()


def test_an_entry_by_hand_closes_a_gap(owner: Owner, clock: Clock, only: Only) -> None:
    only("p2p", "withdrawals")
    me = owner.open_account(1)
    me.p2p("USDT", "BUY", "500", "750", clock.now - 365 * DAY)
    owner.connect(me)
    assert owner.explanation("USDT").startswith("Something that came in is missing.")
    account = _account(owner)
    with owner.database.begin() as db:
        by_hand = ledger.ByHand("deposit", clock.now - 365 * DAY, received=("USDT", Decimal(500)))
        number = ledger.add_by_hand(db, account, by_hand)
        compare(db, account, clock.now)
    owner.assert_adds_up(me)

    # It survives a sync and a rebuild, and only entries by hand can be removed.
    me.withdraw("USDT", "1", "1", clock.advance(minutes=1), walletType=1)
    owner.sync(hours=1)
    owner.assert_adds_up(me)
    with owner.database.begin() as db:
        ledger.rebuild(db, account)
        from_binance = db.scalars(select(Transaction.id).where(Transaction.origin == "binance"))
        assert not ledger.remove_by_hand(db, account, from_binance.one())
        other = ExchangeAccount(
            exchange="binance", kind="demo", exchange_user_id="2", connected_at=clock.now
        )
        db.add(other)
        db.flush()
        assert not ledger.remove_by_hand(db, other.id, number)
        assert ledger.remove_by_hand(db, account, number)
        compare(db, account, clock.now)
    assert owner.differences()["USDT"].difference == 500


def test_a_reward_that_binance_lists_twice_counts_once(
    owner: Owner, clock: Clock, only: Only
) -> None:
    only("rewards", "simple_earn", "deposits")
    me = owner.open_account(1)
    me.deposit("USDT", "100", clock.now - 50 * DAY)
    me.subscribe("USDT", "100", clock.now - 49 * DAY)
    for day in range(40, 30, -1):
        # Every day the same amount, so only the time tells them apart.
        me.earn_reward("USDT", "0.01", clock.now - day * DAY)
        me.list_reward("USDT", "0.01", clock.now - day * DAY + timedelta(hours=3), "Flexible")
    me.reward("USDT", "0.01", clock.now - 20 * DAY, "Something else")
    owner.connect(me)
    owner.assert_adds_up(me)
    with owner.database() as db:
        twins = db.execute(
            select(Transaction.occurred_at, Transaction.duplicate_of).where(
                Transaction.duplicate_of.is_not(None)
            )
        ).all()
        originals = {
            row.id: row.occurred_at
            for row in db.scalars(select(Transaction))
            if not row.duplicate_of
        }
    assert len(twins) == 10
    assert all(at - originals[original or 0] == timedelta(hours=3) for at, original in twins)
    before = owner.history()
    owner.sync(hours=1)
    assert owner.history() == before


def test_long_lists_are_read_completely(
    owner: Owner, stand_in: StandIn, clock: Clock, only: Only
) -> None:
    only("trades", "simple_earn", "pay", "deposits")
    btc = stand_in.add_pair("BTC", "USDT")
    me = owner.open_account(1)
    day = clock.now - 20 * DAY
    me.deposit("USDT", "1000000", day - DAY)
    for number in range(1200):
        me.trade(btc, "BUY", "0.001", "1000", day + timedelta(minutes=number))
    for number in range(250):
        # Two of each look exactly the same, and have no number that tells them apart.
        me.earn_reward("USDT", "0.001", day + timedelta(minutes=number // 2))
        me.pay("USDT", "0.5", day + timedelta(seconds=number))
    for number in range(1003):
        me.deposit("DOGE", "1", day + timedelta(seconds=number))
    owner.connect(me)
    owner.assert_adds_up(me)
    assert owner.count(RawRecord) == 1 + 1200 + 250 + 250 + 1003


def test_nothing_is_lost_when_binance_cannot_be_reached(
    owner: Owner, stand_in: StandIn, clock: Clock, only: Only
) -> None:
    only("deposits", "rewards", "withdrawals")
    me = owner.open_account(1)
    for number in range(10):
        me.deposit("BTC", "1", clock.now - number * 39 * DAY)
        me.withdraw("BTC", "0.1", "0", clock.now - number * 39 * DAY + timedelta(minutes=5))

    def go_offline(_: str, params: dict[str, str]) -> None:
        if int(params.get("startTime", "0")) > stand_in_time(clock, -230):
            raise httpx2.ConnectError("no internet")

    stand_in.interfere = go_offline
    run = owner.connect(me)
    assert (run.status, run.error) == ("failed", "Binance did not answer (ConnectError).")
    assert 0 < owner.count(RawRecord) < 20
    with owner.database() as db:
        warning = db.scalars(select(AuditEntry).where(AuditEntry.severity == "warning")).one()
    assert (warning.event, warning.details) == (
        "Sync stopped early",
        {"reason": "Binance did not answer (ConnectError)."},
    )

    # The schedule tries again after ten minutes instead of after an hour.
    stand_in.interfere = lambda *_: None
    clock.advance(minutes=9)
    assert owner.work().id == run.id
    clock.advance(minutes=1)
    owner.work()
    retried = owner.work()
    assert (retried.trigger, retried.status, retried.error) == ("scheduled", "finished", None)
    owner.assert_adds_up(me)
    clock.advance(minutes=59)
    assert owner.work().id == retried.id
    clock.advance(minutes=1)
    assert owner.work().id != retried.id


@pytest.mark.parametrize("status", [429, 418, 403])
def test_a_request_to_slow_down_stops_everything(
    owner: Owner, stand_in: StandIn, clock: Clock, only: Only, status: int
) -> None:
    only("deposits", "rewards", "withdrawals")
    me = owner.open_account(1)
    me.deposit("BTC", "1", clock.now - DAY)
    owner.enter_key(me)
    owner.work()
    refused = []

    def refuse(path: str, _: dict[str, str]) -> httpx2.Response | None:
        if path.endswith("assetDividend"):
            refused.append(path)
            return httpx2.Response(status, headers={"Retry-After": "400"}, text="<html>")
        return None

    stand_in.interfere = refuse
    run = owner.work()
    assert run.status == "failed"
    assert run.error is not None
    assert run.error.startswith("Binance asked this app to send nothing for ")
    # Asking again would make it worse.
    assert len(refused) == 1


def test_one_list_that_is_refused_does_not_stop_the_others(
    owner: Owner, stand_in: StandIn, clock: Clock, only: Only
) -> None:
    only("trades", "transfers", "deposits")
    for symbol in ("AAA", "BBB", "CCC"):
        stand_in.add_pair(symbol, "USDT")
    me = owner.open_account(1)
    me.transfer("UMFUTURE_MAIN", "USDT", "100", clock.now - 20 * DAY)
    me.trade(("CCC", "USDT"), "BUY", "1", "10", clock.now - 10 * DAY)

    def refuse(_: str, params: dict[str, str]) -> httpx2.Response | None:
        if params.get("type") == "MAIN_OPTION" or params.get("symbol") == "BBBUSDT":
            return httpx2.Response(400, json={"code": -1100, "msg": "Not for you."})
        return None

    stand_in.interfere = refuse
    run = owner.connect(me)
    assert run.status == "finished"
    assert run.error == "Some records could not be read: Transfers between your wallets."
    refusal = "Binance refused a request: Not for you. (code -1100)"
    with owner.database() as db:
        jobs = {job.stream: job for job in db.scalars(select(SyncJob))}
        assert jobs["transfers"].error == refusal
        assert jobs["trades"].error is None
        (pair_gap,) = (gap for gap in gaps(db, _account(owner)) if gap.pairs)
    assert (pair_gap.title, pair_gap.pairs, pair_gap.reason) == ("Trades", ["BBBUSDT"], refusal)
    assert owner.differences()["CCC"].difference == 0

    stand_in.interfere = lambda *_: None
    owner.sync(days=7)
    owner.assert_adds_up(me)
    with owner.database() as db:
        assert not [gap for gap in gaps(db, _account(owner)) if gap.pairs]


def test_simple_earn_grows_a_little_between_its_records(
    owner: Owner, clock: Clock, only: Only
) -> None:
    only("simple_earn", "deposits")
    me = owner.open_account(1)
    me.deposit("USDT", "1000", clock.now - 20 * DAY)
    me.subscribe("USDT", "1000", clock.now - 10 * DAY)
    me.flexible["USDT"] += Decimal("0.02")
    owner.connect(me)
    assert owner.explanation("USDT") == (
        "Simple Earn adds a little to this coin all day. Binance records it once a day."
    )


def test_balances_are_compared_as_of_the_moment_they_were_read(
    owner: Owner, stand_in: StandIn, clock: Clock, only: Only
) -> None:
    only("deposits")
    me = owner.open_account(1)
    me.deposit("BTC", "1", clock.now - DAY)

    def deposit_meanwhile(path: str, _: dict[str, str]) -> None:
        # After the Spot balance was read, and before the list of deposits is.
        if path.endswith("openOrders") and me.total("BTC") == 1:
            me.deposit("BTC", "5", clock.advance(seconds=30))

    owner.enter_key(me)
    owner.work()
    stand_in.interfere = deposit_meanwhile
    owner.work()
    assert owner.count(RawRecord) == 2
    assert owner.differences()["BTC"].ledger_amount == 1
    assert owner.differences()["BTC"].explanation is None
    owner.sync(minutes=1)
    owner.assert_adds_up(me)
    assert me.total("BTC") == 6


def test_the_first_sync_goes_back_to_the_start_of_binance(
    owner: Owner, stand_in: StandIn, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The other tests use a shorter history. This one asks for all of it, without a gap."""
    chosen = tuple(stream for stream in STREAMS if stream.name in {"deposits", "converts", "dust"})
    monkeypatch.setattr(streams, "STREAMS", chosen)
    me = owner.open_account(1)
    me.deposit("BTC", "1", LAUNCH + DAY)
    me.convert(("0.5", "BTC"), ("9", "ETH"), LAUNCH + 29 * DAY)
    assert owner.connect(me).error is None
    assert owner.count(RawRecord) == 2
    for path, first in {
        "hisrec": LAUNCH,
        "tradeFlow": LAUNCH,
        "dribblet": datetime(2020, 12, 1, tzinfo=LAUNCH.tzinfo),
    }.items():
        asked = [params for name, params in stand_in.asked if name.endswith(path)]
        periods = [(int(params["startTime"]), int(params["endTime"])) for params in asked]
        assert periods[0][0] == int(first.timestamp() * 1000)
        assert periods[-1][1] >= stand_in_time(clock, 0)
        for (_, end), (start, _) in pairwise(periods):
            assert start == end + 1


def test_nothing_secret_is_logged_or_stored(
    owner: Owner, stand_in: StandIn, clock: Clock, only: Only, caplog: pytest.LogCaptureFixture
) -> None:
    only("deposits", "withdrawals")
    caplog.set_level("DEBUG")
    me = owner.open_account(1)
    me.deposit("BTC", "1", clock.now - DAY)
    owner.enter_key(me)
    owner.work()
    stand_in.interfere = lambda path, _: _fail_at(path, "hisrec")
    owner.work()
    owner.sync(hours=1)

    signatures = {params["signature"] for _, params in stand_in.asked if "signature" in params}
    assert len(signatures) > 5
    private = {me.api_key, owner.secrets[me.api_key], *signatures}
    with owner.database() as db:
        tables = db.scalars(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))
        stored = "".join(
            str(db.execute(text(f"SELECT * FROM {table}")).all())  # noqa: S608
            for table in tables
        )
    assert "hisrec" not in caplog.text
    assert len(stored) > 1000
    for value in private:
        assert value not in caplog.text
        assert value not in stored
    assert me.api_key[-4:] in stored


def _fail_at(path: str, ending: str) -> None:
    if path.endswith(ending):
        raise httpx2.ReadTimeout("too slow")


def test_amounts_are_never_rounded(owner: Owner, clock: Clock, only: Only) -> None:
    only("deposits", "withdrawals")
    me = owner.open_account(1)
    me.deposit("BTC", "0.000000000000000001", clock.now - DAY)
    me.deposit("BTC", "12345678901234567890.123456789012345678", clock.now - DAY)
    owner.connect(me)
    with owner.database() as db:
        amounts = db.scalars(select(LedgerEntry.amount).order_by(LedgerEntry.amount)).all()
    assert [str(amount) for amount in amounts] == [
        "1E-18",
        "12345678901234567890.123456789012345678",
    ]
    assert owner.differences()["BTC"].ledger_amount == me.total("BTC")
    assert str(me.total("BTC")).endswith("679")
