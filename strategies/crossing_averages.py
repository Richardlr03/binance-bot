"""Opens a long when the price starts to rise, and a short when it starts to fall.

It compares two averages of the price: a fast one over a few candles, and a slow one over many. When
the fast one rises above the slow one, it opens a long. When it falls below, it opens a short. Each
position closes by itself: at its stop-loss, at its take-profit, or after some time. So a long and a
short can be open at the same time.

Only for testing the bot in Demo Trading. It trades so often that the fees alone will probably cost
more than it earns.
"""

from datetime import timedelta
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field

from app.strategies import DataNeeded, Signal, Strategy, StrategyContext, StrategyParams


class CrossingAverages(Strategy):
    class Params(StrategyParams):
        candles: Annotated[
            Literal["1m", "5m", "15m", "1h"],
            Field(title="Candles", description="How long each one is. Let it run just as often."),
        ] = "1m"
        # The fast average can have at most 10 candles and the slow one at least 11, so they can
        # never be mixed up.
        fast: Annotated[
            int, Field(title="Fast average", description="Over how many candles.", ge=2, le=10)
        ] = 5
        slow: Annotated[
            int, Field(title="Slow average", description="Over how many candles.", ge=11, le=200)
        ] = 20
        minutes: Annotated[
            int, Field(title="Close a position after", description="In minutes.", ge=1)
        ] = 30
        stop_loss: Annotated[
            Decimal,
            Field(title="Stop-loss in percent", description="From the price.", gt=0, lt=50),
        ] = Decimal("0.5")
        take_profit: Annotated[
            Decimal,
            Field(title="Take-profit in percent", description="From the price.", gt=0, lt=50),
        ] = Decimal("0.5")

    def data_needed(self, params: Params) -> DataNeeded:
        return DataNeeded(candles=params.candles, count=params.slow)

    def evaluate(self, ctx: StrategyContext[Params]) -> Signal | list[Signal]:
        params = ctx.params

        # 1. Close what has been open for long enough. A position opens a few seconds after the full
        # minute, so its seconds are left out.
        signals = [
            Signal.close(f"It was open for {params.minutes} minutes", position)
            for position in ctx.open_positions
            if ctx.time - position.time.replace(second=0, microsecond=0)
            >= timedelta(minutes=params.minutes)
        ]

        # 2. Work out both averages.
        prices = [candle.close for candle in ctx.candles]
        if len(prices) < params.slow:
            return signals or Signal.hold("There are not enough candles yet")
        fast = average(prices[-params.fast :])
        slow = average(prices[-params.slow :])
        shown = {"fast average": round(fast, 4), "slow average": round(slow, 4)}

        # 3. Did they cross since the last run? The first run only remembers which one is higher.
        was_above, is_above = ctx.memory.get("is_above"), fast > slow
        ctx.memory["is_above"] = is_above
        if was_above is None or was_above == is_above:
            return signals or Signal.hold("The averages did not cross", shown)

        # 4. They did, so open a position of its own. What is open already stays as it is.
        lose, win = params.stop_loss / 100, params.take_profit / 100
        if is_above:
            signals.append(
                Signal.open_long(
                    "The fast average rose above the slow one",
                    stop_loss=ctx.price.bid * (1 - lose),
                    take_profit=ctx.price.ask * (1 + win),
                    indicators=shown,
                )
            )
        else:
            signals.append(
                Signal.open_short(
                    "The fast average fell below the slow one",
                    stop_loss=ctx.price.ask * (1 + lose),
                    take_profit=ctx.price.bid * (1 - win),
                    indicators=shown,
                )
            )
        return signals


def average(prices: list[Decimal]) -> Decimal:
    return sum(prices, Decimal(0)) / len(prices)
