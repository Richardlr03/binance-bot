"""Connecting a key: only one that can do nothing but read is accepted, and it stays sealed."""

import secrets
from datetime import timedelta
from typing import Any

import httpx2
import pytest
from pydantic import SecretStr
from sqlalchemy import select, text

from app.core.models import AuditEntry
from app.core.sealing import new_private_key
from app.core.settings import WorkerSettings
from app.portfolio import connection
from app.portfolio.connection import ConnectionProblem, check_format
from app.portfolio.models import BinanceCredential, ExchangeAccount, RawRecord, SyncRun
from app.portfolio.permissions import NAMES, why_refused
from conftest import Only
from owner import Clock, Owner
from stand_in import READ_ONLY, Customer, QuickWorker, StandIn


def with_key_pair(owner: Owner, uid: int = 1) -> Customer:
    """The modern way: the app makes the pair, and Binance only gets the public half."""
    with owner.database.begin() as db:
        public = connection.new_key_pair(db, owner.settings, owner.clock.now, actor="tester")
    return owner.stand_in.add_customer(owner.kind, uid, secrets.token_hex(32), public_key=public)


def enter(owner: Owner, api_key: str) -> None:
    with owner.database.begin() as db:
        connection.store_key(
            db, owner.settings, owner.clock.now, SecretStr(api_key), None, actor="tester"
        )


def status(owner: Owner) -> tuple[str, str | None]:
    credential = owner.credential()
    assert credential is not None
    return credential.status, credential.status_reason


def stored_keys(owner: Owner) -> list[Any]:
    credential = owner.credential()
    assert credential is not None
    return [credential.sealed_api_key, credential.sealed_secret, credential.public_key]


def events(owner: Owner) -> list[str]:
    with owner.database() as db:
        return list(db.scalars(select(AuditEntry.event).order_by(AuditEntry.id)))


def test_connecting_with_a_key_pair_made_here(owner: Owner, only: Only) -> None:
    only("deposits")
    me = with_key_pair(owner)
    me.deposit("BTC", "1", owner.clock.now - timedelta(days=1))
    assert status(owner) == ("preparing", None)
    enter(owner, me.api_key)
    assert status(owner) == ("checking", None)
    owner.worker.do_what_is_due()
    assert status(owner) == ("connected", None)
    assert owner.work().status == "finished"
    owner.assert_adds_up(me)
    assert events(owner) == ["New key pair made", "Binance key entered", "Binance connected"]


def test_connecting_with_a_classic_key(owner: Owner, only: Only) -> None:
    only("deposits")
    me = owner.open_account(1)
    owner.enter_key(me)
    owner.worker.do_what_is_due()
    credential = owner.credential()
    assert credential is not None
    assert credential.status == "connected"
    assert credential.api_key_last4 == me.api_key[-4:]
    assert credential.permissions == READ_ONLY


def test_a_mistyped_key_can_be_entered_again(owner: Owner) -> None:
    me = with_key_pair(owner)
    enter(owner, "a" * 64)
    owner.worker.do_what_is_due()
    now, reason = status(owner)
    assert now == "preparing"
    assert reason is not None
    assert reason == (
        "Binance does not accept the key. It may be mistyped, deleted, limited to another internet "
        'address, or a key of Demo Trading. Binance says: "Invalid API-key, IP, or permissions for '
        'action."'
    )
    # The pair is still good, because the public half is already at Binance.
    enter(owner, me.api_key)
    owner.worker.do_what_is_due()
    assert status(owner) == ("connected", None)


def test_a_classic_key_with_the_wrong_secret_is_deleted(owner: Owner) -> None:
    me = owner.open_account(1)
    owner.enter_key(me, secret="b" * 64)
    owner.worker.do_what_is_due()
    assert status(owner) == (
        "refused",
        "The API key and the other half of the key do not belong together.",
    )
    assert stored_keys(owner) == [None, None, None]
    owner.enter_key(me)
    owner.worker.do_what_is_due()
    assert status(owner) == ("connected", None)


# --- What a key may do ---


@pytest.mark.parametrize("name", [*NAMES, "enableSomethingNew", "permitsSomethingNew"])
def test_a_key_that_can_do_more_than_read_is_refused_and_deleted(owner: Owner, name: str) -> None:
    me = owner.open_account(1)
    me.permissions[name] = True
    owner.enter_key(me)
    owner.worker.do_what_is_due()
    assert status(owner) == (
        "refused",
        f"This key can do more than read. Switch these off on Binance: {NAMES.get(name, name)}.",
    )
    assert stored_keys(owner) == [None, None, None]
    assert owner.count(ExchangeAccount) == 0
    # It was asked what the key may do, and nothing else.
    assert [path for path in owner.stand_in.paths() if path != "/api/v3/time"] == [
        "/sapi/v1/account/apiRestrictions"
    ]


