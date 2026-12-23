# 4. The Binance connection and your history

**Decided:** December 2026, Phase 2. Tested against a stand-in for Binance, not yet with a real
account.

Every figure in later phases is worked out from this history. So it has to be complete, or say where
it is not.

This is about your real account. [Note 5](0005-demo-trading-first.md) says what is different in Demo
Trading, which comes first.

## The connection

- **Only the sync program contacts Binance.** The web API shows what is in the database and stores
  requests there. It can lock your key away but not open it: the key that opens it is in
  `deploy/local/.env.worker`, which only the sync program reads.
- **The app can only read.** Its requests come from a fixed list, in
  `backend/app/binance/endpoints.py`. Anything else is refused before it is sent, and a test keeps
  orders, withdrawals, margin and futures out of the code.
- **A key that can do more than read is deleted.** That includes permissions that Binance adds later
  and this app does not know. The check happens when you connect and before every sync.
- **The app stays well below Binance's limits**, at half or three quarters of each. Going over them
  can get your internet address banned for days.

## The history

- **Records stay exactly as Binance sent them.** The database refuses to change or delete them. Your
  history is worked out from them, so after a correction in this app `uv run bot rebuild-history`
  works it out again without asking Binance.
- **Nothing is guessed.** A record that is not final yet waits. One that this app does not
  understand stays out of your history and is shown on the Portfolio page, with the reason.
- **A sync can stop at any moment.** Records are saved together with how far the reading got, so the
  next one goes on from there. Reading something twice changes nothing.
- **Some of it is read again on purpose.** Every sync reads the last seven days again, because
  Binance can still add or finish records. Pairs you have traded are checked every time, and all the
  others once a week, because Binance has no list of every trade.
- **Every coin is checked against your balance on Binance.** The balance is read twice, so that it is
  certain which trades it includes. A difference is shown with its reason. Until it is solved,
  figures for that coin cannot be trusted completely.
- **There are two clocks.** Records and periods use Binance's clock. When something ran uses this
  computer's.

## How amounts are read

Binance's documentation does not always say whether an amount includes the fee. These readings were
checked with example records:

| Record | Reading | Checked with |
|---|---|---|
| Withdrawal | The network fee comes on top of the amount | 28.75 + 0.25 XRP is a round 29 |
| Bank withdrawal | The fee comes on top of the amount | 28.49 + 1.50 GBP is the 29.99 that was asked for |
| Card purchase | The amount paid includes the fee | 4.462 LUNA × 4.437472 + 0.20 EUR is the 20.00 paid |
| Small balances turned into BNB | The fee is taken from the BNB shown | The rate on 4 August 2021 was 323.2 USDT for one BNB, as on the market. The other reading gives 316.9 |

**Only your real account can confirm these.** Each would show up as a difference on the Portfolio
page, or as a record that this app does not understand:

- whether Simple Earn rewards are listed a second time under "Rewards and airdrops"
- whether Binance Pay transfers are listed a second time as deposits or withdrawals
- where the money from a card sale goes, and which side of a P2P trade pays which fee
- what taking coins out of a locked Simple Earn product early costs
- whether lists without a stated limit really go back to the beginning

## Not built yet

**Importing a statement.** Binance does not document the layout of that file, so this needs one real
file to work from. Until then, what is missing can be added by hand, one entry at a time. Those
entries are always listed as added by you.
