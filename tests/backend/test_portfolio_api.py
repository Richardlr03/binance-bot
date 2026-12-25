"""Settings and Portfolio through the web API, with the sync program doing its part in between."""

import subprocess
import sys
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.models import AuditEntry, UserSession
from app.core.programs import show_that_it_runs
from app.portfolio.models import BinanceCredential, Transaction
from conftest import Only, Person
from owner import Clock, Owner

DAY = timedelta(days=1)


@pytest.fixture
def code(clock: Clock, person: Person) -> Any:
    """The next code that was not used yet."""

    def code() -> str:
        return person.code(clock.advance(seconds=30))

    return code


# --- Connecting ---


def test_connecting_with_a_key_pair(
    signed_in: TestClient, owner: Owner, clock: Clock, only: Only, code: Any
) -> None:
    only("deposits")
    nothing = signed_in.get("/api/binance").json()
    assert nothing["status"] == "not connected"
    assert nothing["account"] is None

    made = signed_in.post("/api/binance/key-pair")
    public_key = made.json()["public_key"]
    assert made.json() == {"public_key": public_key}
    assert public_key.startswith("-----BEGIN PUBLIC KEY-----\n")
    preparing = signed_in.get("/api/binance").json()
    assert (preparing["status"], preparing["public_key"]) == ("preparing", public_key)

    me = owner.stand_in.add_customer("real", 1, "K" * 60 + "last", public_key=public_key)
    me.permissions["ipRestrict"] = True
    form = {"api_key": f" {me.api_key} ", "code": code()}
    response = signed_in.post("/api/binance/connect", json=form)
    assert (response.status_code, response.content) == (202, b"null")
    assert signed_in.get("/api/status").json()["binance"] == "checking"
    owner.worker.do_what_is_due()
    assert signed_in.get("/api/binance").json() == {
        "status": "connected",
        "reason": None,
        "key_type": "ed25519",
        "public_key": None,
        "api_key_last4": "last",
        "restricted_to_address": True,
        "checked_at": f"{clock.now:%Y-%m-%dT%H:%M:%SZ}",
        "account": {
            "connected_at": f"{clock.now:%Y-%m-%dT%H:%M:%SZ}",
            "disconnected_at": None,
            "account_type": None,
            "maker_fee": None,
            "taker_fee": None,
        },
    }
    owner.work()
    account = signed_in.get("/api/binance").json()["account"]
    assert (account["account_type"], account["maker_fee"]) == ("SPOT", "0.001000000000000000")
    assert signed_in.post("/api/binance/key-pair").status_code == 409


def test_connecting_asks_for_a_code(
    signed_in: TestClient, owner: Owner, clock: Clock, person: Person, code: Any
) -> None:
    me = owner.open_account(1)
    keys = {"api_key": me.api_key, "secret": owner.secrets[me.api_key]}

    # The code that was used to sign in does not work a second time.
    refused = signed_in.post("/api/binance/connect", json=keys | {"code": person.code(clock.now)})
    assert refused.status_code == 403
    assert refused.json() == {
        "detail": "That code is wrong or was used already. Wait for the next one, then try it."
    }
    # A copying mistake does not use up a code.
    fresh = code()
    typo = signed_in.post("/api/binance/connect", json=keys | {"api_key": "oops", "code": fresh})
    assert typo.status_code == 409
    assert typo.json()["detail"] == "That is not a Binance API key. Copy it again, without spaces."
    assert owner.count(BinanceCredential) == 0
    done = signed_in.post("/api/binance/connect", json=keys | {"code": fresh})
    assert done.status_code == 202
    again = signed_in.post("/api/binance/connect", json=keys | {"code": code()})
    assert again.json() == {"detail": "The last key is still being checked. Wait a moment."}


