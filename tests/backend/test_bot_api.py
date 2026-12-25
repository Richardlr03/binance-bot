"""The pages about the bot through the web API, with the engine doing its part in between."""

# mypy: disable-error-code="comparison-overlap"
# Otherwise every whole number would have to be written as a Decimal.

from collections import Counter
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.engine.models import RiskSettings, StrategyVersion
from app.risk.form import as_entered
from app.strategies.interface import Signal, Snapshot
from app.strategies.process import StrategyProblem
from bot import SHORT, WIDE, Bot, close
from conftest import Dashboard, sign_in

D = Decimal
LONG = Signal.open_long(
    "goes up", stop_loss=45000, take_profit=60000, indicators={"average": 49_800.5}
)
LIMITS: dict[str, Any] = {
    "allocation_per_trade": "10",
    "max_per_coin": "50",
    "max_exposure": "80",
    "min_cash_reserve": "100",
    "max_open_positions": "3",
    "max_daily_loss": "5",
    "risk_per_trade": "2",
    "max_slippage": "1",
    "default_stop_loss": "10",
    "default_take_profit": "20",
    "protected": {"BTC": "0.5"},
}


@pytest.fixture
def running(dashboard: Dashboard) -> Dashboard:
    """With wide limits and the strategy "A", which runs every hour for BTC."""
    bot = dashboard.bot
    bot.set_limits()
    bot.add_strategy()
    bot.start()
    return dashboard


def close_two_and_open_a_short(seen: Snapshot) -> list[Signal]:
    return [*(Signal.close("enough", each) for each in seen.open_positions[:2]), SHORT]


def form(bot: Bot, **changes: Any) -> dict[str, Any]:
    return {
        "file": "scripted",
        "name": "Follower",
        "parameters": {"name": "Follower"},
        "run_every": "1h",
        "pairs": ["BTCUSDT"],
        "code_hash": bot.scripted.sources().code_hash("scripted"),
        "budget": None,
        "risk_limits": {},
    } | changes


# --- Before anything is set up ---


def test_nothing_is_there_yet(signed_in: TestClient) -> None:
    """This one is about your real account, which this computer never trades with."""
    bot = signed_in.get("/api/bot").json()
    assert (bot["status"], bot["money"], bot["signals"], bot["orders"]) == ("stopped", None, [], [])
    assert bot["open"] == {"longs": 0, "shorts": 0, "unrealised": "0"}
    assert bot["why_not_start"] == "On this computer, the bot only trades in Demo Trading."
    assert signed_in.get("/api/strategies").json()["strategies"] == []
    risk = signed_in.get("/api/risk").json()
    assert (risk["limits"], risk["in_money"], risk["coins"]) == (None, None, [])
    assert signed_in.get("/api/pairs").json() == {"symbols": [], "coins_for_shorts": {}}
    for path in ("positions", "positions/closed", "orders", "runs/1", "runs?strategy=1"):
        assert signed_in.get(f"/api/bot/{path}").status_code == 409


def test_only_you_can_see_and_change_anything(client: TestClient) -> None:
    for method, path in [
        ("GET", "/api/bot"),
        ("GET", "/api/bot/log"),
        ("GET", "/api/bot/orders"),
        ("GET", "/api/bot/runs"),
        ("GET", "/api/bot/runs/1"),
        ("GET", "/api/bot/positions"),
        ("GET", "/api/bot/positions/closed"),
        ("GET", "/api/strategies"),
        ("GET", "/api/risk"),
        ("GET", "/api/analytics/strategies"),
        ("POST", "/api/bot/start"),
        ("POST", "/api/bot/stop"),
        ("POST", "/api/bot/emergency-stop"),
        ("POST", "/api/bot/emergency-stop/lift"),
        ("POST", "/api/strategies"),
        ("PUT", "/api/strategies/1"),
        ("DELETE", "/api/strategies/1"),
        ("POST", "/api/strategies/1/switch"),
        ("POST", "/api/strategies/1/pairs/BTCUSDT/switch"),
        ("PUT", "/api/risk"),
    ]:
        assert client.request(method, path, json={}).status_code == 401, path


# --- Starting and stopping ---


def test_starting_and_stopping(dashboard: Dashboard) -> None:
    bot, code = dashboard.bot, dashboard.code
    assert dashboard.get("/bot")["why_not_start"] == (
        "Set your limits on the Risk management page first."
    )
    status, why = dashboard.refused("POST", "/bot/start", {"code": code()})
    assert (status, why) == (409, "Set your limits on the Risk management page first.")
    bot.set_limits()
    bot.clock.advance(minutes=5)
    assert dashboard.get("/bot")["why_not_start"] == (
        "The engine is not running, so nothing can start."
    )
    bot.show_that_it_runs()
    assert dashboard.get("/bot")["why_not_start"] is None

    assert dashboard.refused("POST", "/bot/start", {"code": "000000"})[0] == 403
    assert bot.state().status == "stopped"
    dashboard.send("POST", "/bot/start", {"code": code()})
    assert dashboard.get("/bot")["status"] == "starting"
    bot.round()
    now = dashboard.get("/bot")
    assert (now["status"], now["trouble"], now["program_is_running"]) == ("running", None, True)
    assert (now["money"]["free"], now["money"]["equity"]) == ("10000", "10000")
    assert (now["changed_by"], now["started_at"]) != (None, None)
    assert dashboard.refused("POST", "/bot/start", {"code": code()})[0] == 409

    dashboard.send("POST", "/bot/stop")
    stopped = dashboard.get("/bot")
    assert (stopped["status"], stopped["reason"], stopped["changed_by"]) == (
        "stopped",
        "You stopped it.",
        "tester",
    )


