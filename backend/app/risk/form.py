"""Your limits as you enter them: shares in percent, amounts in USDT."""

from collections.abc import Callable, Collection, Mapping
from decimal import Decimal
from typing import Any

from app.core.forms import WrongValues, read_number
from app.risk.limits import LIMIT_NAMES, LimitName, Limits

# In USDT. More than anyone has, and it still fits into the database.
LARGEST_AMOUNT = Decimal(10) ** 15


def as_entered(limits: Limits) -> dict[str, Any]:
    """The same values that `read_limits` turns into these limits."""
    return {
        **{name: show_limit(name, getattr(limits, name)) for name in LIMIT_NAMES},
        "default_stop_loss": _percent(limits.default_stop_loss),
        "default_take_profit": _percent(limits.default_take_profit),
        "protected": {coin: f"{amount:f}" for coin, amount in sorted(limits.protected.items())},
    }


def show_limit(name: LimitName, value: object) -> str:
    """One limit, such as 20 for a share of 0.2."""
    number = Decimal(str(value))
    if name not in ("min_cash_reserve", "max_open_positions"):
        number *= 100
    return _plain(number)


def read_limits(entered: Mapping[str, Any], coins: Collection[str]) -> Limits:
    """`coins` are those that the bot could trade. Raises `WrongValues`."""
    problems: dict[str, str] = {}
    found = {name: _read(problems, name, entered.get(name), _READERS[name]) for name in LIMIT_NAMES}
    stop_loss, take_profit = (
        _read(problems, name, value, _exit) if (value := entered.get(name)) else None
        for name in ("default_stop_loss", "default_take_profit")
    )
    if stop_loss is not None and stop_loss >= 1:
        problems["default_stop_loss"] = "This must be less than 100 %."
    protected = {}
    for coin, value in (entered.get("protected") or {}).items():
        amount = _read(problems, f"protected.{coin}", value, _amount)
        if coin not in coins:
            problems[f"protected.{coin}"] = "Binance has no pair of this coin with USDT."
        protected[coin] = amount
    if problems:
        raise WrongValues(problems)
    return Limits(
        **found, default_stop_loss=stop_loss, default_take_profit=take_profit, protected=protected
    )


def read_own_limits(entered: Mapping[str, Any], problems: dict[str, str]) -> dict[str, str]:
    """The limits that a strategy tightens for itself. Empty fields follow the general ones."""
    own: dict[str, str] = {}
    for name in LIMIT_NAMES:
        if (value := entered.get(name)) in (None, ""):
            continue
        limit = _read(problems, name, value, _READERS[name], "risk_limits.")
        own[name] = f"{limit:f}" if isinstance(limit, Decimal) else str(limit)
    return own


def _read(
    problems: dict[str, str],
    name: str,
    value: object,
    reader: Callable[[object], Any],
    prefix: str = "",
) -> Any:
    try:
        if value is None or value == "":
            raise ValueError("Fill this in.")
        return reader(value)
    except ValueError as error:
        problems[prefix + name] = str(error)
        return None


def _share(value: object) -> Decimal:
    share = _exit(value)
    if share > 1:
        raise ValueError("This can be at most 100 %.")
    return share


def _exit(value: object) -> Decimal:
    percent = read_number(value)
    if percent <= 0:
        raise ValueError("This must be more than 0 %.")
    if percent > 10_000:
        raise ValueError("This can be at most 10,000 %.")
    if round(percent, 4) != percent:
        raise ValueError("Use at most 4 decimals.")
    return percent / 100


def _amount(value: object) -> Decimal:
    amount = read_number(value)
    if amount < 0:
        raise ValueError("This cannot be negative.")
    if amount > LARGEST_AMOUNT or round(amount, 18) != amount:
        raise ValueError("This amount is not possible.")
    return amount


def _count(value: object) -> int:
    count = read_number(value)
    if count != count.to_integral_value() or not 1 <= count <= 1000:
        raise ValueError("Enter a whole number, at least 1.")
    return int(count)


_READERS: Mapping[LimitName, Callable[[object], Any]] = {
    "allocation_per_trade": _share,
    "max_per_coin": _share,
    "max_exposure": _share,
    "min_cash_reserve": _amount,
    "max_open_positions": _count,
    "max_daily_loss": _share,
    "risk_per_trade": _share,
    "max_slippage": _share,
}


def _percent(share: Decimal | None) -> str | None:
    return None if share is None else _plain(share * 100)


def _plain(number: Decimal) -> str:
    """Without the zeros that the database adds."""
    return f"{number.normalize():f}"
