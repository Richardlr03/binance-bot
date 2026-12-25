# 7. The trading engine

**Decided:** 24 December 2026, Phase 4. It sends orders to Demo Trading only.

Section 6 of [the proposal](../proposal.md) says what the bot does. This note says how it is built,
and settles what the proposal left open. Since 25 December 2026, the bot opens and closes long and
short positions. [Decision 9](0009-long-and-short.md) says what that means.

## The programs

- **The engine is a program of its own** (`uv run bot engine`), next to the web API and the sync
  program. It works with the dashboard closed. A lock in the database makes sure that only one runs.
- **The dashboard and the engine only meet in the database.** The pages never ask Binance anything.
- **Start waits for the engine.** It looks every second, and starts when your limits are set, your
  account has just been compared with Binance, and Binance accepts a trial order. That one is never
  placed. It shows whether your key may trade. A start that nobody noticed within a minute is dropped,
  so it never takes effect by surprise.
- **Stop and the emergency stop do not wait for the engine.** They change the saved state themselves,
  and an order is only saved after a look at that state, under the same lock.
- **Your strategies run in a process of their own.** It gets no keys, no database and no settings,
  only what the engine hands it. When it takes too long it is ended, and that run counts as an error.
  This keeps mistakes away from the engine. It is no protection against a malicious file: a strategy
  is a program that you run on your computer.

## Orders cannot go anywhere else

- `backend/app/execution/demo_orders.py` is the only code that can place or cancel an order. Demo
  Trading's address is written into it, and nothing can hand it another one.
- Everything else asks through the client from Phase 2, which can only read.
- With your real account connected on this computer, the engine runs but does not trade.
- An order is always one of these: a limit order that fills at once or is cancelled, a stop-loss, or a
  take-profit. There is no code for any other kind.

## How a crash cannot lose or repeat an order

**What to do next always follows from the records, never from what the program remembers.** The engine
goes through the same steps about every second, also after a restart and while the bot is stopped:

1. Orders without a clear result are looked up on Binance by their ID. Those that ended are booked:
   every trade once, together with the position that it opens or closes.
2. Positions without their stop-loss and take-profit get them.
3. Orders, coins and money are compared with Binance. This happens every half minute, right after
   every order, and as soon as Binance reports something about your account. Each time, the results of
   the day are worked out again, for your account and for every strategy.
4. Only then do strategies run, one at a time.

When a step fails, the engine waits a second and begins again with the first one. Every further
failure doubles that, up to half a minute. So nothing is opened until a comparison has worked again.

An order is saved as *sending* before it is sent. So after a crash it does not matter whether that
happened just before or just after sending: in both cases Binance is asked. Orders are valid for five
seconds. One that Binance still does not know after fifteen was never placed.

Only an answer that clearly says no counts as rejected. A lost connection, an error on Binance's side
and an answer that cannot be read all make the order *unknown*, which blocks that coin until it is
settled.

An order on Binance that looks like the bot's but is not in its records means that another copy is
running somewhere. Then the bot stops and says so.

## Stop-loss and take-profit

- **The stop-loss is a stop order that trades at the market price**, so it always gets out. A limit
  could leave you in a position that keeps losing.
- **The take-profit is a waiting limit order.** It does not count towards the five stop orders that
  Binance allows for each pair, so five positions in a coin can be protected at once.
- **Binance links the two**: when one starts to fill, the other is cancelled. If a take-profit fills
  only partly, the bot protects the rest again.
- **Binance also offers to place them together with the first order.** The bot does not use that,
  because they would only start once that order has filled completely. An order of the bot may fill
  partly.
- **If you cancel a stop-loss on Binance yourself, it stays cancelled.** The bot says so and does not
  put it back. One that Binance ended is put back.
- **A long must still be worth Binance's minimum order value at its stop-loss, and a short at its
  take-profit.** Otherwise it could not be closed there, so it is rejected.
- **Binance checks both before the position is opened.** If it refuses the stop-loss or the
  take-profit, nothing is opened.
- **A position that cannot be protected is closed.** That happens when Binance refuses the orders all
  the same, or when so little filled that the rest is too small for them. It is closed at your
  slippage limit or better, and tried again until it works. During an emergency stop it waits, because
  that one closes nothing.
- **A strategy with open positions can be paused, but not deleted.** They keep their stop-losses.

## Amounts

- **Only pairs priced in USDT**, because all limits, budgets and results are in USDT.
- **Nothing is opened in a pair with a rule that the bot does not know.** Binance adds new kinds of
  rules now and then. What is open already can still be closed.
- **What a long cost includes its fee**, whichever coin the fee is paid in.
- **The leftover of a long that is too small to sell** leaves at its cost. It is neither a gain nor a
  loss, and joins the coins that no strategy bought.
- **Protected coins are never sold.** A short cannot sell them. A long only sells what it bought itself.
- **An order without a result counts as filled** in every limit, until the result is known.
- **The day's profit or loss** is the change of your equity since 00:00 UTC, or since the engine first
  looked that day. Every change of your balance that the bot did not make counts as a transfer, and is
  taken out at the price of that moment. The daily limit is a share of the equity the day began with,
  and of what you moved since. It counts this result or that of the bot's positions alone, whichever
  is worse.

## Coins that are missing

When you own less of a coin than the open longs say, Binance is right and the oldest longs are reduced.
Coins that wait in a stop-loss or take-profit cannot have been sold, so those longs come last. Your
history says where the coins went. Until it has been read, no signal for that coin is carried out. A
short does not own any coins, so nothing of it can be missing.

- **You sold them by hand:** the price of that sale counts.
- **They went into fees**, for example when fees are paid in BNB: they leave at the current price.
- **Nothing explains it:** they leave at the current price too, and the pair is switched off until you
  switch it on again.

**After a reset of Demo Trading**, Binance knows none of the bot's orders and coins any more. "Start
again" on the Portfolio page also ends its open positions, without a gain or a loss. The bot has to be
stopped for it.

## Strategy files

- **One file in `strategies/`, one strategy.** What it needs to know becomes a form on the Strategies
  page. The same file can be used several times, with different settings.
- **A changed file does not trade by itself.** Every version of a strategy remembers exactly which code
  it was made with, including the files that several strategies share. After a change it waits until you
  open its form and save it, which accepts the new code.
- **Every run is recorded** with what the strategy saw and what it answered, also when that was
  "nothing to do".

## Schedule

- A run belongs to a full interval, such as every hour on the hour, on Binance's clock. It starts two
  seconds later, when the last candle is complete.
- A run that is more than two minutes late is skipped. So are all runs from before you pressed Start.

## Trades show up at once

The sync program now also listens to the messages that Binance sends about your account. A message only
says *that* something changed: about a second later the normal sync reads it. So there is still one
single way into your history, and a lost message only means that a trade shows up later. After every
new connection a sync catches up, and the hourly one stays.

If Binance does not send messages to a key, the balance is checked every ten seconds instead. Its
documentation does not say what a key must be allowed to do for them. Demo Trading accepted a
System-generated key on 25 December 2026.

The open page asks every two seconds whether anything has changed, and loads its figures again when
something has.

## Limits of requests

The sync program and the engine each get half of what Binance allows, so reading a long history can
never keep an order waiting. The engine may use a part of its half in one go, because prices would be
out of date otherwise.
