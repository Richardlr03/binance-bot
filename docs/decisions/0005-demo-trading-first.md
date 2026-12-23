# 5. Demo Trading first

**Decided:** 23 December 2026, when Phase 2 was already built for the real account. Tested against a
stand-in for Demo Trading, and with a real key the same day.

On this computer the app works with Binance Demo Trading: Binance's own practice environment, with
virtual money. The real account follows in Phase 5.

## Why not a simulator of our own

The plan had one. Demo Trading is the better place to practise, because the bot's orders go through
the same code as later with real money, and Binance itself applies its rules, fees and limits. A
simulator would have to imitate all of that, and its mistakes would look like mistakes of the bot.

It has three limits:

- Its prices are only similar to the real ones. Binance warns against expecting the same results.
- It is closed for maintenance now and then.
- It does not produce failures on request. The tests do that, with a stand-in for Binance.

## How virtual and real money stay apart

- **A setting decides, and no page can change it.** `BOT_BINANCE_ACCOUNT` is *demo* or *real*, and
  demo when it is missing. A program for live trading refuses to start with demo.
- **It is a setting of its own.** Paper or live says whether real orders are possible. This computer
  stays *paper* when it reads your real account.
- **Each of the two has its own address, key and history.** A key is stored for one of them and only
  ever sent there. When Binance does not accept a key, the message says that it may be one from the
  other place, because the two pages for making keys look the same.
- **Demo Trading cannot say what a key may do.** So the app does not check that there. For your real
  account it does, and it deletes a key that can do more than read.

## Where a history in Demo Trading begins

The virtual coins that you are given leave no record that the app can read, and neither does a reset.
So a history there cannot be read from its beginning. It begins when you connect, with the balance of
that moment.

- **The moment is exact.** The app reads the balance, then Binance's clock, then the balance again,
  until both balances are the same. So for every trade it is certain whether the balance includes it.
- **Older trades are kept but do not count.** They are part of the balance already.
- **After a reset, you start the history again**, on the Portfolio page. The app cannot tell a reset
  from a trade that it has not found, so it asks instead of deciding for you.
- **The coins at the beginning will count as money put in**, at the market price of that moment. So
  they will not look like a profit in Phase 3.

Two other ways were left out. Working the first balance out backwards from old trades gives wrong
figures after a reset, without any sign of it. Correcting differences automatically would hide every
mistake of this app.

## Finding trades on new pairs

Binance lists trades one pair at a time, and more than a thousand pairs are open. So when a coin does
not add up, the app looks at the pairs of that coin, the most likely ones first, and stops as soon as
everything is explained. It looks at a pair again when the difference has changed, and otherwise once
a day. Every pair is also checked once a week.

## What a real key has shown

On 23 December 2026:

- A key with a secret key (**System-generated**) works.
- Demo Trading says which account a key belongs to. Without that, the app would not connect.
- Real trades add up exactly: a buy that Binance filled in 19 parts, with its fees in BTC, and a sale
  with its fee in USDT.

Still open:

- whether Demo Trading offers **Self-generated** keys too
- what a reset does with old trades. The app ignores them either way
