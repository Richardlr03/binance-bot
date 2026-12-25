import { expect, it } from "vitest";
import type { Check, Close, OrderDetail, RunDetail } from "../../api/bot";
import { amountIn, limitOf } from "./amounts";
import { outcomeOf } from "./outcome";
import { isFiltered, readEntries, wantedEntries } from "./search";

const check = (rule: string, unit: Check["unit"], limit: string | null): Check => ({
  rule,
  ok: true,
  unit,
  limit,
  actual: null,
  note: null,
});

it("says on which side of a limit a trade has to stay", () => {
  expect(limitOf(check("Maximum exposure", "usdt", "1200"))).toBe("At most 1,200.00 USDT");
  expect(limitOf(check("Binance's smallest order", "usdt", "5"))).toBe("At least 5.00 USDT");
  expect(limitOf(check("Stop-loss below the price", "price", "50000"))).toBe("Below 50,000.00");
  expect(limitOf(check("Take-profit above the price", "price", "0.51234567"))).toBe(
    "Above 0.512346",
  );
  expect(limitOf(check("Protected amount", "coins", "0.01"))).toBe("At least 0.01");
  expect(limitOf(check("Maximum open positions", "count", "3.000000000000000000"))).toBe(
    "At most 3",
  );
  expect(limitOf(check("Open for trading on Binance", null, null))).toBe("");
});

it("writes each figure in its unit", () => {
  expect(amountIn("seconds", "0.8412")).toBe("0.8 seconds");
  expect(amountIn("coins", "0.00012300")).toBe("0.000123");
  expect(amountIn(null, "2")).toBe("2");
});

it("reads the filters from the address, and ignores what makes no sense", () => {
  const nothing = {
    strategy: undefined,
    symbol: undefined,
    kind: undefined,
    outcome: undefined,
    from: undefined,
    to: undefined,
    page: undefined,
  };
  expect(readEntries({})).toEqual(nothing);
  expect(
    readEntries({ strategy: "3", kind: "gift", outcome: 1, from: "2026-02-31", page: 1 }),
  ).toEqual(nothing);
  const all = {
    strategy: 3,
    symbol: "BTCUSDT",
    kind: "stop-loss",
    outcome: "not filled",
    from: "2026-10-01",
    to: "2026-10-14",
    page: 2,
  };
  expect(readEntries(all)).toEqual(all);
});

it("asks for whole days on your own clock", () => {
  const wanted = wantedEntries({ from: "2026-10-01", to: "2026-10-14", kind: "buy" });
  expect(wanted.since).toBe(new Date("2026-10-01T00:00").toISOString());
  expect(wanted.until).toBe(new Date("2026-10-15T00:00").toISOString());
  expect(wanted.kind).toBe("buy");
});

it("knows whether anything is left out", () => {
  expect(isFiltered({})).toBe(false);
  expect(isFiltered({ page: 3 })).toBe(false);
  expect(isFiltered({ outcome: "rejected" })).toBe(true);
});

const BOUGHT: OrderDetail = {
  purpose: "buy",
  side: "buy",
  status: "filled",
  status_reason: null,
  ended_by: null,
  client_order_id: "bnbot-1",
  binance_order_id: "7",
  quantity: "0.5",
  executed_quantity: "0.500000000000000000",
  limit_price: "50100",
  stop_price: null,
  then_stop_loss: "48000",
  then_take_profit: null,
  average_price: "50000",
  value: "25000",
  fees: "25",
  result: null,
  balance_before: "30000",
  balance_after: "5000",
  sent_at: "2026-10-14T09:00:00Z",
  finished_at: "2026-10-14T09:00:01Z",
  steps: [],
  trades: [],
};

const BUY: NonNullable<RunDetail["buy"]> = {
  quantity: "0.4995",
  remaining: "0.4995",
  price: "50050.05",
  cost: "25000",
  fees: "25",
  stop_loss: "48000",
  take_profit: null,
  protection: "placed",
  protection_note: null,
  result: "0E-18",
  opened_at: "2026-10-14T09:00:01Z",
  closed_at: null,
};

const CLOSE: Close = {
  kind: "stop-loss",
  quantity: "0.4995",
  cost: "25000",
  proceeds: "23976",
  fee: "23.976",
  result: "-1047.976",
  closed_at: "2026-10-14T11:00:00Z",
  bought_by: 7,
  sold_by: null,
};

const RUN: RunDetail = {
  id: 7,
  strategy_id: 1,
  strategy: "Averages",
  file: "averages",
  version: 1,
  run_every: "1h",
  parameters: {},
  symbol: "BTCUSDT",
  scheduled_at: "2026-10-14T09:00:00Z",
  started_at: "2026-10-14T09:00:00Z",
  signal: "buy",
  reason: "It crossed",
  error: null,
  request: null,
  indicators: null,
  market: null,
  decision: { approved: true, explanation: "Buys 0.5 BTC.", limiting_rule: null, checks: [] },
  order: BOUGHT,
  buy: BUY,
  exits: [],
  closes: [],
};

it("tells what came of a buy", () => {
  expect(outcomeOf(RUN)).toEqual({
    text: "Filled",
    more: "Bought 0.5 BTC for 25,000.00 USDT. It is still open.",
    needsYou: false,
    result: null,
  });
  const partly = { ...BOUGHT, status_reason: "The rest was too dear." };
  const half = { ...BUY, result: "-500", remaining: "0.2" };
  const sold = outcomeOf({
    ...RUN,
    order: { ...partly, status: "partly filled", executed_quantity: "0.4", value: "20000" },
    buy: half,
    closes: [CLOSE],
  });
  expect(sold.more).toBe(
    "Bought 0.4 BTC for 20,000.00 USDT. A part of it is still open. The rest was too dear.",
  );
  expect(sold.result).toBe("-500");
});

it("tells what came of a sale", () => {
  const order: OrderDetail = { ...BOUGHT, purpose: "sell", side: "sell", result: "120.5" };
  const told = outcomeOf({ ...RUN, signal: "sell", order, buy: null, closes: [CLOSE] });
  expect(told.more).toBe("Sold 0.5 BTC for 25,000.00 USDT.");
  expect(told.result).toBe("120.5");
});

it("tells why nothing was traded", () => {
  const nothing = { ...RUN, order: null, buy: null };
  const refused = {
    approved: false,
    explanation: "Too much BTC.",
    limiting_rule: null,
    checks: [],
  };
  expect(outcomeOf({ ...nothing, decision: refused })).toEqual({
    text: "Not allowed by your limits",
    more: "Too much BTC.",
    needsYou: false,
    result: null,
  });
  expect(outcomeOf({ ...nothing, signal: null, error: "KeyError: 'x'", decision: null }).more).toBe(
    "KeyError: 'x'",
  );
  const rejected: OrderDetail = {
    ...BOUGHT,
    status: "rejected",
    status_reason: "No balance.",
    executed_quantity: "0",
    value: "0",
  };
  expect(outcomeOf({ ...nothing, order: rejected })).toEqual({
    text: "Rejected by Binance",
    more: "No balance.",
    needsYou: true,
    result: null,
  });
});
