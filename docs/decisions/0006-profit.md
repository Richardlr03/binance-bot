# 6. How profit is worked out

**Decided:** 24 December 2026, Phase 3. It fills in the details that section 7 of
[the plan](../proposal.md) leaves open. Changed on 25 December 2026: a trade of the bot counts for the
position that it opens or closes, as [decision 9](0009-long-and-short.md) explains.

The arithmetic is in `backend/app/portfolio/profit.py`. It reads nothing and saves nothing, so tests
can check it against examples worked out by hand.

## One equation holds for every day

```
portfolio value − (put in − taken out)
    = realised P&L + unrealised P&L + interest and airdrops
      + gains on coins you withdrew − withdrawal fees
```

Whatever happens changes both sides by the same amount. The tests check this for every day of
made-up histories, also for random ones in which records are missing.

## What something was worth

- **Both sides of a swap are worth the same.** A swap is a trade, a convert, small balances turned
  into BNB, a card purchase or a P2P trade. The side with the most certain price decides: USDT, then
  other money, then BTC, ETH and BNB, then the rest.
- **Everything else has the market price of that minute**: the last price on Binance before it began.
  A coin without a USDT pair is priced through another coin, such as BTC.
- **A day ends at 00:00 UTC**, with the last price before it.
- **A price can be 24 hours old at most.** Older than that counts as no price.
- **A coin that has just been listed** has the first price after its first minute of trading, if that
  comes within a week. Many rewards arrive shortly before a coin can be traded.
- **Demo Trading has prices of its own.** They are close to the real ones but not equal, so the two are
  stored apart.

## What coins cost

- **When you trade by hand, the oldest coins count as sold first**, over all your wallets together.
  Moving coins between wallets changes nothing. Coins that a long of the bot bought come last.
- **When the bot closes a long, exactly the coins of that long are sold.**
- **What an open short got is taken off the cost of its coin** until the coins are bought back. Buying
  them back closes a trade, and its result is that of the short.
- **A purchase costs what you paid, with its fees.** The fees of a sale are taken off its result.
- **A fee in BNB is a small sale of BNB.** Its value belongs to the trade. If that BNB had cost less,
  the difference is a gain of its own.
- **USDT always costs 1 USDT.** The plan measures everything in USDT, so it has no profit.

## What is not trading profit

| What happens | How it counts |
|---|---|
| A deposit, or coins that someone sends you | Put in, at the market price on arrival |
| The virtual coins you start with in Demo Trading | Put in |
| A withdrawal, or coins that you send to someone | Taken out, at the market price. A gain on those coins has a line of its own |
| Money that a card or a bank paid for a purchase | Put in, and spent at once |
| Interest, airdrops and other rewards | On the line "Interest and airdrops", at the market price on arrival. Later changes of that price are normal profit |

## When something is missing

Nothing is made up. The figures that a gap affects are marked, and the page says what is missing.

- **You used coins that no record explains.** They count as put in when you used them, at the price of
  that moment. So they bring neither a gain nor a loss.
- **A deposit or reward that Binance records up to two days later** explains such coins after all.
- **Binance has no price for a coin.** A swap then counts as worth what the given coins had cost. At
  the end of a day, such a coin counts as 0.
- **Your balance differs from your history.** The figures follow Binance's balance. The difference
  counts as put in or taken out today. The Dashboard mentions it from 0.1% of your portfolio on, and
  the Portfolio page always lists it.

## Growth, return and largest fall

- **Growth** measures how well the money did, however much of it there was. Each day compares the
  value at the end, plus what was taken out, with the value before, plus what was put in. The days are
  multiplied. Days with less than 1 USDT in the account are left out, because cents would look like
  large gains.
- **Overall return** is your whole profit compared with all the money you ever put in. So it differs
  from growth when you put money in at different times.
- **The largest fall** is the deepest drop of the growth, from a high to the next low.

## Trading statistics

- **A closed trade is an order or a convert that sold a coin**, or an order that bought coins back to
  close a short. Its result is what it brought, without its fees and without the cost of the coins.
  An order that opens a short closes nothing.
- **Money is not a coin here.** Exchanging USDC for USDT closes no trade.
- **A sale of coins without a known cost is left out**, and the page says how many there were. So are
  small balances turned into BNB, card sales and P2P trades. Their results are part of your realised
  P&L, on a line called "Other exchanges".
- **The profit factor** is what the winning trades brought for each USDT that the losing ones cost. It
  stays empty while no trade has lost anything.
- **The average holding time** is the time from purchase to sale. When a trade sold coins from several
  purchases, it uses their average by quantity.
- **Trading fees** do not include withdrawal fees, which have a line of their own.

## When it is worked out

The sync program works everything out again after every sync, and after every entry that you add or
remove by hand. All figures are replaced at once, so a page never shows half of the old ones and half
of the new ones. Between two syncs, the pages combine these results with prices that are a few seconds
old.

Working everything out again is simpler than adding to the last result, and it cannot leave old
mistakes behind. With 50,000 trades over three years it takes 10 to 15 seconds, and twice as long the
first time.

## Differences from Binance's own figures

Amounts, orders and the value of your portfolio should agree with Binance. Profit does not have to,
because Binance works it out in another way. It says itself that its profit figures are only for
reference.

- **Cost.** Binance shows an
  [average cost](https://www.binance.com/en/support/faq/detail/5ead600338e1407fafce45c17ee97319) that
  changes with every purchase. This app uses the oldest purchase, as you decided. So cost and
  unrealised P&L can differ once you have bought at several prices and sold a part.
- **Fees.** Binance does not say whether its figures include them. Here they always do.
- **Airdrops.** Binance gives them
  [a cost of 0](https://www.binance.com/en/support/faq/detail/178e5c736a0c42529ac1ea2e89b0dc88), so
  their whole value is part of its P&L. Here it is on the line for interest and airdrops.
- **Days.** Both begin at 00:00. Here that is UTC. Binance's page does not name a time zone.
