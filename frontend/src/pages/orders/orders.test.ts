import { expect, it } from "vitest";
import type {
  Check,
  Close,
  Decision,
  OrderDetail,
  PositionDetail,
  SignalDetail,
} from "../../api/bot";
import { amountIn, limitOf } from "./amounts";
import { outcomeOf, titleOf } from "./outcome";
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
  // For a short it is the other way round.
  expect(limitOf(check("Stop-loss above the price", "price", "50000"))).toBe("Above 50,000.00");
  expect(limitOf(check("Take-profit below the price", "price", "50000"))).toBe("Below 50,000.00");
  expect(limitOf(check("Binance's lowest price", "price", "10000"))).toBe("At least 10,000.00");
  expect(limitOf(check("Coins for a short", "coins", "0.01"))).toBe("At most 0.01");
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
  const wanted = wantedEntries({ from: "2026-10-01", to: "2026-10-14", kind: "close" });
  expect(wanted.since).toBe(new Date("2026-10-01T00:00").toISOString());
  expect(wanted.until).toBe(new Date("2026-10-15T00:00").toISOString());
  expect(wanted.kind).toBe("close");
});

it("knows whether anything is left out", () => {
  expect(isFiltered({})).toBe(false);
  expect(isFiltered({ page: 3 })).toBe(false);
  expect(isFiltered({ outcome: "rejected" })).toBe(true);
});

const BOUGHT: OrderDetail = {
  purpose: "open",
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
const SOLD: OrderDetail = { ...BOUGHT, side: "sell" };

const POSITION: PositionDetail = {
  id: 1,
  side: "long",
  opened_by: 7,
  quantity: "0.4995",
  remaining: "0.4995",
  entry_price: "50000",
  entry: "25000",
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
  entry: "25000",
  exit: "23976",
  fee: "23.976",
  result: "-1047.976",
  closed_at: "2026-10-14T11:00:00Z",
  closed_by: null,
};

const YES: Decision = {
  approved: true,
  explanation: "Opens a long.",
  limiting_rule: null,
  checks: [],
};

const LONG: SignalDetail = {
  kind: "open long",
  side: "long",
  reason: "It crossed",
  request: null,
  indicators: null,
  decision: YES,
  order: BOUGHT,
  position: POSITION,
  exits: [],
  closes: [],
};
const RUN = { symbol: "BTCUSDT", error: null };

it("says what a run was about", () => {
  expect(titleOf({ ...RUN, signals: [LONG] })).toBe("Open long BTCUSDT");
  expect(titleOf({ ...RUN, signals: [LONG, LONG] })).toBe("2 signals, BTCUSDT");
  expect(titleOf({ ...RUN, signals: [] })).toBe("Failed run, BTCUSDT");
});

it("tells what came of a long", () => {
  expect(outcomeOf(LONG, RUN)).toEqual({
    text: "Filled",
    more: "Bought 0.5 BTC for 25,000.00 USDT. It is still open.",
    needsYou: false,
    result: null,
  });
  const partly = { ...BOUGHT, status_reason: "The rest was too dear." };
  const half = outcomeOf(
    {
      ...LONG,
      order: { ...partly, status: "partly filled", executed_quantity: "0.4", value: "20000" },
      position: { ...POSITION, result: "-500", remaining: "0.2" },
      closes: [CLOSE],
    },
    RUN,
  );
  expect(half.more).toBe(
    "Bought 0.4 BTC for 20,000.00 USDT. A part of it is still open. The rest was too dear.",
  );
  expect(half.result).toBe("-500");
});

it("tells what came of a short", () => {
  const opened: SignalDetail = {
    ...LONG,
    kind: "open short",
    side: "short",
    order: SOLD,
    position: { ...POSITION, side: "short" },
  };
  expect(outcomeOf(opened, RUN).more).toBe("Sold 0.5 BTC for 25,000.00 USDT. It is still open.");
  // What it brought is that of the order, and the position says the rest.
  const back: OrderDetail = { ...BOUGHT, purpose: "close", result: "120.5" };
  const closed = outcomeOf({ ...opened, kind: "close", order: back, closes: [CLOSE] }, RUN);
  expect(closed.more).toBe("Bought back 0.5 BTC for 25,000.00 USDT.");
  expect(closed.result).toBe("120.5");
});

it("tells why nothing was traded", () => {
  const nothing = { ...LONG, order: null, position: null };
  const refused = { ...YES, approved: false, explanation: "Too much BTC." };
  expect(outcomeOf({ ...nothing, decision: refused }, RUN)).toEqual({
    text: "Not allowed by your limits",
    more: "Too much BTC.",
    needsYou: false,
    result: null,
  });
  const stopped = "The engine stopped during this run.";
  expect(outcomeOf({ ...nothing, decision: null }, { ...RUN, error: stopped }).more).toBe(stopped);
  const rejected: OrderDetail = {
    ...BOUGHT,
    status: "rejected",
    status_reason: "No balance.",
    executed_quantity: "0",
    value: "0",
  };
  expect(outcomeOf({ ...nothing, order: rejected }, RUN)).toEqual({
    text: "Rejected by Binance",
    more: "No balance.",
    needsYou: true,
    result: null,
  });
});