def test_the_emergency_stop(running: Dashboard) -> None:
    bot = running.bot
    bot.run(LONG)
    assert len(bot.placed()) == 2
    running.send("POST", "/bot/emergency-stop")
    assert running.get("/bot")["status"] == "emergency stop"
    bot.round()
    # What protects your coins stays.
    assert len(bot.placed()) == 2
    status, why = running.refused("POST", "/bot/start", {"code": running.code()})
    assert (status, why) == (409, "Lift the emergency stop first.")
    assert running.refused("POST", "/bot/emergency-stop/lift", {"code": "000000"})[0] == 403
    assert bot.state().status == "emergency stop"
    running.send("POST", "/bot/emergency-stop/lift", {"code": running.code()})
    assert running.get("/bot")["status"] == "stopped"
    events = [entry["event"] for entry in running.get("/bot/log")["entries"]]
    assert events[:2] == ["Emergency stop lifted", "Emergency stop"]


def test_disconnecting_stops_the_bot(running: Dashboard) -> None:
    running.bot.run(LONG)
    running.send("POST", "/binance/disconnect", {"code": running.code()})
    now = running.get("/bot")
    assert (now["status"], now["reason"]) == ("stopped", "You disconnected Binance.")
    assert now["why_not_start"] == "Connect Demo Trading on the Settings page first."
    sent = len(running.bot.sent())
    running.bot.round(hours=1)
    assert len(running.bot.sent()) == sent


def test_after_a_reset_of_your_virtual_funds(running: Dashboard) -> None:
    """Binance forgets every order and coin then."""
    bot = running.bot
    bot.me.spot["BTC"][0] = D("0.5")
    bot.run([LONG, SHORT])
    bot.exchange.reset(bot.me, USDT="5000")
    status, why = running.refused("POST", "/portfolio/start-again")
    assert (status, why) == (409, "Stop the bot first. Then your history can start again.")
    running.send("POST", "/bot/stop")
    running.send("POST", "/portfolio/start-again")
    for position in bot.positions():
        assert (position.remaining, position.realised_pnl) == (0, 0)
        assert position.closed_at is not None
    assert [part.kind for part in bot.closes()] == ["reset", "reset"]
    assert {order.status for order in bot.orders("stop-loss") + bot.orders("take-profit")} == {
        "cancelled"
    }
    assert running.get("/bot")["money"] is None
    bot.owner.work()
    bot.round()
    bot.press_start()
    bot.round()
    now = running.get("/bot")
    assert (now["status"], now["money"]["equity"], now["money"]["for_shorts"]) == (
        "running",
        "5000",
        "0",
    )
    assert now["open"] == {"longs": 0, "shorts": 0, "unrealised": "0"}
    assert bot.decision(bot.run(LONG)).approved
    # The old positions are still in the list, next to the new one.
    kinds = Counter(row["purpose"] for row in running.get("/bot/orders")["rows"])
    assert kinds == {"open": 3, "stop-loss": 3, "take-profit": 3}
    assert running.get("/bot/positions/closed")["total"] == 2


# --- Limits ---


def test_your_limits(dashboard: Dashboard) -> None:
    bot, code = dashboard.bot, dashboard.code
    response = dashboard.client.put("/api/risk", json={"limits": {}})
    assert response.status_code == 422
    assert set(response.json()["problems"]) == {
        name
        for name in LIMITS
        if name not in ("default_stop_loss", "default_take_profit", "protected")
    }
    status, why = dashboard.refused("PUT", "/risk", {"limits": LIMITS})
    assert status == 428
    assert "authenticator" in why
    assert dashboard.refused("PUT", "/risk", {"limits": LIMITS, "code": "000000"})[0] == 403
    assert dashboard.get("/risk")["limits"] is None
    dashboard.send("PUT", "/risk", {"limits": LIMITS, "code": code()})
    assert dashboard.get("/risk")["limits"] == LIMITS

    # Tighter works without a code, looser does not.
    tighter = LIMITS | {"max_daily_loss": "3", "protected": {"BTC": "1", "ETH": "2"}}
    dashboard.send("PUT", "/risk", {"limits": tighter})
    assert dashboard.get("/risk")["limits"] == tighter
    assert dashboard.refused("PUT", "/risk", {"limits": LIMITS})[0] == 428
    # Saving the same again changes nothing.
    dashboard.send("PUT", "/risk", {"limits": tighter})
    assert len(bot.all(RiskSettings)) == 2
    [first, second] = bot.log("Limits set") + bot.log("Limits changed")
    assert first.details["max_per_coin"] == {"before": None, "after": "50"}
    assert second.details == {
        "max_daily_loss": {"before": "5", "after": "3"},
        "protected": {"before": {"BTC": "0.5"}, "after": {"BTC": "1", "ETH": "2"}},
    }


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"max_per_coin": "101"}, "max_per_coin"),
        ({"max_open_positions": "1.5"}, "max_open_positions"),
        ({"min_cash_reserve": "-1"}, "min_cash_reserve"),
        ({"default_stop_loss": "100"}, "default_stop_loss"),
        ({"protected": {"NOTACOIN": "1"}}, "protected.NOTACOIN"),
        ({"protected": {"BTC": "much"}}, "protected.BTC"),
    ],
)
def test_a_wrong_limit_is_explained_next_to_its_field(
    dashboard: Dashboard, change: dict[str, Any], field: str
) -> None:
    code = dashboard.code()
    body = {"limits": LIMITS | change, "code": code}
    response = dashboard.client.put("/api/risk", json=body)
    assert response.status_code == 422
    assert list(response.json()["problems"]) == [field]
    # The code was not used up by this.
    dashboard.send("PUT", "/risk", {"limits": LIMITS, "code": code})


