# 8. Current prices

**Decided:** 25 December 2026, by the owner. Before that, the app asked Binance for the prices every
ten seconds, and the pages asked the app every ten seconds, so a price could be 20 seconds old.

## Two ways into one list

- **Binance sends the last price of each coin by itself**, about once a second, over a connection that
  stays open. Everybody can see these prices, so it needs no key. It does not count towards the limits
  of requests either.
- **Every ten seconds the app also asks for them in the usual way.** This is the check. It brings
  what a lost message left out, and the prices of coins that nobody trades at the moment.
- **While no price comes by itself, the app asks every two seconds**, and keeps trying to open the
  connection again.
- **The newest price wins.** Both ways fill one list with the last price of every pair. An answer
  replaces everything in it, except what came by message after the question was sent.

The times of a message and of an answer are not compared. The last message about a quiet coin can be
minutes old and still right, or old because a later one got lost. Only the next answer can tell.

Nothing but a price is ever taken from a message. Balances, trades and orders are read as before: a
message about your account only says that something changed, and the normal sync reads what it was.

## When the connection counts as quiet

- **The connection always includes the price of Bitcoin**, whether you have any or not. Bitcoin is
  traded all the time, so when not even its price comes, the market is not the reason.
- **After five seconds without any price**, the app asks every two seconds. When the connection ends,
  it does so at once.
- **After half a minute without any price**, it closes the connection and opens a new one. When that
  fails, it waits a second before the next try, then two, and so on up to a minute.
- **The log says once** that the prices stopped coming, and once that they are back.

It listens to 200 pairs at most, because all of them stand in the address of the connection, and
Binance refuses one that is too long. With more than that, the others still get a price every ten
seconds.

## What the pages show

- **Dashboard, Portfolio, Trading bot, Open positions and Risk management ask the app for new figures
  every second.** These requests stay on this computer. A page that nobody can see does not ask.
- **A page is read from one moment.** Prices change while it is put together, and without this a total
  could now and then differ from its parts.
- **The pages of the bot combine two things:** your coins and money as the engine last saw them, and
  the newest prices. If those are more than 15 seconds older than the engine's own, because the sync
  program is not running, the engine's prices are used.
- **Analytics is loaded again once a minute**, and when your history changes. Its shortest period is a
  day, so seconds do not matter there.
- **The terminal only lists requests that changed something or failed.** An open page would otherwise
  write more than a line every second.

## What did not change

**The bot does not trade on these prices.** Before every run and every order the engine asks Binance
itself, and checks the limits with that answer. The comparison every half minute, the daily loss and
the records of the engine work with its own prices too. So a mistake in this part can show a wrong
figure on a page, but it cannot cause an order.

## What was measured

On 25 December 2026. First, how often Demo Trading sends a price:

| Pair | Prices in 8 minutes | Longest time without one |
|---|---|---|
| BTCUSDT | 456 | 3.0 s |
| ETHUSDT | 387 | 5.0 s |
| SOLUSDT | 372 | 4.0 s |
| BNBUSDT | 332 | 6.0 s |
| USDCUSDT | 451 | 3.0 s |

Nothing comes while nobody trades a coin. Its last price is still the right one then.

Second, how old a price gets before the next one is there:

| | Saved by the app | On an open page |
|---|---|---|
| While prices come by themselves | Half of the time under 0.7 s, 1.8 s at most | Half of the time under 1.4 s, 99% under 2.5 s, 3 s at most |
| While the app has to ask | 2.1 s at most | About 3 s at most |

This is Bitcoin with Binance's real prices, over two minutes. In one of them the connection was cut and
came back. A page adds up to a second, because that is how often it asks.

What it costs:

- **Requests:** the check every ten seconds uses about 24 of the 6,000 units that Binance allows in a
  minute. Asking every two seconds uses 120.
- **This computer:** reading and saving the prices takes less than 2% of one processor core. An open
  page takes 2 to 4% in the app and 1 to 5% in the browser, with three years of days in the chart.
