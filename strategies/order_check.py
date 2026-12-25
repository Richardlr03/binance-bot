"""Checks that orders work. This is not a trading strategy: it does not try to earn anything.

It buys once, with a stop-loss and a take-profit. At its next run it sells that buy again, and
then it does nothing more. Use it in Demo Trading to see a complete cycle of orders.
"""

from decimal import Decimal
from typing import Annotated

from pydantic import Field

from app.strategies import Signal, Strategy, StrategyContext, StrategyParams


class OrderCheck(Strategy):
    class Params(StrategyParams):
        times: Annotated[
            int, Field(title="How many times", description="Buying and selling once each.", ge=1)
        ] = 1
        distance: Annotated[
            Decimal,
            Field(
                title="Distance in percent",
                description="The stop-loss is this far below the price, and the take-profit above.",
                gt=0,
                lt=50,
            ),
        ] = Decimal(5)

    def evaluate(self, ctx: StrategyContext[Params]) -> Signal:
        if ctx.open_buys:
            return Signal.sell("The second half of the check", buys=ctx.open_buys)
        started = ctx.memory.get("started", 0)
        if started >= ctx.params.times:
            return Signal.hold(
                'The check is complete. To do it again, raise "How many times" in its settings.'
            )
        ctx.memory["started"] = started + 1
        away = ctx.params.distance / 100
        return Signal.buy(
            "The first half of the check",
            stop_loss=ctx.price.bid * (1 - away),
            take_profit=ctx.price.ask * (1 + away),
        )