def test_too_many_wrong_codes_lock_the_account(
    signed_in: TestClient, owner: Owner, clock: Clock, person: Person, code: Any
) -> None:
    me = owner.open_account(1)
    form = {"api_key": me.api_key, "secret": owner.secrets[me.api_key], "code": "abcdef"}
    answers = [signed_in.post("/api/binance/connect", json=form) for _ in range(5)]
    assert [answer.status_code for answer in answers] == [403] * 4 + [429]
    assert answers[-1].headers["retry-after"] == "60"
    # Also for the right code, and for signing in.
    right = signed_in.post("/api/binance/connect", json=form | {"code": code()})
    assert right.status_code == 429
    assert signed_in.post("/api/session", json=person.form(clock.now)).status_code == 429
    clock.advance(seconds=30)
    assert signed_in.post("/api/binance/connect", json=form | {"code": code()}).status_code == 202


def test_no_answer_ever_contains_a_key(
    signed_in: TestClient, owner: Owner, clock: Clock, only: Only, code: Any
) -> None:
    only("deposits")
    me = owner.open_account(1)
    me.deposit("BTC", "1", clock.now - DAY)
    secret = owner.secrets[me.api_key]
    texts = []
    form = {"api_key": me.api_key, "secret": secret, "code": code()}
    texts.append(signed_in.post("/api/binance/connect", json=form).text)
    owner.worker.do_what_is_due()
    owner.work()
    for form in (
        {"api_key": me.api_key * 9, "code": "1"},
        {"api_key": me.api_key, "code": "x" * 30},
    ):
        answer = signed_in.post("/api/binance/connect", json=form)
        assert answer.status_code == 422
        texts.append(answer.text)
    paths = ("binance", "sync", "portfolio", "problems", "status", "session", "sessions")
    for path in paths:
        answer = signed_in.get(f"/api/{path}")
        assert answer.status_code == 200, path
        texts.append(answer.text)
    everything = "".join(texts)
    for value in (me.api_key, secret, *me.api_key.split(), secret[:20], me.api_key[:20]):
        assert value not in everything
    assert me.api_key[-4:] in everything


def test_disconnecting(
    signed_in: TestClient, owner: Owner, clock: Clock, only: Only, code: Any
) -> None:
    only("deposits")
    me = owner.open_account(1)
    me.deposit("BTC", "1", clock.now - DAY)
    owner.connect(me)
    refused = signed_in.post("/api/binance/disconnect", json={"code": "000000"})
    assert refused.status_code == 403
    assert signed_in.get("/api/binance").json()["status"] == "connected"
    assert signed_in.post("/api/binance/disconnect", json={"code": code()}).status_code == 204
    left = signed_in.get("/api/binance").json()
    assert (left["status"], left["api_key_last4"]) == ("not connected", None)
    assert left["account"]["disconnected_at"] is not None
    # What was read stays, but nothing more is read.
    assert [row["asset"] for row in signed_in.get("/api/portfolio").json()["holdings"]] == ["BTC"]
    assert signed_in.post("/api/sync").status_code == 409
    assert signed_in.get("/api/sync").json()["next_at"] is None
    with owner.database() as db:
        actor = db.scalars(select(AuditEntry.actor).order_by(AuditEntry.id.desc()).limit(1)).one()
    assert actor == "tester"


def test_a_code_is_noted_with_the_session(
    signed_in: TestClient, owner: Owner, clock: Clock, code: Any
) -> None:
    clock.advance(hours=1)
    assert signed_in.post("/api/binance/disconnect", json={"code": code()}).status_code == 204
    with owner.database() as db:
        assert db.scalars(select(UserSession.reauthenticated_at)).one() == clock.now


# --- Reading the history ---


