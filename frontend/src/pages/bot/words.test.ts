import { expect, it } from "vitest";
import type { Entry, OrderShort, Run } from "../../api/bot";
import { explain } from "./log";
import { every, filled, outcomeOfEntry, outcomeOfOrder, outcomeOfRun } from "./words";

const ORDER: OrderShort = {
  status: "filled",
  status_reason: null,
  ended_by: null,
  quantity: "0.500000000000000000",
  executed_quantity: "0.500000000000000000",
  limit_price: "50100.000000000000000000",
  stop_price: null,
  average_price: "50000.000000000000000000",
  value: "25000.00000000",
  result: null,
  finished_at: "2026-10-14T09:00:01Z",
};

const RUN: Run = {
  id: 7,
  scheduled_at: "2026-10-14T09:00:00Z",
  strategy_id: 1,
  strategy: "Averages",
  symbol: "BTCUSDT",
  signal: "buy",
  reason: "It crossed",
  error: null,
  refusal: null,
  order: null,
};

const ENTRY: Entry = {
  at: "2026-10-14T09:00:00Z",
  purpose: "stop-loss",
  strategy_id: 1,
  strategy: "Averages",
  symbol: "BTCUSDT",
  run_id: 7,
  reason: null,
  refusal: null,
  order: ORDER,
  fees: null,
};

it("says how often a strategy runs", () => {
  expect(["1m", "15m", "1h", "4h", "1d"].map(every)).toEqual([
    "Every minute",
    "Every 15 minutes",
    "Every hour",
    "Every 4 hours",
    "Every day",
  ]);
});

it("says how much of an order was filled", () => {
  expect(filled(ORDER)).toBe("0.5");
  expect(filled({ ...ORDER, executed_quantity: "0.2" })).toBe("0.2 of 0.5");
  expect(filled({ ...ORDER, executed_quantity: "0E-18" })).toBe("0 of 0.5");
});

it("says what a waiting order waits for", () => {
  const waiting: OrderShort = { ...ORDER, status: "open", stop_price: "48000" };
  expect(outcomeOfOrder(waiting, "stop-loss").more).toBe(
    "Sells when the price falls to 48,000.00.",
  );
  expect(outcomeOfOrder(waiting, "take-profit").more).toBe(
    "Sells when the price rises to 50,100.00.",
  );
  expect(outcomeOfOrder(ORDER, "take-profit")).toEqual({
    text: "Filled",
    more: null,
    needsYou: false,
  });
});

it("gives the reason of Binance when an order was rejected", () => {
  const rejected: OrderShort = { ...ORDER, status: "rejected", status_reason: "No balance." };
  expect(outcomeOfEntry({ ...ENTRY, order: rejected })).toEqual({
    text: "Rejected by Binance",
    more: "No balance.",
    needsYou: true,
  });
});

it("tells apart what the strategy, your limits and Binance decided", () => {
  expect(outcomeOfRun({ ...RUN, order: ORDER }).text).toBe("Filled");
  expect(outcomeOfRun({ ...RUN, refusal: "Too much BTC." })).toEqual({
    text: "Not allowed by your limits",
    more: "Too much BTC.",
    needsYou: false,
  });
  expect(outcomeOfRun({ ...RUN, signal: null, error: "KeyError: 'x'" })).toEqual({
    text: "The run failed",
    more: "KeyError: 'x'",
    needsYou: true,
  });
  expect(outcomeOfRun({ ...RUN, signal: "hold" }).text).toBe("Nothing to do");
  expect(outcomeOfRun(RUN).text).toBe("Being decided");
  expect(outcomeOfEntry({ ...ENTRY, order: null, refusal: "Too much BTC." }).more).toBe(
    "Too much BTC.",
  );
});

it("tells what belongs to an entry of the log", () => {
  expect(explain({})).toBe("");
  expect(explain({ strategy: "Averages", pair: "BTCUSDT", reason: "You switched it off." })).toBe(
    "BTCUSDT. You switched it off",
  );
  expect(explain({ strategy: "Averages", pair: "BTCUSDT", signal: "buy", reason: "Late." })).toBe(
    "Buy BTCUSDT. Late",
  );
  expect(explain({ before: "running", reason: "You stopped it." })).toBe("You stopped it");
  expect(explain({ lost: "310.5", limit: "300" })).toBe("Lost: 310.5. Limit: 300");
});

it("tells what happened to an order", () => {
  const order = { pair: "BTCUSDT", purpose: "stop-loss", "asked for": "0.5" };
  expect(explain({ ...order, quantity: "0.5", USDT: "24000" })).toBe(
    "Stop-loss BTCUSDT, 0.5 for 24,000.00 USDT",
  );
  expect(explain({ ...order, quantity: "0.2", USDT: "9600" })).toBe(
    "Stop-loss BTCUSDT, 0.2 of 0.5 for 9,600.00 USDT",
  );
  expect(explain({ ...order, quantity: "0", USDT: "0", reason: "You cancelled it." })).toBe(
    "Stop-loss BTCUSDT, 0.5. You cancelled it",
  );
});

it("tells what was changed, and what it was before", () => {
  expect(
    explain({
      max_daily_loss: { before: "5", after: "3" },
      default_stop_loss: { before: "4", after: null },
      protected: { before: {}, after: { BTC: "0.01", ETH: "2" } },
    }),
  ).toBe(
    "Maximum daily loss: 3 (was 5). Stop-loss when a signal has none: none (was 4). " +
      "Never sold: 0.01 BTC, 2 ETH",
  );
  expect(
    explain({
      strategy: "Averages",
      "setting: fast": { before: 5, after: 8 },
      "own limit: max_per_coin": { before: null, after: "10" },
      "budget in USDT": { before: "500", after: null },
      code: { before: "abc", after: "def" },
      pairs: { before: ["BTCUSDT"], after: ["BTCUSDT", "ETHUSDT"] },
    }),
  ).toBe(
    "Fast: 8 (was 5). Own limit, maximum per coin: 10. " +
      "Budget in USDT: none (was 500). New code accepted. " +
      "Pairs: BTCUSDT, ETHUSDT (was BTCUSDT)",
  );
});

it("leaves out what was never set, when the first limits are saved", () => {
  expect(
    explain({
      max_slippage: { before: null, after: "0.2" },
      protected: { before: null, after: {} },
    }),
  ).toBe("Maximum slippage: 0.2");
});
