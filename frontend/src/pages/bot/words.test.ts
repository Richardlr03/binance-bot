import { expect, it } from "vitest";
import type { Entry, OrderShort, Run, SignalRow } from "../../api/bot";
import { explain } from "./log";
import {
  answersOf,
  countOpen,
  every,
  filled,
  nameOfOrder,
  nameOfSignal,
  outcomeOfEntry,
  outcomeOfOrder,
  outcomeOfSignal,
} from "./words";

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

const LONG: SignalRow = {
  kind: "open long",
  side: "long",
  reason: "It crossed",
  refusal: null,
  order: null,
};

const RUN: Run = {
  id: 7,
  scheduled_at: "2026-10-14T09:00:00Z",
  strategy_id: 1,
  strategy: "Averages",
  symbol: "BTCUSDT",
  signals: [LONG],
  error: null,
};

const ENTRY: Entry = {
  id: "order 1",
  at: "2026-10-14T09:00:00Z",
  purpose: "stop-loss",
  side: "long",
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

it("names a signal and an order after the position that they are about", () => {
  expect(nameOfSignal(LONG)).toBe("Open long");
  expect(nameOfSignal({ kind: "close", side: "short" })).toBe("Close short");
  // A strategy can ask for a position that never existed.
  expect(nameOfSignal({ kind: "close", side: null })).toBe("Close position");
  expect(nameOfOrder({ purpose: "open", side: "short" })).toBe("Open short");
  expect(nameOfOrder({ purpose: "stop-loss", side: "long" })).toBe("Stop-loss of long");
  expect(nameOfOrder({ purpose: "unprotected", side: "short" })).toBe("Close unprotected short");
});

it("counts longs and shorts apart", () => {
  expect(countOpen(0, 0)).toBe("");
  expect(countOpen(1, 0)).toBe("1 long");
  expect(countOpen(2, 1)).toBe("2 longs and 1 short");
});

it("says what a waiting order waits for", () => {
  const waiting: OrderShort = { ...ORDER, status: "open", stop_price: "48000" };
  const wait = (purpose: Entry["purpose"], side: Entry["side"]) =>
    outcomeOfOrder(waiting, { purpose, side }).more;
  expect(wait("stop-loss", "long")).toBe("Sells when the price falls to 48,000.00.");
  expect(wait("take-profit", "long")).toBe("Sells when the price rises to 50,100.00.");
  // A short wins when the price falls.
  expect(wait("stop-loss", "short")).toBe("Buys back when the price rises to 48,000.00.");
  expect(wait("take-profit", "short")).toBe("Buys back when the price falls to 50,100.00.");
  expect(outcomeOfOrder(ORDER, { purpose: "take-profit", side: "long" })).toEqual({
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
  expect(outcomeOfSignal({ ...LONG, order: ORDER }, null).text).toBe("Filled");
  expect(outcomeOfSignal({ ...LONG, refusal: "Too much BTC." }, null)).toEqual({
    text: "Not allowed by your limits",
    more: "Too much BTC.",
    needsYou: false,
  });
  expect(outcomeOfSignal(null, "KeyError: 'x'")).toEqual({
    text: "The run failed",
    more: "KeyError: 'x'",
    needsYou: true,
  });
  expect(outcomeOfSignal({ ...LONG, kind: "hold", side: null }, null).text).toBe("Nothing to do");
  expect(outcomeOfSignal(LONG, null).text).toBe("Being decided");
  expect(outcomeOfEntry({ ...ENTRY, order: null, refusal: "Too much BTC." }).more).toBe(
    "Too much BTC.",
  );
});

it("gives every signal of a run its own line", () => {
  const short: SignalRow = { ...LONG, kind: "open short", side: "short" };
  const stopped = "The engine stopped during this run.";
  const both: Run = { ...RUN, signals: [{ ...LONG, order: ORDER }, short], error: stopped };
  const answers = answersOf([both, { ...RUN, id: 6, signals: [], error: "KeyError: 'x'" }]);
  expect(answers.map(({ key }) => key)).toEqual(["7 0", "7 1", "6"]);
  const outcomes = answers.map(({ run, signal }) => outcomeOfSignal(signal, run.error));
  // The first one was carried out before the engine stopped.
  expect(outcomes.map(({ text, more }) => [text, more])).toEqual([
    ["Filled", null],
    ["Not carried out", stopped],
    ["The run failed", "KeyError: 'x'"],
  ]);
});

it("tells what belongs to an entry of the log", () => {
  expect(explain({})).toBe("");
  expect(explain({ strategy: "Averages", pair: "BTCUSDT", reason: "You switched it off." })).toBe(
    "BTCUSDT. You switched it off",
  );
  const signal = { strategy: "Averages", pair: "BTCUSDT", signal: "open short" };
  expect(explain({ ...signal, reason: "Late." })).toBe("Open short BTCUSDT. Late");
  expect(explain({ pair: "BTCUSDT", position: "short #1", reason: "Late." })).toBe(
    "BTCUSDT. Position: short #1. Late",
  );
  expect(explain({ before: "running", reason: "You stopped it." })).toBe("You stopped it");
  expect(explain({ lost: "310.5", limit: "300" })).toBe("Lost: 310.5. Limit: 300");
});

it("tells what happened to an order", () => {
  const order = { pair: "BTCUSDT", purpose: "stop-loss of a long", "asked for": "0.5" };
  expect(explain({ ...order, quantity: "0.5", USDT: "24000" })).toBe(
    "Stop-loss of a long, BTCUSDT, 0.5 for 24,000.00 USDT",
  );
  expect(explain({ ...order, quantity: "0.2", USDT: "9600" })).toBe(
    "Stop-loss of a long, BTCUSDT, 0.2 of 0.5 for 9,600.00 USDT",
  );
  expect(explain({ ...order, quantity: "0", USDT: "0", reason: "You cancelled it." })).toBe(
    "Stop-loss of a long, BTCUSDT, 0.5. You cancelled it",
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