def test_the_progress_of_a_sync(
    signed_in: TestClient, owner: Owner, clock: Clock, only: Only
) -> None:
    only("trades", "orders", "deposits")
    assert signed_in.get("/api/sync").json() == {
        "program_is_running": False,
        "listening": None,
        "run": None,
        "next_at": None,
        "streams": [],
    }
    assert signed_in.post("/api/sync").json() == {"detail": "Binance is not connected."}
    me = owner.open_account(1)
    me.deposit("BTC", "1", clock.now - DAY)
    owner.connect(me)
    report = signed_in.get("/api/sync").json()
    assert report["run"]["status"] == "finished"
    assert report["next_at"] == f"{clock.now + timedelta(hours=1):%Y-%m-%dT%H:%M:%SZ}"
    trades, orders, deposits = report["streams"]
    assert (trades["title"], trades["note"]) == ("Trades", None)
    assert orders["note"].startswith("Only for pairs that you have traded")
    assert deposits == {
        "name": "deposits",
        "title": "Deposits",
        "note": None,
        "status": "finished",
        "steps_done": 5,
        "steps_total": 5,
        "records": 1,
        "read_at": f"{clock.now:%Y-%m-%dT%H:%M:%SZ}",
        "error": None,
    }

    # Whether the pages hear of a trade at once, or only when the balances are compared.
    since = clock.now
    for problem in ("Binance could not be reached.", None):
        show_that_it_runs(owner.database, "listener", since, clock.advance(seconds=5), problem)
        assert signed_in.get("/api/sync").json()["listening"] == {
            "since": f"{since:%Y-%m-%dT%H:%M:%SZ}",
            "problem": problem,
        }

    clock.advance(minutes=1)
    assert signed_in.get("/api/sync").json()["listening"] is None
    for _ in range(2):
        assert signed_in.post("/api/sync").status_code == 202
    waiting = signed_in.get("/api/sync").json()
    assert (waiting["run"]["trigger"], waiting["run"]["status"]) == ("manual", "waiting")
    # The times and counts of the last one stay visible while it waits.
    assert [stream["records"] for stream in waiting["streams"]] == [0, 0, 1]
    assert all(stream["read_at"] for stream in waiting["streams"])


def test_problems_are_listed(signed_in: TestClient, owner: Owner) -> None:
    assert signed_in.get("/api/problems").json() == []
    me = owner.open_account(1)
    me.permissions["enableWithdrawals"] = True
    owner.enter_key(me)
    owner.worker.do_what_is_due()
    (problem,) = signed_in.get("/api/problems").json()
    assert (problem["severity"], problem["event"], problem["reason"]) == (
        "warning",
        "Binance key refused and deleted",
        "This key can do more than read. Switch these off on Binance: Withdrawals.",
    )
    shown = signed_in.get("/api/binance").json()
    assert (shown["status"], shown["reason"]) == ("refused", problem["reason"])


# --- Portfolio ---


def test_nothing_is_shown_before_there_is_an_account(signed_in: TestClient) -> None:
    response = signed_in.get("/api/portfolio")
    assert (response.status_code, response.json()["detail"]) == (409, "Binance is not connected.")
    entry = {"type": "deposit", "occurred_at": "2026-01-01T00:00:00Z"}
    received = {"received": {"asset": "BTC", "amount": "1"}}
    response = signed_in.post("/api/portfolio/entries", json=entry | received)
    assert response.status_code == 409