def test_how_much_of_each_limit_is_used(running: Dashboard) -> None:
    bot = running.bot
    bot.set_limits(max_exposure=D("0.5"), max_daily_loss=D("0.05"))
    bot.add_strategy("B", budget="1500")
    bot.run(LONG, name="B")
    bot.exchange.move("BTCUSDT", "49000")
    bot.round(minutes=1)
    seen = running.get("/risk")
    [btc] = seen["coins"]
    assert (btc["coin"], btc["counts"]) == ("BTC", True)
    assert D(btc["value"]) == D(seen["exposure"]) == D("0.01976022") * 49000
    assert D(seen["equity"]) == D(seen["free"]) + D(seen["exposure"])
    money = {name: round(D(value)) for name, value in seen["in_money"].items()}
    assert money == {
        # Of the USDT that is left.
        "allocation_per_trade": 901,
        "max_per_coin": 9979,
        "max_exposure": 4990,
        "risk_per_trade": 9979,
        "max_daily_loss": 500,
    }
    assert D(seen["today"]["result"]) == D(seen["equity"]) - 10000
    assert D(seen["today"]["worst_loss"]) == 10000 - D(seen["equity"])
    assert seen["today"]["limit_hit_at"] is None
    assert [(row["strategy"], row["budget"], row["used"]) for row in seen["budgets"]] == [
        ("B", "1500", "989")
    ]
    assert D(running.get("/bot")["result_today"]) == D(seen["equity"]) - 10000


def test_how_much_of_each_limit_a_short_uses(running: Dashboard) -> None:
    bot = running.bot
    bot.set_limits(protected={"BTC": D("0.1")})
    bot.me.spot["BTC"][0] = D("0.5")
    bot.add_strategy("B", budget="1500")
    bot.run(SHORT, name="B")
    bot.exchange.move("BTCUSDT", "49000")
    bot.round(minutes=1)
    seen = running.get("/risk")
    [btc] = seen["coins"]
    # What it sold still counts, because it will buy it back.
    [short] = bot.positions()
    assert short.quantity == D("0.03")
    assert D(btc["value"]) == D(seen["exposure"]) == D("0.5") * 49000
    assert D(btc["shorts"]) == short.quantity * 49000
    # You only have the rest of them.
    assert D(seen["equity"]) == bot.me.total("USDT") + D("0.47") * 49000
    # This much is left when it is bought back at its stop-loss, one percent worse than that.
    assert D(seen["for_shorts"]) == D("0.03004") * 55000 * D("1.01")
    assert D(seen["free"]) == bot.me.total("USDT") - D(seen["for_shorts"])
    assert [(row["strategy"], row["budget"]) for row in seen["budgets"]] == [("B", "1500")]
    assert D(seen["budgets"][0]["used"]) == short.entry_usdt
    money = running.get("/bot")["money"]
    assert (money["for_shorts"], money["exposure"]) == (seen["for_shorts"], seen["exposure"])


# --- Strategies ---


def test_the_form_shows_which_coins_shorts_could_sell(running: Dashboard) -> None:
    bot = running.bot

    def coins() -> dict[str, str]:
        bot.owner.sync()
        found: dict[str, str] = running.get("/pairs")["coins_for_shorts"]
        return found

    assert coins() == {}
    mine = bot.me.spot["BTC"]
    mine[0] = D("0.5")
    assert coins() == {"BTCUSDT": "0.5"}
    # Coins of a long are not for shorts.
    bot.run(LONG)
    assert (coins(), len(bot.positions())) == ({"BTCUSDT": "0.5"}, 1)
    # Those in an order of your own are not either. A long can have a rest that is too small for its
    # stop-loss, so this is not exact.
    before = list(mine)
    mine[:] = before[0] - D("0.3"), before[1] + D("0.3")
    assert D(coins()["BTCUSDT"]) == pytest.approx(D("0.2"), abs=D("0.00001"))
    mine[:] = before
    # This long has no stop-loss that waits on Binance.
    bot.run(Signal.open_long("goes up"))
    assert (coins(), len(bot.positions())) == ({"BTCUSDT": "0.5"}, 2)
    bot.set_limits(protected={"BTC": D("0.1")})
    assert coins() == {"BTCUSDT": "0.4"}
    bot.set_limits(protected={"BTC": D(1)})
    assert coins() == {}


def test_a_strategy_from_its_file_to_deleting_it(dashboard: Dashboard) -> None:
    bot = dashboard.bot
    bot.set_limits()
    found = dashboard.get("/strategies")
    [file] = found["files"]
    assert (file["name"], file["description"], file["error"]) == (
        "scripted",
        "Follows a script",
        None,
    )
    assert [field["name"] for field in file["fields"]] == ["name"]
    assert dashboard.get("/pairs")["symbols"] == ["BNBUSDT", "BTCUSDT", "ETHUSDT"]

    wrong = form(bot, name=" ", parameters={}, run_every="7h", pairs=["DOGEUSDT"], budget="-5")
    wrong["risk_limits"] = {"max_per_coin": "200"}
    response = dashboard.client.post("/api/strategies", json=wrong)
    assert response.status_code == 422
    assert set(response.json()["problems"]) == {
        "name",
        "run_every",
        "budget",
        "pairs",
        "parameters.name",
        "risk_limits.max_per_coin",
    }
    made = dashboard.send("POST", "/strategies", form(bot, budget="500"))
    bot.strategies["Follower"] = made["id"]
    [strategy] = dashboard.get("/strategies")["strategies"]
    assert (strategy["status"], strategy["version"], strategy["budget"]) == ("paused", 1, "500")
    assert strategy["next_run_at"] is None
    dashboard.send("POST", f"/strategies/{made['id']}/switch", {"enabled": True})
    bot.start()
    [strategy] = dashboard.get("/strategies")["strategies"]
    assert strategy["next_run_at"] == bot.next_run().replace(second=0, microsecond=0).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )

    bot.run(LONG, name="Follower")
    [strategy] = dashboard.get("/strategies")["strategies"]
    assert (strategy["open_longs"], strategy["open_shorts"]) == (1, 0)
    assert 490 < D(strategy["used"]) <= 500
    [pair] = strategy["pairs"]
    assert (pair["symbol"], pair["coin"], pair["enabled"]) == ("BTCUSDT", "BTC", True)
    assert pair["last_run"]["signals"] == [
        {"kind": "open long", "side": "long", "reason": "goes up"}
    ]
    assert pair["last_run"]["error"] is None
    assert dashboard.refused("DELETE", f"/strategies/{made['id']}")[0] == 409

    dashboard.send("POST", f"/strategies/{made['id']}/pairs/BTCUSDT/switch", {"enabled": False})
    runs = len(bot.scripted.seen)
    bot.until(bot.next_run())
    bot.round()
    assert len(bot.scripted.seen) == runs
    dashboard.send("POST", f"/strategies/{made['id']}/pairs/BTCUSDT/switch", {"enabled": True})
    bot.run(close(0), name="Follower")
    dashboard.send("POST", f"/strategies/{made['id']}/switch", {"enabled": False})
    dashboard.send("DELETE", f"/strategies/{made['id']}")
    assert dashboard.get("/strategies")["strategies"] == []
    assert dashboard.get("/bot/orders", strategy=made["id"])["total"] == 4


