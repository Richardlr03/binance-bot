import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import type { DaySummary } from "../../api/dashboard";
import { Statement } from "./Statement";

const DAY: DaySummary = {
  day: "2026-10-14",
  portfolio_value: "1100.00",
  net_invested: "1000.00",
  realised: "70.00",
  unrealised: "25.00",
  rewards: "5.00",
  withdrawn_gains: "0",
  withdrawal_fees: "0",
  overall_return: "0.1",
  fees_paid: "1.50",
  trades: 1234,
  complete: true,
};

/** The visible text of each line, such as "Net invested 1,000.00". */
function lines(day: DaySummary | null): string[] {
  const html = renderToStaticMarkup(<Statement day={day} isToday />);
  return [...html.matchAll(/<dt.*?<\/dd>/g)].map(([row]) =>
    row
      .replace(/<[^>]+>/g, " ")
      .replace("&amp;", "&")
      .replace(/\s+/g, " ")
      .trim(),
  );
}

it("goes from the money put in to the portfolio value", () => {
  expect(lines(DAY)).toEqual([
    "Net invested 1,000.00",
    "Realised P&L +70.00",
    "Unrealised P&L +25.00",
    "Interest and airdrops +5.00",
    "Portfolio value 1,100.00",
    "Trades 1,234",
    "Fees paid 1.50",
  ]);
});

it("shows money that nothing explains, instead of hiding it", () => {
  expect(lines({ ...DAY, portfolio_value: "1097.50" })).toContain("Not explained \u22122.50");
  expect(lines({ ...DAY, portfolio_value: "1100.01" })).toContain("Not explained +0.01");
});

it("does not mind that the server rounds every amount", () => {
  const rounded = lines({ ...DAY, portfolio_value: "1100.00499999", unrealised: "25.00500001" });
  expect(rounded.join()).not.toContain("Not explained");
  expect(rounded).toContain("Portfolio value 1,100.00");
  expect(rounded).toContain("Unrealised P&L +25.00");
});

it("says nothing about interest and airdrops when there were none", () => {
  const without = lines({ ...DAY, portfolio_value: "1095.00", rewards: "0" });
  expect(without.join()).not.toContain("Interest");
  expect(without.join()).not.toContain("Not explained");
});

it("shows withdrawals only when there were any", () => {
  const withWithdrawals = lines({
    ...DAY,
    portfolio_value: "1107.00",
    withdrawn_gains: "8",
    withdrawal_fees: "1",
  });
  expect(withWithdrawals).toContain("Gains on withdrawn coins +8.00");
  expect(withWithdrawals).toContain("Withdrawal fees \u22121.00");
  expect(withWithdrawals.join()).not.toContain("Not explained");
});

it("shows no figures at all before there is any data", () => {
  expect(lines(null).join()).not.toMatch(/\d/);
  expect(lines(null)).toContain("Portfolio value \u2013 Not known yet");
});