def test_the_portfolio(signed_in: TestClient, owner: Owner, clock: Clock, only: Only) -> None:
    only("trades", "deposits", "p2p", "simple_earn")
    btc = owner.stand_in.add_pair("BTC", "USDT")
    me = owner.open_account(1)
    me.other_wallets = {"USDⓈ-M Futures": "12.5", "Cross Margin": "0"}
    me.deposit("USDT", "1000", clock.now - 30 * DAY)
    me.deposit("BNB", "3", clock.now - 30 * DAY, walletType=1)
    me.trade(btc, "BUY", "0.01", "40000", clock.now - 20 * DAY)
    me.subscribe("USDT", "100", clock.now - 10 * DAY)
    me.p2p("USDT", "BUY", "7", "10", clock.now - 200 * DAY)
    order = me.order("BTCUSDT", "SELL", "0.004", "90000", clock.now - DAY)
    order["executedQty"] = "0.001"
    me.spot["BTC"] = [me.spot["BTC"][0] / 2, me.spot["BTC"][0] / 2]
    me.deposit("ETH", "2", clock.now - DAY, status=0)

    owner.enter_key(me)
    owner.worker.do_what_is_due()
    before = signed_in.get("/api/portfolio").json()
    assert (before["as_of"], before["compared_at"], before["holdings"]) == (None, None, [])
    owner.work()
    shown = signed_in.get("/api/portfolio").json()
    # The sync does not know any prices. Those come with the figures, right after it.
    names = ("price", "value", "cost", "unrealised", "in_shorts", "shorts_entry")
    unknown = dict.fromkeys(names)
    assert [_plain(row) for row in shown["holdings"]] == [
        {"asset": "BNB", "spot": 0, "funding": 3, "earn": 0, "in_orders": 0, "total": 3} | unknown,
        {"asset": "BTC", "spot": 0.01, "funding": 0, "earn": 0, "in_orders": 0.005, "total": 0.01}
        | unknown,
        {"asset": "USDT", "spot": 500, "funding": 7, "earn": 100, "in_orders": 0, "total": 607}
        | unknown,
    ]
    assert [_plain(row) for row in shown["open_orders"]] == [
        {
            "symbol": "BTCUSDT",
            "side": "SELL",
            "type": "LIMIT",
            "price": 90000,
            "stop_price": 0,
            "quantity": 0.004,
            "executed_quantity": 0.001,
            "placed_at": f"{clock.now - DAY:%Y-%m-%dT%H:%M:%SZ}",
        }
    ]
    assert [_plain(row) for row in shown["other_wallets"]] == [
        {"name": "USDⓈ-M Futures", "value_usdt": 12.5}
    ]
    assert shown["coins_that_add_up"] == 2
    assert [_plain(row) for row in shown["differences"]] == [
        {
            "asset": "USDT",
            "ledger_amount": 600,
            "binance_amount": 607,
            "difference": 7,
            "explanation": "Something that came in is missing. It may be from a time that "
            "Binance cannot supply.",
        }
    ]
    assert [(row["title"], row["reason"]) for row in shown["open_records"]] == [
        ("Deposits", "A deposit of 2 ETH is not final yet.")
    ]
    (gap,) = shown["gaps"]
    assert (gap["title"], gap["pairs"], gap["after"]) == ("P2P trades", [], "2017-07-14T00:00:00Z")
    assert shown["by_hand"] == []


def _plain(row: dict[str, str | None]) -> dict[str, object]:
    """Amounts as numbers, to make the expectations above readable. The API sends exact text."""

    def value(name: str, text: str | None) -> object:
        words = {"asset", "symbol", "side", "type", "placed_at", "name", "explanation"}
        if text is None:
            return None
        assert isinstance(text, str), f"{name} was sent as a number, which can lose digits"
        return text if name in words else float(text)

    return {name: value(name, text) for name, text in row.items()}