def test_changing_a_strategy(running: Dashboard) -> None:
    bot = running.bot
    number = bot.strategies["A"]
    path = f"/strategies/{number}"
    same = form(bot, name="A", parameters={"name": "A"})
    del same["file"]
    running.send("PUT", path, same)
    assert len(bot.all(StrategyVersion)) == 1
    # A budget and an own limit only take something away.
    tighter = same | {"budget": "800", "risk_limits": {"max_per_coin": "20"}}
    running.send("PUT", path, tighter)
    [strategy] = running.get("/strategies")["strategies"]
    assert (strategy["version"], strategy["budget"]) == (2, "800")
    assert strategy["risk_limits"] == {"max_per_coin": "20"}
    for looser in (
        tighter | {"budget": "900"},
        tighter | {"budget": None},
        tighter | {"risk_limits": {}},
        tighter | {"risk_limits": {"max_per_coin": "30"}},
    ):
        assert running.refused("PUT", path, looser)[0] == 428
    running.send("PUT", path, same | {"code": running.code()})
    assert running.get("/strategies")["strategies"][0]["budget"] is None
    [created, *changes] = bot.log("Strategy created") + bot.log("Strategy changed")
    assert created.details["strategy"] == "A"
    assert changes[0].details == {
        "strategy": "A",
        "budget in USDT": {"before": None, "after": "800"},
        "own limit: max_per_coin": {"before": None, "after": "0.2"},
    }

    # A form that was opened before the file changed would accept code that nobody looked at.
    bot.scripted.files["scripted"] = b"second version"
    bot.round(seconds=15)
    [strategy] = running.get("/strategies")["strategies"]
    assert strategy["code_changed"]
    assert strategy["problem"] is not None
    assert running.refused("PUT", path, same)[0] == 409
    running.send("PUT", path, form(bot, name="A", parameters={"name": "A"}))
    bot.round(seconds=15)
    [strategy] = running.get("/strategies")["strategies"]
    assert (strategy["code_changed"], strategy["problem"]) == (False, None)


# --- What it did, and why ---


def test_one_screen_tells_everything_about_an_order(running: Dashboard) -> None:
    bot = running.bot
    run = bot.run(LONG)
    bot.exchange.move("BTCUSDT", "61000")
    bot.round(minutes=1)
    seen = running.get(f"/bot/runs/{run.id}")
    assert (seen["strategy"], seen["file"], seen["version"], seen["symbol"]) == (
        "A",
        "scripted",
        1,
        "BTCUSDT",
    )
    assert seen["error"] is None
    assert seen["market"]["ask"] == "50000"
    [signal] = seen["signals"]
    assert (signal["kind"], signal["side"], signal["reason"]) == ("open long", "long", "goes up")
    assert signal["request"] == {"stop_loss": "45000", "take_profit": "60000"}
    assert signal["indicators"] == {"average": 49800.5}
    decision = signal["decision"]
    assert (decision["approved"], decision["limiting_rule"]) == (True, "Allocation per trade")
    rules = {check["rule"]: check for check in decision["checks"]}
    assert {"Allocation per trade", "Maximum per coin", "Maximum exposure"} <= set(rules)
    assert all(check["ok"] for check in rules.values())

    order = signal["order"]
    assert (order["purpose"], order["side"], order["status"]) == ("open", "buy", "filled")
    assert (order["quantity"], order["executed_quantity"]) == ("0.01978", "0.01978")
    assert (order["balance_before"], order["balance_after"]) == ("10000", "9011")
    assert (order["value"], order["average_price"], order["fees"]) == ("989", "50000", "0.989")
    assert order["client_order_id"].startswith("bnbot-")
    assert [step["status"] for step in order["steps"]] == ["sending", "filled"]
    [trade] = order["trades"]
    assert (trade["price"], trade["fee"], trade["fee_asset"]) == ("50000", "0.00001978", "BTC")

    long = signal["position"]
    assert (long["side"], long["opened_by"]) == ("long", run.id)
    assert (long["quantity"], long["remaining"]) == ("0.01976022", "0")
    # The price without the fee, and everything that was paid.
    assert (long["entry_price"], long["entry"]) == ("50000", "989")
    assert (long["stop_loss"], long["take_profit"]) == ("45000", "60000")
    assert D(long["result"]) > 190
    assert {each["purpose"]: each["status"] for each in signal["exits"]} == {
        "stop-loss": "cancelled",
        "take-profit": "filled",
    }
    sold, _ = signal["closes"]
    assert (sold["kind"], sold["closed_by"]) == ("take-profit", None)
    assert D(long["result"]) == sum(D(part["result"]) for part in signal["closes"])
    assert D(long["fees"]) == D("0.989") + D(sold["fee"])

    # The log leads here from all three of its orders.
    told = [e for e in running.get("/bot/log")["entries"] if e["event"].startswith("Order ")]
    assert {(e["event"], e["details"]["purpose"]) for e in told} == {
        ("Order filled", "open a long"),
        ("Order filled", "take-profit of a long"),
        ("Order cancelled", "stop-loss of a long"),
    }
    assert {(e["run_id"], e["details"]["strategy"]) for e in told} == {(run.id, "A")}
    assert running.refused("GET", "/bot/runs/999999")[0] == 404


