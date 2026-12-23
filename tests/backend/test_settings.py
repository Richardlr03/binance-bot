"""Which Binance the app uses is decided by its settings, and never on a page."""

import pytest

from app.core.settings import SettingsProblem, load_settings


@pytest.fixture(autouse=True)
def the_other_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("DATABASE_URL", "SECRET_KEY", "SEALING_PUBLIC_KEY"):
        monkeypatch.setenv(f"BOT_{name}", "not-shown")
    monkeypatch.setenv("BOT_ENVIRONMENT", "paper")
    monkeypatch.delenv("BOT_BINANCE_ACCOUNT", raising=False)


def test_this_computer_uses_demo_trading_unless_you_say_otherwise(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert load_settings().binance_account == "demo"
    monkeypatch.setenv("BOT_BINANCE_ACCOUNT", "real")
    assert load_settings().binance_account == "real"


@pytest.mark.parametrize("account", [None, "demo", "Real", "", "real "])
def test_a_live_program_has_to_say_that_it_uses_the_real_account(
    monkeypatch: pytest.MonkeyPatch, account: str | None
) -> None:
    monkeypatch.setenv("BOT_ENVIRONMENT", "live")
    if account is not None:
        monkeypatch.setenv("BOT_BINANCE_ACCOUNT", account)
    with pytest.raises(SettingsProblem, match="wrong in the settings: BOT_BINANCE_ACCOUNT") as told:
        load_settings()
    assert "not-shown" not in str(told.value)

    monkeypatch.setenv("BOT_BINANCE_ACCOUNT", "real")
    assert load_settings().binance_account == "real"