def test_an_entry_by_hand(signed_in: TestClient, owner: Owner, clock: Clock, only: Only) -> None:
    only("p2p", "deposits")
    me = owner.open_account(1)
    me.p2p("USDT", "BUY", "7", "10", clock.now - 200 * DAY)
    owner.connect(me)
    assert len(signed_in.get("/api/portfolio").json()["differences"]) == 1
    entry = {
        "type": "deposit",
        "occurred_at": "2025-08-14T19:00:00+10:00",
        "received": {"asset": " usdt ", "amount": "7"},
        "note": "  Bought from a friend  ",
    }
    assert signed_in.post("/api/portfolio/entries", json=entry).status_code == 201
    shown = signed_in.get("/api/portfolio").json()
    assert shown["differences"] == []
    (added,) = shown["by_hand"]
    assert added == {
        "id": added["id"],
        "type": "deposit",
        "occurred_at": "2025-08-14T09:00:00Z",
        "note": "Bought from a friend",
        "amounts": [{"asset": "USDT", "amount": "7.000000000000000000"}],
    }
    convert = {
        "type": "convert",
        "occurred_at": "2025-09-01T00:00:00Z",
        "received": {"asset": "BTC", "amount": "1"},
        "given": {"asset": "USDT", "amount": "3"},
    }
    assert signed_in.post("/api/portfolio/entries", json=convert).status_code == 201
    shown = signed_in.get("/api/portfolio").json()
    # The latest first.
    assert [_plain(item) for item in shown["by_hand"][0]["amounts"]] == [
        {"asset": "BTC", "amount": 1},
        {"asset": "USDT", "amount": -3},
    ]
    assert {row["asset"] for row in shown["differences"]} == {"BTC", "USDT"}

    for row in shown["by_hand"]:
        assert signed_in.delete(f"/api/portfolio/entries/{row['id']}").status_code == 204
        assert signed_in.delete(f"/api/portfolio/entries/{row['id']}").status_code == 404
    assert signed_in.get("/api/portfolio").json()["by_hand"] == []
    with owner.database() as db:
        events = list(db.scalars(select(AuditEntry.event).order_by(AuditEntry.id)))
        from_binance = db.scalars(select(Transaction.id)).all()
    assert events[-4:] == ["Entry added by hand"] * 2 + ["Entry added by hand was removed"] * 2
    # What came from Binance cannot be removed here.
    for number in from_binance:
        assert signed_in.delete(f"/api/portfolio/entries/{number}").status_code == 404


@pytest.mark.parametrize(
    "change",
    [
        {"type": "trade"},
        {"occurred_at": "2025-08-14T09:00:00"},
        {"occurred_at": "2017-01-01T00:00:00Z"},
        {"occurred_at": "2027-01-01T00:00:00Z"},
        {"received": None},
        {"given": {"asset": "BTC", "amount": "1"}},
        {"type": "withdrawal"},
        {"type": "convert"},
        {"received": {"asset": "", "amount": "1"}},
        {"received": {"asset": "B T C", "amount": "1"}},
        {"received": {"asset": "BTC", "amount": "0"}},
        {"received": {"asset": "BTC", "amount": "-1"}},
        {"received": {"asset": "BTC", "amount": "NaN"}},
        {"received": {"asset": "BTC", "amount": "1e30"}},
        {"received": {"asset": "BTC", "amount": "0.0000000000000000001"}},
        {"note": "x" * 301},
    ],
)
def test_entries_that_make_no_sense(
    signed_in: TestClient, owner: Owner, only: Only, change: dict[str, Any]
) -> None:
    only("deposits")
    owner.connect(owner.open_account(1))
    entry = {
        "type": "deposit",
        "occurred_at": "2025-08-14T09:00:00Z",
        "received": {"asset": "BTC", "amount": "1"},
    }
    assert signed_in.post("/api/portfolio/entries", json=entry | change).status_code == 422
    assert owner.count(Transaction) == 0


# --- The line between the two programs ---


def test_the_web_api_has_no_code_that_contacts_binance_or_opens_a_key() -> None:
    """Looks at everything that is loaded when the web API starts."""
    program = """
import inspect, sys
import app.api.main
loaded = sorted(name for name in sys.modules if name.split(".")[0] == "app")
print(*loaded)
web_clients = {"httpx", "httpx2", "requests", "urllib3", "aiohttp"}
print(*(web_clients & sys.modules.keys()))
for name in loaded:
    if name in ("app.core.sealing", "app.core.settings"):
        continue
    source = inspect.getsource(sys.modules[name]) if sys.modules[name].__file__ else ""
    for word in ("unseal", "load_worker_settings", "WorkerSettings", "WORKER_ENV_FILE"):
        if word in source:
            print(name, word)
"""
    answer = subprocess.run(  # noqa: S603
        [sys.executable, "-c", program], capture_output=True, text=True, check=True
    )
    loaded, web_clients, *problems = answer.stdout.splitlines()
    assert "app.portfolio.connection" in loaded.split()
    assert not {"app.binance.client", "app.portfolio.worker", "app.portfolio.checks"} & {
        *loaded.split()
    }
    assert web_clients == ""
    assert problems == []