def test_one_screen_tells_everything_about_a_rejection(running: Dashboard) -> None:
    bot = running.bot
    bot.set_limits(min_cash_reserve=D(9999))
    run = bot.run(LONG)
    [signal] = running.get(f"/bot/runs/{run.id}")["signals"]
    decision = signal["decision"]
    assert not decision["approved"]
    failed = [check["rule"] for check in decision["checks"] if not check["ok"]]
    assert decision["limiting_rule"] == "Minimum cash reserve"
    assert "Binance's smallest order" in failed
    assert decision["explanation"] == (
        "Too small for Binance: worth 0.50 USDT, and the minimum is 5.00 USDT. "
        "Your cash reserve leaves only 1.00 USDT."
    )
    assert (signal["order"], signal["position"], signal["exits"], signal["closes"]) == (
        None,
        None,
        [],
        [],
    )
    [row] = running.get("/bot/orders")["rows"]
    assert (row["purpose"], row["side"], row["order"]) == ("open", "long", None)
    assert (row["refusal"], row["run_id"]) == (decision["explanation"], run.id)
    [entry] = [e for e in running.get("/bot/log")["entries"] if e["event"] == "Signal rejected"]
    assert entry["run_id"] == run.id


def test_one_screen_tells_everything_about_a_short(running: Dashboard) -> None:
    bot = running.bot
    bot.me.spot["BTC"][0] = D("0.2")
    run = bot.run(SHORT)
    [signal] = running.get(f"/bot/runs/{run.id}")["signals"]
    assert (signal["kind"], signal["side"]) == ("open short", "short")
    order, short = signal["order"], signal["position"]
    assert (order["purpose"], order["side"], order["value"]) == ("open", "sell", "1000")
    assert (order["balance_before"], order["balance_after"]) == ("10000", "10999")
    assert (short["side"], short["quantity"], short["entry_price"]) == ("short", "0.02", "50000")
    # What selling it brought, after the fee.
    assert (short["entry"], short["fees"], short["protection"]) == ("999", "1", "placed")
    assert {(each["purpose"], each["side"], each["quantity"]) for each in signal["exits"]} == {
        ("stop-loss", "buy", "0.02003"),
        ("take-profit", "buy", "0.02003"),
    }
    assert signal["closes"] == []

    bot.exchange.move("BTCUSDT", "40000")
    bot.round(minutes=1)
    [signal] = running.get(f"/bot/runs/{run.id}")["signals"]
    [part] = signal["closes"]
    assert (part["kind"], part["quantity"], part["entry"]) == ("take-profit", "0.02", "999")
    assert (part["exit"], round(D(part["result"]), 2)) == ("800", D("198.20"))
    assert signal["position"]["result"] == part["result"]
    assert signal["position"]["closed_at"] is not None


def test_a_run_that_closes_and_opens(running: Dashboard) -> None:
    """Every signal has its own checks, its own order and its own position."""
    bot = running.bot
    bot.me.spot["BTC"][0] = D("0.2")
    first, second = bot.run(LONG), bot.run(LONG)
    bot.run(LONG)
    last = bot.run(close_two_and_open_a_short)
    seen = running.get(f"/bot/runs/{last.id}")
    assert [position["side"] for position in seen["market"]["open_positions"]] == ["long"] * 3
    one, two, three = seen["signals"]
    assert [(each["kind"], each["side"]) for each in (one, two, three)] == [
        ("close", "long"),
        ("close", "long"),
        ("open short", "short"),
    ]
    assert [each["position"]["opened_by"] for each in (one, two, three)] == [
        first.id,
        second.id,
        last.id,
    ]
    assert one["request"] == {"position": one["position"]["id"], "fraction": "1"}
    for each in (one, two):
        assert (each["order"]["purpose"], each["order"]["side"]) == ("close", "sell")
        assert [part["closed_by"] for part in each["closes"]] == [last.id]
        assert each["closes"][0]["result"] == each["order"]["result"] == each["position"]["result"]
        assert each["exits"] == []
    # And from the first run there is a way to the last one.
    [signal] = running.get(f"/bot/runs/{first.id}")["signals"]
    # What was too small to sell has no order.
    assert [(part["kind"], part["closed_by"]) for part in signal["closes"]] == [
        ("signal", last.id),
        ("leftover", None),
    ]
    [row] = [row for row in running.get("/bot")["signals"] if row["id"] == last.id]
    assert [(each["kind"], each["refusal"]) for each in row["signals"]] == [
        ("close", None),
        ("close", None),
        ("open short", None),
    ]


