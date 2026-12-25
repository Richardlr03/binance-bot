# 3. Dashboard design

**Decided:** December 2026, Phase 1. Portfolio, Analytics and Transaction History follow it since
Phase 3, and the pages of the bot since Phase 4.

- **Colour always means something.** Green is a gain, red is a loss and amber needs attention.
  Everything else is graphite, with one paper-coloured accent. Gains and losses also carry a sign, and
  the two colours differ in lightness, for people who confuse red and green.
- **The money adds up on screen.** "How it adds up" goes from the money put in to the portfolio value,
  the check from section 7 of the plan. If something is missing, a "Not explained" line appears.
- **The chart shows profit as a gap.** One line is the portfolio value, the other is the money put in.
  The space between them is the profit or the loss, so a deposit never looks like a gain.
- **Pointing at a day changes the whole top half** to that day: the value, the return and the sum.
  Arrow keys do the same, and a table shows the same figures.
- **Panes meet edge to edge**, like a trading terminal, instead of floating as cards.
- **IBM Plex Sans** is the only typeface. Its digits, plus and minus all have the same width, so
  columns of figures line up.
- **Figures shown above a total are rounded together**, so that they always add up to the shown total.
  Each one is still within one cent of its exact value.
- **Prices have six digits**, or two decimals if that is more. Amounts of a coin, and the prices that
  you set in an order, are never rounded.

## Charts

- **One chart has one scale.** Value, growth and profit are three views of one chart, because their
  numbers have nothing in common.
- **The figures of a day stand above the chart**, not in a box that follows the pointer. Pointing,
  touching and the arrow keys all change them.
- **Every chart is also a table**, one click away.
- **What your portfolio was made of** is one small chart for each coin, below each other and with the
  same height for the same share. Stacked in one chart, only the lowest coin would be easy to read,
  and each coin would need a colour of its own.
- **Too little for a chart is said in words.** On the first day there is nothing to draw yet.
- **Daily figures use UTC days**, and the pages say when such a day begins on your own clock.

## Tables

- **A table that has no room becomes a list**, with the same figures in two or three lines each. This
  depends on the table: the transactions need more room than your coins.
- **Lists show times on your own clock**, so choosing a day there means your own day, from midnight to
  midnight.
- **The address of a page keeps its period and filters**, so a reload or a bookmark shows the same.
- **Unknown is not zero.** A dash stands for what is not known or does not apply, and a screen reader
  says which of the two it is.

## The bot

- **Every result comes with its reason**, in words, wherever it is shown: on the Trading bot page, in
  the lists, and next to the button that does not work yet.
- **One page explains one run:** what the strategy saw and answered, every check with your limit and
  the actual value, and what Binance did with the order. A signal that was turned down has the same
  page as an order that filled.
- **A switch works at once, a button asks or saves.** What needs a code from your authenticator app
  asks for it right there. Stop and Emergency stop never ask.
- **A thin bar shows how much of a limit is used.** It turns amber when nothing is left.
- **Amber is for what needs you**, such as an order that Binance rejected or a run that failed. A
  signal that your limits turned down is normal, so it has no colour.
- **A strategy's results are those of its own longs and shorts**, and the pages say so, because your
  whole account also has coins that no strategy bought.
- **Long and short are a word and an arrow, without a colour.** Green and red only say whether
  something gained or lost.

**Example figures** exist only in `frontend/design-preview` and the tests. The normal build leaves
them out, and `scripts/check_build.py` confirms it.