def test_every_permission_that_binance_lists_is_known() -> None:
    assert {*NAMES} == {
        name
        for name, value in READ_ONLY.items()
        if name.startswith(("enable", "permits")) and value is False and name != "enableFixReadOnly"
    }
    assert why_refused(READ_ONLY) is None
    assert why_refused(READ_ONLY | {"ipRestrict": True, "enableFixReadOnly": True}) is None
    everything = why_refused(READ_ONLY | dict.fromkeys(NAMES, True))
    assert everything is not None
    assert all(name in everything for name in NAMES.values())


@pytest.mark.parametrize("value", [None, 0, "false", "no"])
def test_only_a_clear_no_counts(value: object) -> None:
    assert why_refused(READ_ONLY | {"enableFutures": value}) is not None


@pytest.mark.parametrize(
    "answer",
    [0, [], {}, "x", {**READ_ONLY, "enableWithdrawals": None}, {"enableReading": True}],
)
def test_an_unclear_answer_decides_nothing(owner: Owner, clock: Clock, answer: object) -> None:
    me = owner.open_account(1)
    owner.enter_key(me)
    owner.stand_in.interfere = lambda path, _: (
        httpx2.Response(200, json=answer) if path.endswith("apiRestrictions") else None
    )
    owner.worker.do_what_is_due()
    assert status(owner) == (
        "checking",
        "Binance did not say what this key is allowed to do. Trying again in a moment.",
    )
    # Not at once, but after half a minute.
    owner.stand_in.interfere = lambda *_: None
    clock.advance(seconds=29)
    owner.worker.do_what_is_due()
    assert status(owner)[0] == "checking"
    clock.advance(seconds=1)
    owner.worker.do_what_is_due()
    assert status(owner) == ("connected", None)


def test_a_key_that_cannot_read_is_refused(owner: Owner) -> None:
    assert why_refused(READ_ONLY | {"enableReading": False}) == (
        "This key cannot read. Switch on Enable Reading on Binance."
    )


def test_a_key_that_may_trade_later_is_deleted_before_anything_is_read(
    owner: Owner, clock: Clock, only: Only
) -> None:
    only("deposits")
    me = owner.open_account(1)
    me.deposit("BTC", "1", clock.now - timedelta(days=1))
    owner.connect(me)
    me.permissions["enableSpotAndMarginTrading"] = True
    owner.stand_in.asked.clear()
    run = owner.sync(hours=1)
    reason = "This key can do more than read. Switch these off on Binance: Spot & Margin Trading."
    assert status(owner) == ("refused", reason)
    assert stored_keys(owner) == [None, None, None]
    assert run.status == "stopped"
    assert {*owner.stand_in.paths()} == {"/api/v3/time", "/sapi/v1/account/apiRestrictions"}
    assert events(owner)[-1] == "Binance key refused and deleted"
    # The history stays.
    assert owner.count(RawRecord) == 1
    with owner.database() as db:
        assert db.scalars(select(ExchangeAccount.disconnected_at)).one() == clock.now


# --- A key that works no longer, or not right now ---


def test_a_key_that_stops_working_is_kept_and_tried_again(
    owner: Owner, clock: Clock, only: Only
) -> None:
    only("deposits")
    me = owner.open_account(1)
    owner.connect(me)
    del owner.stand_in.customers[me.api_key]
    for _ in range(2):
        run = owner.sync(hours=1)
        assert run.status == "failed"
        now, reason = status(owner)
        assert (now, reason) == ("failing", run.error)
    assert stored_keys(owner)[0] is not None
    # Said once, not at every try.
    assert events(owner).count("Binance no longer accepts the key") == 1

    owner.stand_in.customers[me.api_key] = me
    me.deposit("BTC", "1", clock.now)
    assert owner.sync(minutes=10).status == "finished"
    assert status(owner) == ("connected", None)
    assert events(owner)[-1] == "The Binance key works again"
    owner.assert_adds_up(me)


def test_an_outage_says_nothing_about_the_key(owner: Owner) -> None:
    def offline(*_: object) -> None:
        raise httpx2.ConnectError("no internet")

    me = owner.open_account(1)
    owner.enter_key(me)
    owner.stand_in.interfere = offline
    owner.worker.do_what_is_due()
    assert status(owner) == (
        "checking",
        "Binance did not answer (ConnectError). Trying again in a moment.",
    )
    assert stored_keys(owner)[0] is not None