def test_the_list_of_orders_and_its_filters(running: Dashboard) -> None:
    bot = running.bot
    bot.add_strategy("B", pairs=["ETHUSDT"])
    bot.run(LONG)
    bot.run(Signal.open_long("cheap", stop_loss=3000), "ETHUSDT", "B")
    bot.run(close(0))
    refused = bot.run(SHORT)
    everything = running.get("/bot/orders")
    assert (everything["total"], everything["page_size"]) == (6 + 1, 50)
    times = [row["at"] for row in everything["rows"]]
    assert times == sorted(times, reverse=True)
    assert everything["rows"][0]["run_id"] == refused.id
    assert {row["side"] for row in everything["rows"][1:]} == {"long"}

    def purposes(**wanted: Any) -> list[str]:
        return sorted(row["purpose"] for row in running.get("/bot/orders", **wanted)["rows"])

    assert purposes(symbol="ETHUSDT") == ["open", "stop-loss"]
    assert purposes(strategy=bot.strategies["B"]) == ["open", "stop-loss"]
    assert purposes(kind="close") == ["close"]
    assert purposes(kind="stop-loss") == ["stop-loss", "stop-loss"]
    assert purposes(kind="open long") == ["open", "open"]
    assert purposes(kind="open short") == ["open"]
    assert purposes(outcome="rejected") == ["open"]
    assert purposes(outcome="filled") == ["close", "open", "open"]
    assert purposes(outcome="open") == ["stop-loss"]
    assert purposes(outcome="not filled") == ["stop-loss", "take-profit"]
    moment = bot.orders("close")[0].created_at.isoformat()
    assert purposes(since=moment) == ["close", "open"]
    assert len(purposes(until=moment)) == 5
    assert running.get("/bot/orders", page=2)["rows"] == []
    now = running.get("/bot")
    assert [row["purpose"] for row in now["orders"]] == ["close", "open", "open"]
    assert [each["reason"] for row in now["signals"] for each in row["signals"]] == [
        "goes down",
        "enough",
        "cheap",
        "goes up",
    ]


def test_the_runs_of_a_strategy(running: Dashboard) -> None:
    bot = running.bot
    number = bot.strategies["A"]
    bot.run(LONG)
    bot.run(Signal.hold("nothing to do", {"average": 1}))
    bot.run(StrategyProblem("It divided by zero."))
    seen = running.get("/bot/runs", strategy=number)
    assert seen["total"] == 3
    kinds = [([each["kind"] for each in row["signals"]], row["error"]) for row in seen["rows"]]
    assert kinds == [([], "It divided by zero."), (["hold"], None), (["open long"], None)]
    assert seen["rows"][2]["signals"][0]["order"]["status"] == "filled"
    assert running.get("/bot/runs", strategy=number, kind="signals")["total"] == 1
    assert running.get("/bot/runs", strategy=number, kind="problems")["total"] == 1
    assert running.get("/bot/runs", strategy=number, symbol="ETHUSDT")["total"] == 0
    [strategy] = running.get("/strategies")["strategies"]
    assert strategy["pairs"][0]["last_run"]["error"] == "It divided by zero."
    assert strategy["pairs"][0]["last_run"]["signals"] == []


def test_the_open_positions(running: Dashboard) -> None:
    bot = running.bot
    bot.me.set_funds(USDT="10000", ETH="1")
    bot.owner.sync(minutes=10)
    bot.add_strategy("B", pairs=["ETHUSDT"])
    first = bot.run(LONG)
    bot.run(Signal.open_long("lower", stop_loss=40000))
    bot.exchange.move("ETHUSDT", "4000")
    bot.run(Signal.open_short("falls", stop_loss=4400), "ETHUSDT", "B")
    bot.exchange.move("BTCUSDT", "51000")
    bot.exchange.move("ETHUSDT", "3900")
    bot.round(minutes=1)
    seen = running.get("/bot/positions")
    # The newest first.
    short, second, one = seen["open"]
    assert (one["side"], one["run_id"], one["strategy"], one["coin"]) == (
        "long",
        first.id,
        "A",
        "BTC",
    )
    assert (one["stop_loss"], one["take_profit"], one["protection"]) == (
        "45000",
        "60000",
        "placed",
    )
    assert (second["stop_loss"], second["take_profit"]) == ("40000", None)
    for row in (one, second):
        assert D(row["value"]) == D(row["remaining"]) * 51000
        assert D(row["unrealised"]) == D(row["value"]) - D(row["entry"])
        assert (row["entry_price"], row["price"], row["realised"]) == ("50000", "51000", "0")
    # It sold a tenth of an ETH at 4,000, and buying it back would cost less now.
    assert (short["side"], short["strategy"], short["remaining"]) == ("short", "B", "0.1")
    assert (short["entry_price"], short["entry"], short["value"]) == ("4000", "399.6", "390")
    assert short["unrealised"] == "9.6"
    coins = {row["coin"]: row for row in seen["coins"]}
    assert (coins["ETH"]["owned"], coins["ETH"]["yours"], coins["ETH"]["in_longs"]) == (
        "0.9",
        "0.9",
        "0",
    )
    assert coins["ETH"]["in_shorts"] == "0.1"
    assert (coins["BTC"]["yours"], coins["BTC"]["in_longs"]) == ("0", coins["BTC"]["owned"])
    now = running.get("/bot")["open"]
    assert (now["longs"], now["shorts"]) == (2, 1)
    assert D(now["unrealised"]) == sum(D(row["unrealised"]) for row in seen["open"])


def test_the_closed_positions(running: Dashboard) -> None:
    bot = running.bot
    bot.me.spot["BTC"][0] = D("0.2")
    bot.add_strategy("B")
    bot.run([LONG, SHORT])
    bot.exchange.move("BTCUSDT", "48000")
    # Half by a signal, and the other half by its stop-loss.
    bot.run(close(0, fraction=0.5))
    assert running.get("/bot/positions/closed") == {"total": 0, "page_size": 50, "rows": []}
    bot.run(close(1))
    bot.clock.advance(seconds=20)
    bot.exchange.move("BTCUSDT", "45000")
    bot.round(minutes=1)
    seen = running.get("/bot/positions/closed")
    assert seen["total"] == 2
    # The last one first.
    long, short = seen["rows"]
    assert (long["side"], long["ended_by"]) == ("long", ["signal", "stop-loss"])
    # On average: half of it at 48,000, and half at 45,000.
    assert (long["entry_price"], long["exit_price"]) == ("50000", "46500")
    assert (short["side"], short["ended_by"]) == ("short", ["signal"])
    assert (short["entry_price"], short["exit_price"]) == ("50000", "48000")
    assert (short["quantity"], short["entry"], round(D(short["result"]), 2)) == (
        "0.02",
        "999",
        D("38.04"),
    )
    assert (short["strategy"], short["coin"], short["run_id"]) == ("A", "BTC", long["run_id"])
    assert short["opened_at"] < short["closed_at"] < long["closed_at"]
    for row, position in zip((long, short), bot.positions(), strict=True):
        assert D(row["result"]) == round(position.realised_pnl, 8)

    def sides(**wanted: Any) -> list[str]:
        return [row["side"] for row in running.get("/bot/positions/closed", **wanted)["rows"]]

    assert sides(side="long") == ["long"]
    assert sides(side="short") == ["short"]
    assert sides(strategy=bot.strategies["A"]) == ["long", "short"]
    assert sides(strategy=bot.strategies["B"]) == []
    assert sides(page=2) == []


