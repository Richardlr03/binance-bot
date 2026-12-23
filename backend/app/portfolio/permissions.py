"""Decides whether a key for your real account may be used here. It must only be able to read."""

from collections.abc import Mapping
from typing import Any

from app.binance.errors import UnexpectedAnswer

# Everything else that Binance reports as switched on is refused, also when it is new to this app.
MAY_BE_ON = {"enableReading", "enableFixReadOnly", "ipRestrict"}
MUST_BE_KNOWN = ("enableReading", "enableSpotAndMarginTrading", "enableWithdrawals")

# How Binance names them on the page where you edit a key.
NAMES = {
    "enableSpotAndMarginTrading": "Spot & Margin Trading",
    "enableWithdrawals": "Withdrawals",
    "enableInternalTransfer": "Internal Transfer",
    "permitsUniversalTransfer": "Universal Transfer",
    "enableMargin": "Margin Loan, Repay & Transfer",
    "enableFutures": "Futures",
    "enableVanillaOptions": "European Options",
    "enablePortfolioMarginTrading": "Portfolio Margin Trading",
    "enableFixApiTrade": "FIX API trading",
}


def why_refused(permissions: Any) -> str | None:
    """Empty when the key is fine. Raises an error when Binance's answer does not settle it."""
    if not isinstance(permissions, Mapping) or any(
        not isinstance(permissions.get(name), bool) for name in MUST_BE_KNOWN
    ):
        raise UnexpectedAnswer("Binance did not say what this key is allowed to do.")
    too_much = [
        NAMES.get(str(name), str(name))
        for name, value in permissions.items()
        if str(name).startswith(("enable", "permits"))
        and name not in MAY_BE_ON
        and value is not False  # Anything but a clear "no" counts as switched on.
    ]
    if too_much:
        return (
            f"This key can do more than read. Switch these off on Binance: {', '.join(too_much)}."
        )
    if not permissions["enableReading"]:
        return "This key cannot read. Switch on Enable Reading on Binance."
    return None
