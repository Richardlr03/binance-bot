# Your strategies

Every Python file in this folder is a strategy that you can choose on the Strategies page. The app comes with none of its own. `order_check.py` only checks that orders work: it opens a long, a short or both, closes them again and stops.

The engine looks at this folder every few seconds, so a new file shows up without a restart. When you change a file that a strategy uses, that strategy pauses until you open it on the Strategies page and save it again. So changed code never trades without you knowing.

## What a file looks like

```python
"""One or two sentences about it. They are shown on the Strategies page."""

from decimal import Decimal

from app.strategies import DataNeeded, Signal, Strategy, StrategyParams


class MyStrategy(Strategy):
    class Params(StrategyParams):
        lookback: int
        distance: Decimal = Decimal("0.05")

    def data_needed(self, params):
        return DataNeeded(candles="1h", count=params.lookback)

    def evaluate(self, ctx):
        return Signal.hold("Nothing to do")
```

A file needs exactly one class that extends `Strategy`. `Params` becomes the settings form: whole numbers, `Decimal`, `bool`, `str` and `Literal["a", "b"]` are possible, and with `| None` a field can stay empty. Pydantic's `Field(title=..., description=..., ge=..., le=...)` adds a label, an explanation and limits.

Leave out `data_needed` when the strategy needs no candles. Candles can be `1m`, `3m`, `5m`, `15m`, `30m`, `1h`, `2h`, `4h`, `6h`, `8h`, `12h` or `1d` long, and there are at most 1,000.

## What `evaluate` sees

It runs once for each pair, at every full interval that you chose, in UTC.

| | |
|---|---|
| `ctx.symbol`, `ctx.time` | The pair, and the full hour (or other interval) that this run belongs to |
| `ctx.candles` | Closed candles only, the oldest first: `open_time`, `open`, `high`, `low`, `close`, `volume` |
| `ctx.price` | `bid`, `ask`, `last`, and `age` in seconds |
| `ctx.open_positions` | The open longs and shorts of this strategy for this pair, the oldest first: `id`, `side` (`"long"` or `"short"`), `price`, `quantity`, `time`, `stop_loss`, `take_profit` |
| `ctx.longs`, `ctx.shorts` | The same, but only the longs or only the shorts |
| `ctx.cash_available` | USDT that is free for a new long |
| `ctx.coins_available` | Coins that are free for a new short. With 0, it cannot open one |
| `ctx.params` | Your settings |
| `ctx.memory` | A dictionary of its own for each pair. What is in it after a run is there again at the next one |

Prices and amounts are `Decimal`. Python does not mix those with numbers like `0.5`, so write `Decimal("0.5")`, or turn them into `float` for your own calculations. Signals take both.

## What it answers

```python
Signal.hold("why")
Signal.open_long("why", stop_loss=..., take_profit=...)
Signal.open_short("why", stop_loss=..., take_profit=...)
Signal.close("why", position)
```

- **The reason is required.** You see it next to the order later. `indicators={"average": 101.5}` shows more values next to it.
- **It never says how much.** The size of every order comes from your limits on the Risk management page and from the budget of the strategy.
- **Every long and every short is a position of its own**, with its own stop-loss, take-profit and result. A short never closes a long of the same coin, and a long never closes a short.
- **`close` closes exactly the position that you name**, such as `ctx.longs[0]`. With `fraction=0.5` it closes half of what is left of it.
- **`stop_loss` and `take_profit` are prices.** For a long, the stop-loss is below the price and the take-profit above it. For a short it is the other way round. Without them, your general ones count, if you set any.
- **A short needs a stop-loss**, from the signal or your general one. Otherwise it is not opened.
- **Several things at once are a list**, such as `[Signal.close("why", ctx.longs[0]), Signal.open_short("why", stop_loss=...)]`. They are carried out one after the other, in this order. The list cannot be empty: to do nothing, answer with `Signal.hold`.

## Longs and shorts are real Spot orders

| | To open it, the bot | To close it, the bot |
|---|---|---|
| A long | buys coins with your USDT | sells them |
| A short | sells coins that you own | buys them back |

Nothing is borrowed and nothing is simulated. So a long needs free USDT, and a short needs free coins: those in your Spot wallet that no long bought, that no order of yours is selling, and that you do not protect. Without them the signal is turned down, and the order history says why.

What a short got for its coins is kept until it has bought them back, together with the most that it can lose until its stop-loss. [Decision 9](../docs/decisions/0009-long-and-short.md) has every rule.

## Good to know

- A strategy that makes a mistake or takes longer than 10 seconds does nothing in that run. The page shows what went wrong, and the next run goes ahead.
- Runs that were missed, for example because the computer was off, are not made up for.
- Files that begin with `_`, such as `_indicators.py`, are not strategies. Use them for code that several strategies share: `from _indicators import average`.
- It can use Python's own modules and those of this app. It gets no keys and cannot reach your account, but it is still a program on your computer. Only use code that you trust.
