"""What a strategy file needs: `from app.strategies import Signal, Strategy, StrategyParams`."""

from app.strategies.interface import (
    Candle,
    DataNeeded,
    Holding,
    OpenBuy,
    Price,
    Signal,
    Strategy,
    StrategyContext,
    StrategyParams,
)

__all__ = [
    "Candle",
    "DataNeeded",
    "Holding",
    "OpenBuy",
    "Price",
    "Signal",
    "Strategy",
    "StrategyContext",
    "StrategyParams",
]
