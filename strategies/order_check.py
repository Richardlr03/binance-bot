"""Checks that orders work. This is not a trading strategy: it does not try to earn anything.

It opens a long, a short, or both, each with a stop-loss and a take-profit. At its next run it
closes them again, and then it does nothing more. Use it in Demo Trading to see a complete cycle
of orders.
"""

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field

from app.strategies import Signal, Strategy, StrategyContext, StrategyParams


class OrderCheck(Strategy):
    class Params(StrategyParams):
        opens: Annotated[
            Literal["long", "short", "both"],
            Field(
                title="What it opens",
                description="A short sells coins that you already have, and buys them back later.",
            ),
        ] = "long"
        times: Annotated[
            int, Field(title="How many times", description="Opening and closing once each.", ge=1)
        ] = 1
        distance: Annotated[
            Decimal,
            Field(
                title="Distance in percent",
                description="How far the stop-loss and the take-profit are from the price.",
                gt=0,
                lt=50,
            ),
        ] = Decimal(5)

    def evaluate(self, ctx: StrategyContext[Params]) -> Signal | list[Signal]:
        if ctx.open_positions:
            why = "The second half of the check"
            return [Signal.close(why, position) for position in ctx.open_positions]
        started = ctx.memory.get("started", 0)
        if started >= ctx.params.times:
            return Signal.hold(
                'The check is complete. To do it again, raise "How many times" in its settings.'
            )
        ctx.memory["started"] = started + 1
        why, away = "The first half of the check", ctx.params.distance / 100
        above, below = ctx.price.ask * (1 + away), ctx.price.bid * (1 - away)
        signals = []
        if ctx.params.opens != "short":
            signals.append(Signal.open_long(why, stop_loss=below, take_profit=above))
        if ctx.params.opens != "long":
            signals.append(Signal.open_short(why, stop_loss=above, take_profit=below))
        return signals
