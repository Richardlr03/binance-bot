# 9. Long and short positions

**Decided:** 25 December 2026. It changes section 6 of [the plan](../proposal.md) and parts of
decisions [6](0006-profit.md) and [7](0007-trading-engine.md).

The point of the bot is to see how well a strategy chooses when to open a long, when to open a short,
and when to close each one. Before this, it could only buy and sell. A sale always closed a buy, and
it could also sell your own coins for good.

## Every long and every short is a position of its own

| | Opening it | Closing it | It wins when the price |
|---|---|---|---|
| Long | buys coins with your USDT | sells them | rises |
| Short | sells coins that you own | buys them back | falls |

- **A short never closes a long, and a long never closes a short.** Only a signal that names a
  position, its stop-loss or its take-profit closes it. So both can be open for the same coin at the
  same time, each with its own entry price, stop-loss, take-profit and result.
- **Every one of these is a real Spot order**, in Demo Trading for now. Nothing is simulated or
  borrowed. There is still no margin trading and no Futures.
- **Binance Spot knows no positions**, only orders and coins. So the bot keeps them in its own records
  and compares the coins and orders behind them with Binance.

An example without fees, with 10,000 USDT and 0.2 BTC of your own, and 0.1 BTC in each position:

| Price | What happens | Long | Short | USDT | BTC |
|---|---|---|---|---|---|
| 50,000 | The strategy opens a long | 0 | | 5,000 | 0.3 |
| 49,000 | It opens a short. The long stays open | −100 | 0 | 9,900 | 0.2 |
| 47,000 | It closes the short | −300 | **+200** | 5,200 | 0.3 |
| 51,000 | It closes the long | **+100** | | 10,300 | 0.2 |

At the end you have your 0.2 BTC again, and 300 USDT more.

## What a short needs

- **Coins that are free.** They are in your Spot wallet, no long bought them, no order of yours is
  selling them, and you do not protect them. Without any, the short is turned down like a long
  without USDT, and the order history says why. The form of a strategy shows how many there are for
  the pairs that you choose.
- **USDT to buy them back.** What a short got is not free for anything else until it closes. Neither
  is the most that it can lose until its stop-loss, with the fee and at your slippage limit. A short
  is made smaller when there is less than that.
- **A stop-loss**, from the strategy or your general one. A price can rise without an end, so without
  one nothing would limit the loss. The database refuses such a short too.

## Limits

A short is limited like a long of the same size.

- **Allocation per trade** is a share of your free USDT for a long, and a share of your free coins for
  a short.
- **Maximum per coin and maximum exposure** count a long together with everything that you hold. For a
  short they count only the open shorts, because the coins that it sells were counted before.
- **The budget of a strategy** counts what its longs and shorts were worth when they opened.
- **The maximum daily loss** watches two results, and the worse one counts: that of your whole account
  and that of the bot's positions alone. While a price rises, a short loses, but your account does not
  show it. It only gains less than it would have.

## On Binance

- **The stop-loss of a short buys at the market price** when the price rises to it. Its take-profit is
  a waiting limit order below the price. Binance links the two, as for a long.
- **Binance's documents do not say how much USDT it sets aside** for a stop-loss that buys. The bot
  works with any amount: the tests use none, the value of the order, and a fifth more. If Binance
  still refuses it three times because USDT is missing, the bot buys the short back at once and
  switches the pair off, because the next short would end in the same way.
- **A few coins more are bought back** when the fee is taken from them, because the amount has to be a
  round number for Binance, or because less would be below its smallest order. What is too much becomes
  yours.
- **The bot's own orders for a short never use the USDT of another one.** Your own orders can. If one
  leaves too little to buy a short back, the bot says so in its log.

## What a strategy can say

`open_long`, `open_short`, `close` with the position it means, or `hold`. It can also return several
of them, for example to close a long and open a short in the same run. Each one is decided and carried
out on its own, in that order.

`buy` and `sell` are gone, and with them the sale of a share of everything, including your own coins.
The bot only sells those through a short, and buys them back.

## Profit

There are two views, and both are right:

- **Positions:** what the bot made of its longs and shorts. This is on the pages Open positions,
  Strategies, Trading bot and Order history, and in "Profit by strategy" on Analytics.
- **Your account:** everything you own, whoever traded it. This is on the Dashboard, the Portfolio page,
  the rest of Analytics and in the Transaction history.

**For your account, a trade of the bot now counts for the position that it opens or closes.** Closing a
long sells exactly the coins which that long bought. Opening a short brings no profit yet, and buying
the coins back does. So the same trade has the same profit on every page. Only when fees are paid in
BNB, tiny differences are possible, because the two views take the price of BNB from different places.
When you trade by hand, your oldest coins still count as sold first.

**While a short is open**, its coins are not in your account, but they will come back. So what it got
for them is taken off the cost of the coin until then. The unrealised P&L of that coin then covers your
own coins and the short together, and the Portfolio page says how much was sold.

## What was there before

Migration 0006 turns every buy of the bot into a long, with its orders, stop-loss and results. If a
strategy sold your own coins, that order stays in the order history without a position.
