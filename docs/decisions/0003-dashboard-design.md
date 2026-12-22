# 3. Dashboard design

**Decided:** December 2026, Phase 1. Waiting for approval before the other pages follow it.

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

**Rounding:** figures shown above a total are rounded together, so the shown figures always add up to
the shown total. Each one is still within one cent of its exact value.

**Example figures** exist only in `frontend/design-preview` and the tests. The normal build leaves
them out, and `scripts/check_build.py` confirms it.