def test_your_account_while_a_short_is_open(running: Dashboard) -> None:
    """What the short got is taken off the cost of the coin until it buys the coins back."""
    bot = running.bot

    def shown() -> tuple[dict[str, Any], dict[str, Any]]:
        bot.owner.sync(minutes=1)
        assert bot.owner.figures().error is None
        rows = running.get("/portfolio")["holdings"], running.get("/dashboard")["holdings"]
        of_portfolio, of_dashboard = (
            next(row for row in found if row["asset"] == "BTC") for found in rows
        )
        for name in ("price", "value", "cost", "unrealised", "in_shorts", "shorts_entry"):
            assert of_portfolio[name] == of_dashboard[name], name
        return of_portfolio, running.get("/dashboard")["today"]

    # The next short sells all of them.
    bot.me.spot["BTC"][0] = D("0.002")
    bot.set_limits(allocation_per_trade=D(1))
    before, today = shown()
    assert (before["in_shorts"], before["shorts_entry"], D(before["cost"])) == ("0", "0", 100)
    result = D(today["portfolio_value"]) - D(today["net_invested"])

    bot.run(SHORT)
    [short] = bot.positions()
    assert short.quantity == D("0.002")
    bot.exchange.move("BTCUSDT", "48000")
    btc, today = shown()
    got = short.entry_usdt
    assert (D(btc["total"]), D(btc["value"]), D(btc["cost"])) == (0, 0, 100 - got)
    assert (D(btc["in_shorts"]), D(btc["shorts_entry"])) == (D("0.002"), got)
    # You sold them for a little less than they were worth, and nothing has moved since for you.
    assert D(btc["unrealised"]) == got - 100
    assert D(today["portfolio_value"]) - D(today["net_invested"]) - result == got - 100
    # The newest price still comes for a coin that only a short has.
    assert D(btc["price"]) == 48000
    bot.exchange.move("BTCUSDT", "47900")
    bot.owner.worker.prices.ask()
    [row] = running.get("/bot/positions")["open"]
    assert D(row["price"]) == 47900
    # Yours lost 4 in the meantime, and the short won almost as much.
    assert short.unrealised(D(48000)) == got - 96
    analytics = running.get("/analytics")
    coins = {row["asset"]: row for row in analytics["coins"]}
    assert D(coins["BTC"]["unrealised"]) == got - 100
    assert (analytics["trades"]["closed"], D(coins["BTC"]["realised"])) == (0, 0)
    today_of_btc = running.get("/analytics/coins/BTC")[-1]
    assert (today_of_btc["quantity"], D(today_of_btc["in_shorts"])) == ("0", D("0.002"))
    [sold] = running.get("/transactions", type="trade")["rows"]
    assert (sold["type"], sold["coin"], sold["profit"]) == ("sell", "BTC", None)

    bot.run(close(0))
    btc, today = shown()
    [closed] = running.get("/bot/positions/closed")["rows"]
    [bought, _] = running.get("/transactions", type="trade")["rows"]
    assert (bought["type"], bought["coin"]) == ("buy", "BTC")
    assert bought["profit"] == closed["result"] == today["realised"]
    assert D(closed["result"]) > 3
    assert (btc["in_shorts"], btc["shorts_entry"]) == ("0", "0")
    analytics = running.get("/analytics")
    assert (analytics["trades"]["closed"], analytics["trades"]["wins"]) == (1, 1)
    [pair] = [row for row in analytics["pairs"] if row["symbol"] == "BTCUSDT"]
    assert (pair["trades"], pair["closed"], pair["realised"]) == (2, 1, closed["result"])
    # The page with your orders knows it too.
    orders = running.get("/orders", state="filled")["rows"]
    assert [row["profit"] for row in orders] == [closed["result"], None]


def test_the_pages_have_the_newest_prices(running: Dashboard) -> None:
    """The engine only looks every half minute. The sync program has a new price every second."""
    bot = running.bot
    bot.run(LONG)
    bot.owner.sync()
    looked = running.get("/bot")["money"]["at"]

    def price_now(price: str, **later: float) -> None:
        bot.exchange.move("BTCUSDT", price)
        bot.clock.advance(**later)
        bot.owner.worker.prices.ask()

    def shown() -> tuple[str, Decimal]:
        """The price, and what the account won or lost today. All pages say the same."""
        positions, state, risk = (running.get(path) for path in ("/bot/positions", "/bot", "/risk"))
        [long], [coin], [use] = positions["open"], positions["coins"], risk["coins"]
        value = D(long["remaining"]) * D(long["price"])
        assert long["price"] == coin["price"]
        assert value == D(long["value"]) == D(coin["value"]) == D(use["value"])
        assert value == D(state["money"]["exposure"])
        assert D(long["unrealised"]) == value - D(long["entry"]) == D(state["open"]["unrealised"])
        equity = D(state["money"]["free"]) + value
        assert equity == D(state["money"]["equity"]) == D(risk["equity"])
        result = equity - 10000
        assert result == D(risk["today"]["result"]) == D(risk["today"]["positions"])
        assert result == D(state["result_today"])
        assert positions["at"] == state["money"]["at"] == risk["at"]
        return long["price"], result

    price_now("49000", seconds=5)
    price, result = shown()
    assert (price, round(result, 2)) == ("49000", D("-20.75"))
    assert running.get("/bot")["money"]["at"] > looked
    # The daily limit goes by the engine's own looks, and this is worse than any of them.
    assert D(running.get("/risk")["today"]["worst_loss"]) == -result
    assert bot.today().lowest_pnl > result
    price_now("52000", seconds=5)
    assert shown()[0] == "52000"
    assert D(running.get("/risk")["today"]["worst_loss"]) == -bot.today().lowest_pnl
    # At its next look, the engine comes to the same.
    before = shown()
    bot.round(seconds=30)
    assert shown() == before
    # A price that is not kept fresh is of no use any more.
    bot.exchange.move("BTCUSDT", "51000")
    bot.round(minutes=1)
    assert shown()[0] == "51000"


