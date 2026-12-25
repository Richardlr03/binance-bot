# Binance portfolio and trading platform: proposal

**Status: approved** on 22 December 2026. The [README](../README.md) says what has been built so far. Changed since then:

- **23 December 2026:** this computer works with [Binance Demo Trading first](#this-computer-works-with-binance-demo-trading-first), and with your real account later.
- **25 December 2026:** the bot opens and closes [long and short positions](#the-bot-opens-longs-and-shorts) instead of only buying and selling.

1. [Summary](#1-summary)
2. [What your four answers mean](#2-what-your-four-answers-mean)
3. [Assumptions to confirm](#3-assumptions-to-confirm)
4. [Architecture](#4-architecture)
5. [Technology stack](#5-technology-stack)
6. [How the bot trades](#6-how-the-bot-trades)
7. [How profit is calculated](#7-how-profit-is-calculated)
8. [What history Binance can provide](#8-what-history-binance-can-provide)
9. [Security and isolation](#9-security-and-isolation)
10. [Database schema](#10-database-schema)
11. [Implementation plan](#11-implementation-plan)
12. [Later decisions and known limits](#12-later-decisions-and-known-limits)
13. [Sources](#13-sources)

## 1. Summary

A Python backend runs as three separate programs: a web API for the dashboard, a sync worker that collects your Binance history, and a trading engine that runs your strategies. They share one PostgreSQL database, and a React dashboard sits on top. The bot keeps running whether or not the dashboard is open.

The same code runs on your computer, where the bot trades with virtual money in Binance Demo Trading, and on a server, where it trades for real. One thing differs: the module that can place a real order is only installed on the server.

The work follows your six phases. I stop at the end of each one so you can check the result.

If you only have time for part of this document, read sections 2, 3 and 6. Those are the choices that are hardest to change later.

## 2. What your four answers mean

### The bot trades your whole account

You chose to let the bot sell coins you already hold. In practice:

- **A short sells coins that you already hold**, and buys them back when it closes. That is the only way in which the bot touches them.
- **When you choose the pairs of a strategy**, the form shows how many of your coins its shorts can sell.
- **You can protect an amount per coin**, for example "never go below 0.5 BTC". This starts at zero, so nothing is protected until you set it.
- **Limits count everything you hold on the enabled pairs.** If your existing coins already exceed a limit, the bot opens no more longs until you are under it. What is open can still close.
- **The daily loss limit counts your existing coins too.** A general market drop can reach the limit and stop new positions for the day, even if the bot has not traded.
- **When two strategies trade the same coin**, each one only closes its own positions. A short never sells coins that a long bought, whichever strategy it belongs to.
- **Only your Spot wallet is used.** Coins in Earn or Funding are never moved or sold.

### The bot opens longs and shorts

You decided this on 25 December 2026, because you want to see how well a strategy chooses when to open a long, when to open a short and when to close each one.

- **A long buys coins and sells them later. A short sells coins that you have and buys them back later.** Both are real Spot orders. Nothing is borrowed, and there are no Futures.
- **A short never closes a long.** With a long opened at 50,000 and a short opened at 49,000, both are open, each with its own unrealised P&L.
- **The balance is the limit.** Without free USDT there is no long, and without free coins there is no short.

[Decision 9](decisions/0009-long-and-short.md) has every rule.

### Strategies are Python files

You write when to open and close positions in a `strategies/` folder. In the dashboard you create a strategy from one of those files, then set its name, pairs, parameters and schedule, plus a budget if you want one. One file can be used several times with different settings. Changing the logic itself means redeploying.

The app ships with no trading strategies, and no AI model takes part in any trading decision.

### This computer works with Binance Demo Trading first

You changed this on 23 December 2026. Before that, this computer was going to read your real account from the start, and a simulator of our own was going to fill the bot's orders.

Demo Trading is Binance's own practice environment. It has the same trading pairs, rules and limits as the real exchange, and prices that are close to the real ones, but the money is virtual. In practice:

- **The app connects to Demo Trading like to a real account**, with an API key that only works there. The portfolio, the analytics and the bot all use that virtual account first.
- **Binance fills the bot's orders**, so what gets tested is the code that will later trade for real. Section 6 says what this can and cannot show.
- **Your history starts when you connect**, because the virtual coins you are given leave no record that the app can read.
- **Your real account comes in Phase 5.** This computer first only reads it, with a key that can do nothing else, so that you can check its history before the bot trades it. A setting decides which account this computer uses. The two keep separate histories, and no figure ever mixes them.

### The code lives in `C:\dev\binance-bot`

It is outside OneDrive, so secrets and database files are not uploaded to the university account.

## 3. Assumptions to confirm

Tell me if any of these is wrong. Otherwise I will build on them.

| # | I am assuming | If that is wrong |
|---|---|---|
| 1 | Your account is on Binance.com, and Demo Trading is offered in your country | Binance.US has a separate API, which would change Phase 2. Without Demo Trading, the bot needs a simulator of our own in Phase 4 |
| 2 | In your account's P&L, coins you sell by hand are matched to your oldest purchase first (FIFO). A trade of the bot counts for the position that it closes | Average cost is possible, but realised P&L would show different figures |
| 3 | Coins sent in from outside Binance cost their market price on arrival, because Binance does not know what you paid | You will be able to correct the cost of any deposit by hand, from Phase 5 on. Demo Trading has no deposits |
| 4 | A trading day starts at 00:00 UTC, which is 10:00 in Sydney (11:00 during daylight saving) | Daily P&L and the daily loss limit can use another time |
| 5 | Portfolio value covers Spot, Funding and Simple Earn. In Demo Trading it is only Spot, because the others do not exist there | Results from Margin, Futures or other products are not included. Transfers to them are shown as leaving the portfolio |
| 6 | The bot may trade any Spot pair, with all limits measured in USDT | Restricting it to USDT pairs would make Phase 4 simpler |

**Changed in Phase 4:** the bot only trades pairs priced in USDT, such as ETH/USDT. Every coin that trades in Demo Trading has one. A pair such as ETH/BTC would spend a coin that has limits of its own, and every limit, budget and result would need a conversion.

## 4. Architecture

```
  Your browser
       |  HTTPS
       v
  +------------+      +------------+      +--------------------+
  | Web server | ---> |    API     | ---> |     PostgreSQL     |
  +------------+      +------------+      +--------------------+
                                             ^              ^
                                             |              |
                                    +-------------+  +----------------+
                                    | Sync worker |  | Trading engine | --> Strategy process
                                    +-------------+  +----------------+
                                             |                |
                                   only reads|                | orders
                                             v                v
                        On your computer:  Binance Demo Trading (virtual money)
                        On the server:     Binance (real money)
```

In this table, "Binance" means Demo Trading on your computer and the real exchange on the server.

| Program | Job | Contacts Binance | Can place real orders |
|---|---|---|---|
| Web server | Serves the dashboard over HTTPS | No | No |
| API | Login, dashboard data and settings. Passes commands such as "start" to the engine through the database | No | No |
| Sync worker | Collects history, balances and prices. Calculates P&L | Read-only | No |
| Trading engine | Runs strategies on schedule, checks risk, sends and tracks orders | Yes | Production build only |
| Strategy process | Runs your strategy code with a time limit, so a slow or crashing strategy cannot stall the engine | No | No |
| PostgreSQL | Stores everything, and carries jobs and commands between programs | No | No |

Three points matter most:

- **The dashboard never talks to the engine directly.** It writes a command to the database and the engine picks it up. Closing the browser or restarting the API does not affect trading.
- **Only one engine can run.** It holds a database lock, and a second copy exits on start.
- **The API can store your Binance key but not read it back.** Only the sync worker and the engine hold the decryption key.

```
C:\dev\binance-bot
|-- backend/app/
|   |-- core/         settings, database, decimal money type, clock, logging
|   |-- binance/      request signing, rate limits, read-only client, price feeds
|   |-- portfolio/    history sync, ledger, P&L, analytics
|   |-- strategies/   strategy interface, loader, strategy process
|   |-- risk/         position sizing and limits
|   |-- execution/    order tracking, reconciliation, orders in Demo Trading
|   |-- engine/       schedule, main loop, emergency stop
|   `-- api/          login and dashboard endpoints
|-- live_broker/      the only code that can place a real order (separate package)
|-- strategies/       your strategy files
|-- frontend/         React dashboard
|-- deploy/           local and production setups, kept separate
|-- docs/             this proposal, decision records, setup guides
`-- tests/
```

## 5. Technology stack

| Part | Choice | Why |
|---|---|---|
| Backend | Python 3.13 | Your strategies are in Python, and it has exact decimal arithmetic built in |
| Web API | FastAPI, Pydantic | Checks every request, and can turn a strategy's parameters into a settings form |
| Database | PostgreSQL 18 | Exact decimal columns, plus the uniqueness rules and locks that prevent duplicate orders |
| Database access | SQLAlchemy 2.1, Alembic, psycopg 3 | Mature, with versioned schema changes |
| Background work | Our own worker loops, with jobs stored in PostgreSQL | No Redis or Celery, so there is one less service to fail. An order and the reason for it are saved together |
| Binance access | Our own small client on httpx and websockets | See below |
| Frontend | React 19, TypeScript, Vite, TanStack Query, Table and Router, Tailwind CSS | A private dashboard does not need server rendering, so this is simpler than Next.js |
| Charts | Apache ECharts | One library covers value curves, allocation, heatmaps and candles |
| Money in the browser | Text values with decimal.js | Ordinary JavaScript numbers lose precision |
| Login | Argon2id passwords, authenticator codes, sessions stored on the server | Sessions can be revoked at once |
| Key encryption | libsodium sealed boxes (PyNaCl) | Lets the API encrypt a key without being able to decrypt it |
| Tests | pytest, Hypothesis, Playwright, a fake Binance server | Hypothesis generates thousands of unusual cases for sizing and P&L |
| Running it | uv, pnpm, Docker Compose, Caddy | The first three are already on your computer. Caddy only runs on the server |

**Why not ccxt or python-binance?** They would be quicker to start with, but how an order is retried would be their decision, and that is the part that must be exact. Binance also changed how requests are signed (15 January 2026) and how fill notifications work (20 February 2026), so a library has to be current on both. Our client stays small because it only covers the calls this app needs. Binance's official SDK serves as the reference.

**Why not TypeScript for everything?** One language is attractive, but Python is the better fit for writing strategies.

On your computer, only PostgreSQL runs in Docker. It will use port 5433, because another PostgreSQL is already using 5432.

## 6. How the bot trades

### The strategy interface

```python
class MyStrategy(Strategy):  # strategies/my_strategy.py
    class Params(StrategyParams):
        lookback: int  # becomes a field in the settings form

    def data_needed(self, params) -> DataNeeded:
        return DataNeeded(candles="1h", count=params.lookback)

    def evaluate(self, ctx: StrategyContext) -> Signal:
        # ctx.candles          closed candles only, oldest first
        # ctx.price            best bid, best ask, last price, and their age
        # ctx.open_positions   its own longs and shorts: id, side, price, amount left, time
        # ctx.cash_available   USDT that is free for a long
        # ctx.coins_available  coins that are free for a short
        # ctx.params           your settings
        # ctx.memory           values it saved on its last run
        return Signal.hold("shown in the log")

        # or: Signal.open_long(reason, stop_loss=..., take_profit=...)
        # or: Signal.open_short(reason, stop_loss=..., take_profit=...)
        # or: Signal.close(reason, position, fraction=...)
        # or a list of these
```

A strategy receives a snapshot and returns one or more signals. It cannot place orders, choose the order size or change limits. Adding a strategy means adding a file; the engine does not change.

**Each position is tracked on its own.** A strategy can have several longs and shorts of the same coin at once, each with its own stop-loss, take-profit and result. It can close one without touching the others.

### One decision, step by step

1. The schedule fires for one strategy and one pair.
2. The engine loads the latest candles, prices and exchange rules. Old data ends the run.
3. The strategy says what to open or close, or that there is nothing to do, with a reason. Several signals go through the next steps one after the other.
4. Balances and open orders are refreshed.
5. The position size is calculated and every risk limit is checked. Each check is saved with its limit and the actual value.
6. The order is checked against the pair's rules: step size, price tick, minimum value and open-order caps.
7. The order is saved, then sent once.
8. Fills and fees are read back, records are updated, and stop-loss and take-profit orders are placed.
9. The whole trail is written to the audit log.

Sizing and sending happen one order at a time, so two strategies can never spend the same balance.

### Position size

*Equity* below means your free and locked USDT plus the value of your coins on enabled pairs. For a long, the engine calculates these amounts and uses the smallest:

| Limit | Formula | Example |
|---|---|---|
| Allocation | free balance × allocation per trade | 6,000 × 20% = 1,200 |
| Cash reserve | free balance − minimum reserve | 6,000 − 1,000 = 5,000 |
| Per coin | equity × maximum per coin − value already held or sold short − its buy orders still open | 10,000 × 25% − 500 = 2,000 |
| Exposure | equity × maximum exposure − the same for all coins | 10,000 × 60% − 4,000 = 2,000 |
| Strategy budget, when set | budget − what the strategy's open positions were worth when they opened | 2,000 − 500 = 1,500 |
| Risk, when there is a stop-loss | equity × risk per trade ÷ loss per coin × cost per coin | 100 ÷ 5.585 × 100.30 = 1,796 |

- **Cost per coin** is the asking price plus maximum slippage and the fee.
- **Loss per coin** is that cost minus what the stop-loss would return after slippage and the fee.

In the example the asking price is 100, slippage 0.2%, the fee 0.1% and the stop-loss 95. The smallest amount is 1,200, which gives 11.96 coins. They cost at most 1,199.59 and lose about 66.80 if the stop-loss is hit. These numbers only illustrate the formula. They are not suggestions.

The free balance is without what open shorts need for buying back.

A short works the same way with your coins:

| Limit | Formula | Example |
|---|---|---|
| Allocation | free coins × allocation per trade × price | 60 × 20% × 99.99 = 1,199.88 |
| Per coin | equity × maximum per coin − open shorts of this coin | 10,000 × 25% − 400 = 2,100 |
| Exposure | equity × maximum exposure − all open shorts | 10,000 × 60% − 1,500 = 4,500 |
| Strategy budget, when set | budget − what the strategy's open positions were worth when they opened | 2,000 − 500 = 1,500 |
| Risk | equity × risk per trade ÷ loss per coin × price | 100 ÷ 5.615 × 99.99 = 1,781 |
| USDT to buy it back | (free balance − minimum reserve) ÷ loss per coin × price | 5,000 ÷ 5.615 × 99.99 ≈ 89,000 |

- **Free coins** are yours: no long bought them, no order of yours sells them, and you do not protect them.
- **Loss per coin** is what buying one back at the stop-loss costs, with slippage and the fee, minus what selling it brings.

Here the bid is 99.99 and the stop-loss 105. The smallest amount is 1,199.88, which gives 12 coins. They bring at least 1,197.60 before the fee and lose about 67.38 if the stop-loss is hit.

The quantity is always rounded down, then every limit is checked again on the final figure. If the result is below the pair's minimum order value, the order is rejected and logged. It is never rounded up.

To close a position, the bot trades whatever is left of it, or the part that the signal names. Its stop-loss and take-profit are cancelled first, then put back for any part that does not close. Other positions keep theirs. If closing a long leaves an amount too small for Binance to sell, the long is closed and the remainder joins the coins no strategy bought. A short is bought back completely, if necessary with a few coins more. The limits for opening do not apply.

### Risk settings

| Setting | Effect |
|---|---|
| Allocation per trade | Share of the free balance that one long may use, or of the free coins that one short may sell |
| Maximum per coin | Share of equity in one coin, including what you already hold. The open shorts of a coin may be worth as much |
| Maximum exposure | Share of equity in all coins together. All open shorts may be worth as much |
| Minimum cash reserve | USDT that is never spent |
| Maximum open positions | Number of different coins at once. Several longs and shorts of one coin count as one. A coin that you hold counts when it is worth more than the pair's minimum order value |
| Maximum daily loss | Stops new positions until the next trading day. Measured on equity, adjusted for deposits, withdrawals and transfers, and on the bot's positions alone. The worse result counts |
| Risk per trade | Share of equity a position may lose at its stop-loss |
| Maximum slippage | Worst price accepted, compared with the current bid or ask |
| Default stop-loss and take-profit (optional) | Used when a signal does not set its own. A short is not opened without a stop-loss |
| Protected amount per coin (optional) | Never sold |

The required settings have no built-in values, and the bot will not start until you set them. A strategy can have tighter limits than the global ones, never looser.

**Budget per strategy (optional).** A budget caps what a strategy's open positions may be worth in total, in USDT, counted when each one opens. When a position closes, its part is freed for new ones. Past profits and losses do not change the cap. It does not set money aside, so budgets can add up to more than your balance.

### Preventing duplicate orders

Binance treats an order ID as unique only among *open* orders. Once an order has filled, the same ID is accepted again, so sending a buy twice would buy twice. The guarantee has to come from this app:

1. The database allows one run per strategy, pair and scheduled time, and one decision per signal of it.
2. An order is saved with its ID before it is sent.
3. It is sent once and never resent automatically.
4. If there is no clear answer, the order is marked *unknown*, not failed. That coin is blocked while the engine asks Binance about the ID. Every request we send expires after five seconds, so an order Binance still does not know well after that was never placed.
5. Filled amounts and fees come from Binance's trade records, not from what was requested.

### Entries, stop-loss and take-profit

- Orders are limit orders that fill immediately, at your slippage limit or better. Binance cancels any part that cannot fill.
- Stop-loss and take-profit orders belong to one position. They are placed on Binance itself as soon as that position is confirmed, for the exact amount filled, and keep working if the server goes offline. For a long they sell, and for a short they buy back.
- If Binance keeps rejecting them, the engine closes the position again and logs why.
- Coins you already held do not get an automatic stop-loss.
- Binance caps open stop-type orders per pair (currently five on BTC/USDT), which caps how many protected positions can be open there.

### Emergency stop

1. Blocks every new order at once, except a stop-loss still owed to a position that has just opened. The block is saved, so a restart does not lift it.
2. Settles any unknown orders. No order that opens a position ever waits on Binance, so there is none to cancel.
3. Leaves stop-loss and take-profit orders in place, so positions stay protected.
4. Closes nothing.
5. Needs your authenticator code to lift.

### When something goes wrong

| Situation | What the bot does |
|---|---|
| No answer after sending an order | Marks it unknown, blocks that coin and asks Binance until it is settled. Never resends |
| Order partly filled | Records and protects only what filled. The rest is cancelled |
| Order rejected | Logs Binance's reason. The next scheduled run decides again |
| Same signal twice | Blocked by a database rule |
| Rate limit or temporary IP ban | Waits as long as Binance says. Orders take priority over history sync |
| Key invalid or revoked | No new orders, and a clear warning on the dashboard |
| Not enough USDT for a long or coins for a short, or the strategy's budget is used up | Rejected during sizing and logged |
| A signal wants to close a position that has just closed, for example through its stop-loss | Rejected and logged. Nothing else is closed in its place |
| Prices too old | Rejected and logged |
| Binance or the network is down | No new orders. Checks its records against Binance before trading resumes |
| Database is down | No new orders, because an order must be saved before it is sent |
| Bot or server restarts | Checks its records against Binance first, then returns to its previous state. Missed runs are skipped, not replayed |
| Records differ from Binance | Binance's figures win. The difference is logged, and the coin is paused if it cannot be explained |
| Another copy of the bot is running elsewhere | Sees bot orders it did not create, and stops trading |
| You trade by hand while the bot runs | It uses your actual balances from its next check. If you sell coins a strategy bought, that strategy's longs are reduced to match, oldest first |

### Trading in Demo Trading

On your computer, the bot's orders go to Binance Demo Trading. According to Binance it always has the same features as the real exchange, and exactly the same trading rules and limits.

- **The code is the same as for live trading**, from the signal to the stop-loss. Only the address and the key differ.
- **Binance fills the orders and charges the fees**, with virtual money. You start with the virtual funds you are given, and you can reset them on Binance whenever you like. The bot then has to be stopped first, and your history starts again.
- **The bot treats those funds like your own coins.** A short needs some of them. If you only have USDT, buy a coin by hand first.
- **Prices and order books are similar to the real ones, not equal.** Binance itself warns that a strategy that works there may not work on the real exchange.
- **It is closed for maintenance now and then**, for one to eight hours. The bot handles that like any other time when Binance cannot be reached.
- **Binance does not produce failures on request.** Lost answers, rejected orders and crashes are tested against a stand-in for Binance, on your computer.

## 7. How profit is calculated

Every Binance record becomes signed entries in a ledger, such as −100 USDT and +0.5 SOL. Balances, cost and P&L are all calculated from that ledger.

| Figure | Definition |
|---|---|
| Portfolio value | Everything in Spot, Funding and Simple Earn at current prices, in USDT |
| Net invested | Money and coins put in minus taken out, each valued in USDT at the time. Moves between your own wallets do not count. In Demo Trading, the virtual coins you start with count as put in |
| Realised P&L | Sale value − what those coins cost − fees. Converting one coin to another counts as a sale. For a short of the bot: what it got − what buying the coins back cost − fees |
| Unrealised P&L | Current value − cost of the coins you still hold. What an open short got is taken off that cost |
| Interest and airdrops | At their value on arrival, shown separately |
| Overall return | Total P&L ÷ total put in |
| Growth chart and maximum drawdown | Time-weighted, so deposits and withdrawals do not look like gains or losses |
| Win rate, average win and loss, profit factor, holding time | Based on closed trades. For your account, a trade is one sell order or convert, matched to the cost of what it sold. For a strategy, it is one long or short, from opening to closing |
| Trades and traded volume | Orders that were filled at least in part, and converts |
| Fees paid | Trading fees at their value in USDT. Withdrawal fees have a line of their own |

One check ties everything together, and must balance for every day of your history:

```
portfolio value − net invested
    = realised P&L + unrealised P&L + interest and airdrops
      + gains on coins you withdrew − withdrawal fees
```

A withdrawal is not a sale. Any gain on withdrawn coins has its own line and never counts as trading profit.

[Decision 6](decisions/0006-profit.md) has every rule in detail, such as which price counts and what happens when a record is missing.

**A trade of the bot has the same profit everywhere.** Say you hold 1 BTC bought at 20,000. A strategy opens a long with 0.1 BTC at 90,000 and closes it at 95,000. The long made 500, and your account's realised P&L rises by 500 too, because exactly the coins of that long were sold. If you sell 0.1 BTC by hand at 95,000 instead, it rises by 7,500, because your oldest coins count as sold first.

**A strategy's result is that of its longs and shorts.** What your own coins win or lose belongs to your account, not to a strategy. Each strategy's results are also saved once a day for each pair, for longs and shorts apart, so you can compare strategies over time.

## 8. What history Binance can provide

This section is about your real account. **Demo Trading** only has Spot trades, orders and balances. Everything else in this table does not exist there, and neither the coins you start with nor a reset leave a record. So a history in Demo Trading begins with the balance you have when you connect. After a reset you tell the app to start again.

| Records | How far back | Notes |
|---|---|---|
| Spot trades | No stated limit | One pair at a time. The first sweep of all 3,773 pairs, including 2,387 that no longer trade, takes about 25 minutes at half of Binance's rate limit. Later syncs check the pairs you use, plus a weekly full sweep. Pairs Binance has removed from its list cannot be requested |
| Orders | No stated limit, except cancelled or expired orders with no fills, which are archived after 90 days | |
| Deposits and withdrawals | No stated limit | 90 days per request |
| Convert | No stated limit | 30 days per request |
| Fiat deposits, withdrawals and card purchases | No stated limit | |
| Simple Earn | No stated limit | 30 days per request |
| Rewards and airdrops | No stated limit | 180 days per request |
| Small-balance conversions to BNB | Last 100, and only since 1 December 2020 | |
| Binance Pay | Last 18 months | |
| P2P trades | **Last 6 months** | |
| Transfers between your own wallets | **Last 6 months** | |
| Daily account snapshots | **Last month** | Past portfolio values are rebuilt from your records and historical prices instead |

"No stated limit" means Binance's documentation gives none. Phase 5 will show what your account actually returns.

**How gaps are handled.** Any period Binance cannot supply is shown as a gap, with the reason. Two checks also catch gaps nobody announces: a coin balance that would have gone below zero means an incoming record is missing, and the final total must match your real balance. Figures affected by a gap are marked incomplete. You can fill a gap by importing a statement exported from Binance, or by adding an entry by hand. Both stay labelled as such.

## 9. Security and isolation

### Your Binance key

There are two ways to connect:

- **Recommended:** the app creates an Ed25519 key pair and shows you the public half to paste into Binance. The private half never leaves the machine the app runs on.
- **Also supported:** you enter a classic API key and secret key. This works, but Binance now describes that key type as deprecated.

| Permission | Demo Trading, on your computer | Real account, on your computer | Real account, in production |
|---|---|---|---|
| Reading | Required | Required | Required |
| Spot trading | Needed from Phase 4 on | **Must be off** | Required |
| Withdrawals | Does not exist there | **Must be off** | **Must be off** |
| Margin loans, futures, options, transfers | Does not matter there | **Must be off** | **Must be off** |
| Restricted to known IP addresses | Optional | Optional | Required |

- Permissions of a key for your real account are checked when you connect, every time the engine starts, and daily. A failed check blocks trading. Demo Trading cannot tell the app what a key may do, but no key from there can reach your real account.
- Keys are encrypted in the database. The decryption key is kept outside the database and outside Git.
- After saving, only the last four characters of the API key are ever shown. Keys, secrets and signatures are removed from logs, and a test checks this.
- The project contains no code for withdrawals, margin or futures, and a test checks this too.
- Disconnecting stops the bot and deletes the stored key. Your synced history stays. It warns you first if stop-loss orders are still open on Binance.
- A key belongs either to Demo Trading or to your real account, and the app only ever sends it there. Each of the two has its own connection.
- One account of each kind is connected at a time, and each account keeps its own history. A new key for the same account continues that history. A different account starts a separate one, so the two never mix. Binance's user ID tells them apart.

### Signing in

- One account, created from the command line. There is no sign-up page.
- Password plus authenticator code. Sessions expire and can be revoked. Repeated failures lock the login for a while.
- Starting the bot, changing keys, loosening a risk limit and lifting the emergency stop ask for the code again.

### Keeping virtual and real money apart

There are five separate barriers, so a single mistake is not enough to send a real order from your computer:

1. The module that sends real orders is not installed locally. The code that sends the bot's orders there knows one address only: that of Demo Trading.
2. Demo Trading has keys of its own. They do not work for your real account, so an order that went to the wrong place would be refused.
3. When your real account is connected on this computer, the app refuses any key that can trade.
4. Each database is stamped *paper* or *live* when it is created. A program built for the other kind refuses to start, and a live program refuses to use Demo Trading.
5. Local and production use different databases, encryption keys and settings.

There is no switch for any of this in the app. Every page says what it shows: Demo Trading, your real account (read only), or live trading.

## 10. Database schema

Amounts and prices are `NUMERIC(38,18)`, never floating point. Times are stored in UTC. Rows that belong to one account carry its `account_id`. Detail tables, such as `ledger_entries`, get it from their parent row.

**Access and environment**

| Table | Main columns | Rule |
|---|---|---|
| `app_environment` | environment, created_at | One row. Must match the build, or nothing starts |
| `users` | username, password_hash, totp_secret_encrypted, failed_logins, locked_until | |
| `sessions` | user_id, token_hash, csrf_hash, expires_at, last_seen_at, reauthenticated_at, revoked_at | Stores hashes only |

**Accounts and market data**

| Table | Main columns | Rule |
|---|---|---|
| `exchange_accounts` | exchange, kind, exchange_user_id, account_type, maker_fee, taker_fee, history_from, connected_at, disconnected_at, updated_at, event_at | `kind` is demo or real. Only one account of each kind can be connected at a time. `history_from` is where a history in Demo Trading begins. `event_at` is when Binance last reported something about it |
| `binance_credentials` | account_kind, account_id, key_type, api_key_last4, sealed_key, permissions, status, status_reason, checked_at | One for each kind. Encrypted. Deleted on disconnect |
| `balances` | account_id, wallet, asset, free, locked, as_of | |
| `trading_pairs` | symbol, base_asset, quote_asset, status, rules, updated_at | Shared by all accounts. `rules` is what an order has to respect |
| `prices` | account_kind, asset, at, usdt, pairs | What a coin was worth at a full minute or at the end of a day. Never changes. `pairs` says where the price comes from. Demo Trading has prices of its own |
| `current_prices` | account_kind, asset, usdt, at | Replaced about once a second |
| `candles` | account_kind, symbol, interval, open_time, open, high, low, close, volume | For the strategies. Complete ones only. Demo Trading has candles of its own |

**History: what Binance returned, and what is worked out from it**

| Table | Main columns | Rule |
|---|---|---|
| `sync_jobs` | account_id, stream, trigger, status, attempts, progress, started_at, finished_at, error | |
| `sync_coverage` | account_id, stream, scope, from_time, to_time, status, reason | Drives the gap display |
| `raw_records` | account_id, stream, binance_id, payload, origin, fetched_at | Unique per account, stream and binance_id. Never changed |
| `transactions` | account_id, raw_record_id, type, symbol, order_id, occurred_at, origin, note, duplicate_of | |
| `ledger_entries` | transaction_id, asset, amount, wallet, role, usdt_value, price_source | Signed amounts. A balance is their sum |
| `balance_differences` | account_id, asset, ledger_amount, binance_amount, difference, explanation, checked_at, since | |

**Profit: worked out again from the history after every sync**

| Table | Main columns | Rule |
|---|---|---|
| `figures` | account_id, wanted, done, as_of, worked_out_at, prices_done, prices_total, error | One row per account. The figures are up to date when `wanted` and `done` are equal |
| `lots` | account_id, number, asset, transaction_id, acquired_at, quantity, cost_usdt, remaining | |
| `lot_disposals` | account_id, number, lot_number, transaction_id, kind, asset, symbol, order_id, occurred_at, quantity, proceeds_usdt, fee_usdt, cost_usdt, realised_pnl, held_seconds | Without a `lot_number`, no record says where the coins came from |
| `portfolio_snapshots` | account_id, day, value, put_in, taken_out, realised, unrealised, rewards, withdrawn_gains, withdrawal_fees, trading_fees, trades, growth_index, complete | One row per day. `complete` is false when a gap affects the figures |
| `snapshot_assets` | account_id, day, asset, quantity, price, value, cost, in_shorts, shorts_entry | `in_shorts` is what open shorts sold and will buy back. What they got for it, `shorts_entry`, is taken off `cost` |
| `figure_gaps` | account_id, kind, asset, from_day, to_day, quantity | What is missing, and which days it affects |

**Strategies and bot**

| Table | Main columns | Rule |
|---|---|---|
| `strategy_files` | name, description, fields, code_hash, error, found_at | What is in the `strategies` folder. `fields` becomes the settings form |
| `strategies` | name, file, status, version, created_at, active_since, problem, archived_at | Deleting archives it, so past trades keep their strategy. `problem` is why it cannot run |
| `strategy_versions` | strategy_id, number, parameters, run_every, risk_limits, budget_usdt, code_hash, created_at, created_by | Never changed. An edit adds a version |
| `strategy_pairs` | strategy_id, symbol, enabled, changed_at, reason | `reason` is there when the engine switched it off |
| `strategy_memory` | account_id, strategy_id, symbol, state, updated_at | |
| `strategy_daily` | account_id, strategy_id, symbol, side, day, opened, closed, realised_pnl, unrealised_pnl, fees_usdt, value_open | One row per account, strategy, symbol, side (long or short) and day. Can be rebuilt from fills and prices |
| `risk_settings` | version, every limit in section 6, protected_amounts, created_at, created_by | An edit adds a version |
| `daily_risk` | account_id, day, opened_at, opening_equity, equity, transfers, pnl, positions_pnl, opening_positions, lowest_pnl, limit_hit_at, amounts, last_fill_id, updated_at | The daily loss limit goes by the lowest point of the day, of `pnl` or `positions_pnl` |
| `bot_state` | status, reason, changed_at, changed_by, started_at, trouble, trouble_since, last_run_at, checked_at, account | One row. Start and stop are saved here, so there is no separate table for commands |
| `programs` | name, started_at, seen_at, problem | Whether the sync program, its listener and the engine are running |

**Decisions, orders and audit**

| Table | Main columns | Rule |
|---|---|---|
| `evaluations` | account_id, strategy_id, version_id, symbol, scheduled_at, started_at, finished_at, market, error | One run. Unique per strategy, symbol and scheduled_at. `market` is what the strategy saw |
| `signals` | evaluation_id, number, kind, reason, request, indicators | What the strategy wanted in that run, in its order: hold, open long, open short or close |
| `risk_decisions` | signal_id, approved, explanation, quantity, limit_price, limiting_rule, checks, risk_version, created_at | One per signal. `checks` holds every rule with its limit, actual value and result |
| `orders` | account_id, strategy_id, decision_id, position_id, client_order_id, binance_order_id, list_client_id, binance_list_id, symbol, side, purpose, requested_quantity, limit_price, stop_price, then_stop_loss, then_take_profit, executed_quantity, executed_usdt, realised_pnl, status, status_reason, ended_by, balance_before, balance_after, created_at, sent_at, finished_at | client_order_id is unique and saved before sending. `position_id` is the position that it closes or protects, so its fills can still be matched after a restart. A stop-loss and its take-profit share a list ID |
| `order_events` | order_id, from_status, to_status, note, payload, occurred_at | Can be added to, never edited or deleted |
| `fills` | account_id, order_id, symbol, side, binance_trade_id, price, quantity, value_usdt, fee, fee_asset, fee_usdt, occurred_at | Unique per account, symbol and binance_trade_id |
| `positions` | account_id, strategy_id, symbol, side, order_id, quantity, remaining, entry_price, entry_usdt, entry_left, fees_usdt, stop_loss, take_profit, protection, protection_note, refusals, realised_pnl, opened_at, closed_at | One row for each long and each short. `entry_usdt` is what a long cost with its fee, or what a short brought without it. `remaining` is what is left of the position, and `entry_left` its part of that. A short always has a stop-loss |
| `position_closes` | position_id, fill_id, kind, quantity, entry_usdt, exit_usdt, fee_usdt, realised_pnl, closed_at | Each part of a position that was closed, and what closed it, including coins of a long that you sold by hand. Unique per position and fill |
| `audit_log` | occurred_at, actor, category, severity, event, related_ids, details | Can be added to, never edited or deleted |

Two rules keep the figures honest:

- **Portfolio figures come only from the history tables.** The bot's tables add which strategy was responsible, matched by Binance's trade ID, so a bot trade is never counted twice.
- **Virtual and real money never meet.** Demo Trading and your real account are two accounts with separate histories, and no figure covers both.

## 11. Implementation plan

All ten pages exist from Phase 1. Until a page has real data, it says what is not connected yet. It never shows sample figures.

| Page | Contents | Filled in |
|---|---|---|
| Dashboard | Value, available balance, invested, P&L, return, fees, trade count, allocation | Phase 3 |
| Portfolio | Holdings by coin and wallet, cost, current value, history gaps | Phases 2 and 3 |
| Analytics | Value and growth, P&L, daily to yearly performance, allocation over time. Win rate, average win and loss, profit factor, drawdown, volume and holding time. Results by coin and pair, and day by day for each strategy | Phase 3, strategies in Phase 4 |
| Transaction History | Deposits, withdrawals, trades, orders, fees, converts and transfers, with search and filters | Phase 3 |
| Trading Bot | Status, start, stop and emergency stop. Active strategies and pairs, open positions, available balance, capital allocated, recent signals and orders, daily P&L, run time, last run | Phase 4 |
| Strategies | Create, edit, archive, pause and resume, for a whole strategy or a single pair. Parameters, schedule, budget and run history. Pairs come from Binance's live list, and only those open for Spot trading can be enabled | Phase 4 |
| Open Positions | Every open long and short with its entry price, stop-loss, take-profit and unrealised P&L. The closed ones with their exit price and profit. The coins that the strategies trade | Phase 4 |
| Order History | Every bot order with its signal, risk checks, fills and reason. Rejected ones too | Phase 4 |
| Risk Management | All limits and strategy budgets, how much of each is used, daily loss | Phase 4 |
| Settings | Binance connection, sync, errors, sign-in | Phases 1 and 2 |

The look is a dark, compact trading terminal: one accent colour, digits that line up in columns, and gains and losses marked with a sign as well as a colour. Tables and charts reflow for phones. You will see the Dashboard design in Phase 1 before the other pages are built on it.

### Phase 1: Foundation

**Builds:** Git repository, PostgreSQL, schema migrations, the paper/live stamp, sign-in, the dashboard with all ten pages, and automated checks for tests, types and leaked secrets.

**Done when:**
- You can sign in with a password and authenticator code, and end all sessions.
- You are happy with the look of the Dashboard, and every page works at desktop and phone sizes.
- A program started against the wrong kind of database refuses to run.

**From you:** choose your password when the setup command asks.

### Phase 2: Binance connection and history

**Builds:** key setup and permission checks, the read-only client with rate limiting, balances, open orders, every record type in section 8, gap tracking, manual and scheduled sync, and starting again after a reset in Demo Trading.

**Done when:**
- For every coin, your history adds up to your balance in Demo Trading, or the difference is listed with a reason.
- Running the sync twice changes nothing.
- An interrupted sync continues where it stopped.
- A key for your real account that can trade or withdraw is refused.
- In tests with several accounts, their histories never mix.

**From you:** a key from Demo Trading, which you enter in the app yourself.

The parts for your real account are built and tested against a stand-in for Binance. Checking them with the real one, and importing a statement, moved to Phase 5.

### Phase 3: Portfolio analytics

**Builds:** historical prices, cost matching, P&L, the daily value series, charts with date ranges, searchable tables and trading statistics.

**Done when:**
- The check in section 7 balances for every day of your history.
- Hand-worked examples match exactly, including fees paid in BNB, converts, withdrawals and missing records.
- You have compared the main figures with what Binance shows for Demo Trading. Binance shows the average cost of a coin and this app the cost of the oldest coins, so cost and unrealised P&L can differ.

**From you:** that comparison.

### Phase 4: Trading engine, in Demo Trading only

**Builds:** the strategy interface and loader, position sizing, risk limits, strategy budgets, orders in Demo Trading, fill notifications, reconciliation with Binance, order tracking, a record of each long and short, stop-loss and take-profit, daily strategy results, the emergency stop, the audit log and the five bot pages. Tests use a stand-in strategy that returns a scripted list of signals.

**Done when:**
- Thousands of generated cases never break a limit or a strategy's budget.
- Several longs and shorts of one coin can be open at once. Closing one leaves the others and their stop-losses untouched.
- Each strategy's daily results add up to the results of its positions.
- Every row of the "When something goes wrong" table has a passing test, including crashes just before and just after an order is sent.
- One screen shows the signal, every risk check and the outcome for any order or rejection.
- A full order cycle passes in Demo Trading, for a long and for a short: opening it, its stop-loss and take-profit, and closing it.
- Tests prove that the local build cannot send an order to any other address.
- The bot runs unattended in Demo Trading for several days with no unexplained difference.

**From you:** a key from Demo Trading that may trade, your risk settings, your first strategy (as a file, or as rules for me to turn into one), and a few days with this computer left on for the unattended run.

**Still open:** the full order cycle in Demo Trading and the days of running unattended, because both need what comes from you. Everything else is built, and tested against a stand-in for Binance. [Decision 7](decisions/0007-trading-engine.md) explains how it works, and [decision 9](decisions/0009-long-and-short.md) what longs and shorts are.

### Phase 5: Live trading

It starts with your real account on this computer, read-only. The bot does not trade there until its history is right.

**Builds:** importing a statement if there are gaps, correcting the cost of a deposit by hand, the live order module, the production build, server setup and backups.

**Done when:**
- For every coin in your real account, your history adds up to your balance, or the difference is listed with a reason. You have compared the main figures with the Binance app.
- The Phase 4 failure tests also pass for the live module, against a stand-in for Binance.
- Tests prove that the local build cannot send a real order.
- A database backup has been restored successfully.

**From you:** a read-only key for your real account. If there are gaps, one statement exported from Binance: I could not confirm that file's layout from Binance's documentation, so I need a real one to work from. Then a server, and the real trading key. You enter the keys and you press Start. I will not handle your real keys, or place or start real trades.

### Phase 6: Finish

**Builds:** interface polish, end-to-end tests, a security review, and guides for setup, deployment, recovery and creating Binance keys.

**Done when:**
- Following the guides on a clean machine gives a working system.
- Every security finding is fixed or listed with a reason.

## 12. Later decisions and known limits

### To decide by Phase 5

- **Server.** It needs a fixed IP address, because Binance only allows trading on keys restricted to known addresses. It must run all the time, so hosts such as Vercel do not fit. It must also be in a location Binance serves: API calls from some countries, including the US, are refused. We should test from the server before you commit to it.
- **Access to the live dashboard.** Either a private network such as Tailscale, or a public HTTPS address. I suggest the private network, since you are the only user.
- **Alerts.** These are not in your spec. While the dashboard is closed, nothing would tell you that the bot has stopped or hit its loss limit. Telegram or email alerts would fit into Phase 5 if you want them.

### Known limits

- A stop-loss limits the planned loss, not the worst case. When the price jumps, it can fill at a worse one.
- A short sells coins that you own, so how many shorts are possible depends on your coins. Their price moves too, whatever the bot does.
- Binance does not document how much USDT it sets aside for the stop-loss of a short. The first short in Demo Trading will show it. The bot is built to work with any amount.
- Results in Demo Trading are not a promise. Its prices are only similar to the real ones, so live results will differ.
- Demo Trading is Binance's. If it is closed, or Binance ends it, practising needs a simulator of our own.
- Risk levels and strategy rules are your decisions. The app enforces them but does not recommend any.

## 13. Sources

Checked on 22 December 2026, those about Demo Trading on 23 December 2026, and those about profit on 24 December 2026.

- [Binance Spot REST API](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md): order IDs, unknown outcomes, trade history rules, request expiry
- [Binance Spot API changelog](https://github.com/binance/binance-spot-api-docs/blob/master/CHANGELOG.md): signing change, removal of the old fill notifications
- [API key types](https://github.com/binance/binance-spot-api-docs/blob/master/faqs/api_key_types.md): Ed25519 recommended, HMAC deprecated
- [Demo Mode](https://github.com/binance/binance-spot-api-docs/blob/master/demo-mode/general-info.md): addresses, limits, prices that are similar but not equal
- [Demo Mode changelog](https://github.com/binance/binance-spot-api-docs/blob/master/demo-mode/CHANGELOG.md): maintenance
- [How to use Binance Demo Trading](https://www.binance.com/en/support/faq/detail/9be58f73e5e14338809e3b705b9687dd): API keys, resetting the virtual funds
- [Error codes](https://github.com/binance/binance-spot-api-docs/blob/master/errors.md): 90-day order archive
- [Filters](https://github.com/binance/binance-spot-api-docs/blob/master/filters.md): how many stop orders and how much of a coin a pair allows
- [Average cost in the Binance wallet](https://www.binance.com/en/support/faq/detail/5ead600338e1407fafce45c17ee97319): changes with every purchase
- [Token P&L on Binance Spot](https://www.binance.com/en/support/faq/detail/178e5c736a0c42529ac1ea2e89b0dc88): how Binance works out its own profit figures
- [Binance's official Python SDK](https://github.com/binance/binance-connector-python): history limits for deposits, transfers, P2P, Pay, convert and rewards
- [How to create API keys on Binance](https://www.binance.com/en/support/faq/detail/360002502072): trading requires IP restriction
- [Binance developer forum on error 451](https://dev.binance.vision/t/api-error-451-unavailable-for-legal-reasons/13828): refused locations
- Pair counts, rate limits and the BTC/USDT rules came from Binance's live `exchangeInfo` response
