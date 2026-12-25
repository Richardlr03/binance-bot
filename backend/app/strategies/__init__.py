"""What a strategy file needs: `from app.strategies import Signal, Strategy, StrategyParams`."""

from app.strategies.interface import (
    Candle,
    DataNeeded,
    OpenPosition,
    Price,
    Signal,
    Strategy,
    StrategyContext,
    StrategyParams,
)

__all__ = [
    "Candle",
    "DataNeeded",
    "OpenPosition",
    "Price",
    "Signal",
    "Strategy",
    "StrategyContext",
    "StrategyParams",
]