def test_the_log_page_by_page(running: Dashboard) -> None:
    bot = running.bot
    for _ in range(20):
        for enabled in (False, True):
            running.send("POST", f"/strategies/{bot.strategies['A']}/switch", {"enabled": enabled})
    first = running.get("/bot/log")
    assert (len(first["entries"]), first["has_more"]) == (12, True)
    assert first["entries"][0]["event"] == "Strategy switched on"
    assert first["entries"][0]["actor"] == "tester"
    numbers = [entry["id"] for entry in first["entries"]]
    second = running.get("/bot/log", before=numbers[-1])
    assert len(second["entries"]) == 30
    numbers += [entry["id"] for entry in second["entries"]]
    assert numbers == sorted(set(numbers), reverse=True)
    # Signing in is in the same log, but has nothing to do with the bot.
    assert {entry["event"] for entry in second["entries"]}.isdisjoint({"Signed in"})


def test_the_result_of_today_is_unknown_until_the_engine_has_looked(running: Dashboard) -> None:
    """For example when Binance could not be reached since midnight. Zero would be made up."""
    bot = running.bot
    assert running.get("/bot")["result_today"] == "0"
    bot.run(LONG)
    assert D(running.get("/bot")["result_today"]) == D("-0.989")
    bot.clock.advance(days=1)
    sign_in(running.client, running.person, bot.clock)
    assert running.get("/bot")["result_today"] is None
    bot.round()
    assert running.get("/bot")["result_today"] == "0"


def test_the_results_of_each_strategy_day_by_day(running: Dashboard) -> None:
    bot = running.bot
    bot.add_strategy("B")
    bot.run(LONG)
    bot.run(LONG, name="B")
    bot.exchange.move("BTCUSDT", "55000")
    bot.run(close(0), name="B")
    bot.round(days=1)
    bot.exchange.move("BTCUSDT", "56000")
    bot.round(hours=1)
    bot.owner.sync(minutes=1)
    bot.owner.figures()
    sign_in(running.client, running.person, bot.clock)
    rows = {row["name"]: row for row in running.get("/analytics/strategies")}
    [still_open] = bot.positions(still_open=True)
    [closed] = [each for each in bot.positions() if each.closed_at is not None]
    assert (len(rows["A"]["days"]), len(rows["B"]["days"])) == (2, 1)
    assert D(rows["A"]["realised"]) == 0
    assert D(rows["A"]["result"]) == round(still_open.unrealised(D(56000)), 8)
    assert D(rows["B"]["result"]) == round(closed.realised_pnl, 8)
    assert rows["B"]["trades"]["closed"] == 1
    assert rows["B"]["trades"]["win_rate"] == "1"
    for row in rows.values():
        for figure in ("result", "realised", "unrealised", "fees"):
            assert D(row[figure]) == sum(D(day[figure]) for day in row["days"])
    # Only the second day: what it was worth at the end of the first one is not counted again.
    second = rows["A"]["days"][1]
    [only] = running.get("/analytics/strategies", **{"from": second["day"]})
    assert only["name"] == "A"
    assert D(only["result"]) == D(second["result"]) == round(still_open.remaining * 1000, 8)


def test_the_results_of_longs_and_shorts_apart(running: Dashboard) -> None:
    bot = running.bot
    bot.me.spot["BTC"][0] = D("0.2")
    bot.run([LONG, SHORT])
    bot.exchange.move("BTCUSDT", "48000")
    bot.run(close(1))
    bot.owner.sync(minutes=1)
    bot.owner.figures()
    [row] = running.get("/analytics/strategies")
    long, short = bot.positions()
    sides = {each["side"]: each for each in row["sides"]}
    assert D(sides["long"]["result"]) == round(long.unrealised(D(48000)), 8) < 0
    assert D(sides["short"]["result"]) == round(short.realised_pnl, 8) > 0
    assert (sides["long"]["opened"], sides["short"]["opened"]) == (1, 1)
    assert (sides["long"]["trades"]["closed"], sides["short"]["trades"]["closed"]) == (0, 1)
    assert sides["short"]["trades"]["win_rate"] == "1"
    for figure in ("result", "realised", "unrealised", "fees"):
        both = sum(D(each[figure]) for each in row["sides"])
        assert abs(D(row[figure]) - both) <= D("0.00000001")


# --- Whether there is something new ---


def test_the_pages_know_when_something_changed(running: Dashboard) -> None:
    bot = running.bot

    def changed() -> str:
        return str(running.get("/status")["changed"])

    before = changed()
    assert changed() == before
    seen = {before}
    for happens in (
        lambda: bot.run(Signal.hold("nothing")),
        lambda: bot.run(LONG),
        lambda: running.send("POST", "/bot/stop"),
        lambda: bot.owner.sync(minutes=10),
        lambda: running.send("PUT", "/risk", {"limits": as_entered(WIDE) | {"max_exposure": "1"}}),
        lambda: running.send(
            "POST", f"/strategies/{bot.strategies['A']}/switch", {"enabled": False}
        ),
    ):
        happens()
        seen.add(changed())
    assert len(seen) == 7