def test_a_key_that_belongs_to_another_account_now(owner: Owner, clock: Clock, only: Only) -> None:
    only("deposits")
    me = owner.open_account(1)
    me.deposit("BTC", "1", clock.now - timedelta(days=1))
    owner.connect(me)
    me.uid = 2
    me.deposit("BTC", "5", clock.now)
    owner.sync(hours=1)
    assert status(owner) == ("refused", "This key now belongs to another Binance account.")
    assert owner.count(ExchangeAccount) == 1
    assert owner.count(RawRecord) == 1


@pytest.mark.parametrize("uid", [None, "1", True])
def test_an_account_without_a_number_is_not_connected(owner: Owner, uid: Any) -> None:
    me = owner.open_account(1)
    me.uid = uid
    owner.enter_key(me)
    owner.worker.do_what_is_due()
    now, reason = status(owner)
    assert now == "checking"
    assert reason is not None
    assert reason.startswith("Binance did not say which account this key belongs to.")
    assert owner.count(ExchangeAccount) == 0


def test_a_stored_key_that_cannot_be_opened(
    owner: Owner, worker_settings: WorkerSettings, stand_in: StandIn, clock: Clock, engine: Any
) -> None:
    me = owner.open_account(1)
    owner.enter_key(me)
    other = worker_settings.model_copy(update={"sealing_private_key": SecretStr(new_private_key())})
    worker = QuickWorker(other, engine, http=stand_in.http, now=lambda: clock.now)
    worker.do_what_is_due()
    assert status(owner) == (
        "refused",
        "The stored key cannot be opened on this computer any more. Enter it again.",
    )
    assert stand_in.asked == []


# --- Storing ---


def test_the_key_is_stored_sealed(owner: Owner) -> None:
    me = owner.open_account(1)
    owner.enter_key(me)
    secret = owner.secrets[me.api_key]
    with owner.database() as db:
        row = str(db.execute(text("SELECT * FROM binance_credentials")).one())
    sealed_api_key, sealed_secret, _ = stored_keys(owner)
    assert len(sealed_secret) > len(secret)
    for value in (me.api_key, secret):
        assert value not in row
        assert value.encode() not in sealed_api_key + sealed_secret


def test_a_key_in_use_is_never_replaced(owner: Owner) -> None:
    me, other = owner.open_account(1), owner.open_account(2)
    owner.enter_key(me)
    with pytest.raises(ConnectionProblem, match="still being checked"):
        owner.enter_key(other)
    owner.worker.do_what_is_due()
    with pytest.raises(ConnectionProblem, match="Disconnect the current key first"):
        owner.enter_key(other)
    with pytest.raises(ConnectionProblem, match="Disconnect the current key first"):
        with_key_pair(owner)
    owner.disconnect()
    owner.enter_key(other)
    assert owner.count(BinanceCredential) == 1


def test_an_api_key_alone_needs_a_pair_first(owner: Owner) -> None:
    with pytest.raises(ConnectionProblem, match="Make a key pair first"):
        enter(owner, "a" * 64)


def test_a_new_pair_replaces_one_that_was_never_used(owner: Owner) -> None:
    first, second = with_key_pair(owner, 1), with_key_pair(owner, 2)
    enter(owner, first.api_key)
    owner.worker.do_what_is_due()
    assert status(owner)[0] == "preparing"
    enter(owner, second.api_key)
    owner.worker.do_what_is_due()
    assert status(owner) == ("connected", None)


def test_common_copying_mistakes_are_caught() -> None:
    key = "Ab1" * 20
    cleaned, secret = check_format(SecretStr(f"  {key}\n"), None)
    assert (cleaned.get_secret_value(), secret) == (key, None)
    for wrong in ("", "short", f"{key} {key}", f"{key}…", "-----BEGIN PUBLIC KEY-----"):
        with pytest.raises(ConnectionProblem, match="That is not a Binance API key") as problem:
            check_format(SecretStr(wrong), None)
        assert key not in str(problem.value)
        with pytest.raises(ConnectionProblem, match="That is not a Binance secret key"):
            check_format(SecretStr(key), SecretStr(wrong or " "))


def test_disconnecting_deletes_the_key_and_keeps_the_history(
    owner: Owner, clock: Clock, only: Only
) -> None:
    only("deposits")
    me = owner.open_account(1)
    me.deposit("BTC", "1", clock.now - timedelta(days=1))
    owner.connect(me)
    owner.ask_for_sync(minutes=1)
    owner.disconnect()
    assert owner.count(BinanceCredential) == 0
    assert owner.count(RawRecord) == 1
    with owner.database() as db:
        assert list(db.scalars(select(SyncRun.status).order_by(SyncRun.id))) == [
            "finished",
            "stopped",
        ]
    assert events(owner)[-1] == "Binance disconnected"
    with owner.database.begin() as db:
        assert not connection.disconnect(db, owner.kind, clock.now, actor="tester")
