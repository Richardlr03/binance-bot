import { expect, it } from "vitest";
import type { Holding, OpenOrder } from "../../api/portfolio";
import { readForm } from "./ByHand";
import { signed, verdict } from "./Check";
import { pairs, period } from "./Gaps";
import { averageCost, soldByShorts, whereItIs } from "./Holdings";
import { kind, price } from "./OpenOrders";

it("shows a sign for every difference, however small", () => {
  expect(signed("7.000000000000000000")).toBe("+7");
  expect(signed("0.000000010000000000")).toBe("+0.00000001");
  expect(signed("-1234.500000000000000000")).toBe("\u22121,234.5");
  expect(signed("0.000000000000000000")).toBe("0");
});

it("says yes only when every coin adds up", () => {
  const says = (right: number, all: number) => verdict(right, all, "on Binance");
  expect(says(9, 9)).toMatch(/^Yes\. All 9 coins in your history add up/);
  expect(says(2, 2)).toMatch(/^Yes\. Both coins in your history add up/);
  expect(says(1, 2)).toMatch(/^1 of the 2 coins in your history adds up/);
  expect(says(8, 9)).toMatch(/^8 of the 9 coins in your history add up/);
  expect(says(1, 9)).toMatch(/^1 of the 9 coins in your history adds up/);
  expect(says(0, 9)).toMatch(/^0 of the 9 coins in your history add up/);
  expect(says(1, 1)).toMatch(/^Yes\. The one coin in your history adds up/);
  expect(says(0, 1)).toMatch(/^No\. The one coin in your history does not add up/);
});

it("says which balance the history was compared with", () => {
  for (const [right, all] of [
    [9, 9],
    [8, 9],
    [2, 2],
    [1, 1],
    [0, 1],
  ] as const) {
    expect(verdict(right, all, "in Demo Trading")).toMatch(/ your balance in Demo Trading\.$/);
  }
});

it("describes the period of a gap", () => {
  const before = "2025-09-03T09:00:02Z";
  expect(period({ after: "2017-07-14T00:00:00Z", before })).toBe("before 3 Sept 2025");
  expect(period({ after: "2025-03-02T09:00:02Z", before })).toBe("from 2 Mar 2025 to 3 Sept 2025");
});

it("names some of the pairs and counts the others", () => {
  expect(pairs({ pairs: ["BTCUSDT"], pair_count: 1 })).toBe("BTCUSDT");
  expect(pairs({ pairs: ["BTCUSDT", "ETHUSDT"], pair_count: 3 })).toBe(
    "BTCUSDT, ETHUSDT and 1 more pair",
  );
  expect(pairs({ pairs: ["A", "B", "C", "D", "E"], pair_count: 20 })).toBe(
    "A, B, C, D, E and 15 more pairs",
  );
});

it("says where a coin is", () => {
  const holding: Holding = {
    asset: "BTC",
    spot: "0.500000000000000000",
    funding: "0E-18",
    earn: "2.000000000000000000",
    in_orders: "0.100000000000000000",
    total: "2.500000000000000000",
    price: null,
    value: null,
    cost: null,
    unrealised: null,
    in_shorts: null,
    shorts_entry: null,
  };
  expect(whereItIs(holding)).toBe("Spot 0.5 (0.1 in open orders), Simple Earn 2");
  expect(whereItIs({ ...holding, in_orders: "0", spot: "0" })).toBe("Simple Earn 2");
  // Spot is where most coins are, so that alone needs no words.
  expect(whereItIs({ ...holding, earn: "0" })).toBe("0.1 in open orders");
  expect(whereItIs({ ...holding, earn: "0", in_orders: "0E-18" })).toBe("");
});

it("shows what one coin cost", () => {
  const none = { in_shorts: "0", shorts_entry: "0" };
  expect(averageCost({ cost: "3000", total: "0.05", ...none })).toBe("60000");
  expect(averageCost({ cost: "1", total: "8", ...none })).toBe("0.125");
  expect(averageCost({ cost: "0", total: "4", ...none })).toBeNull();
  const unknown = { in_shorts: null, shorts_entry: null };
  expect(averageCost({ cost: null, total: "0.05", ...unknown })).toBeNull();
});

it("does not let an open short change what a coin cost", () => {
  // 0.1 BTC for 5,000 USDT, of which a short sold 0.05 for 2,450 USDT.
  const holding = { cost: "2550", in_shorts: "0.05", shorts_entry: "2450" };
  expect(averageCost({ ...holding, total: "0.05" })).toBe("50000");
  expect(soldByShorts(holding)).toEqual([
    "0.05 more is sold by open shorts",
    "The 2,450.00 USDT they got is taken off the cost",
  ]);
  expect(soldByShorts({ in_shorts: "0", shorts_entry: "0" })).toEqual([]);
});

it("puts Binance's names for orders into words", () => {
  expect(kind({ side: "BUY", type: "LIMIT" })).toBe("Buy, limit");
  expect(kind({ side: "SELL", type: "STOP_LOSS_LIMIT" })).toBe("Sell, stop loss limit");
  expect(kind({ side: "SELL", type: "LIMIT_MAKER" })).toBe("Sell, limit");
  const order = { price: "90000.000000000000000000", stop_price: "0" } as OpenOrder;
  expect(price(order)).toBe("90,000.00");
  expect(price({ ...order, stop_price: "95000" })).toBe("90,000.00, stop at 95,000.00");
  // Every digit of it was chosen, so none is rounded away.
  expect(price({ ...order, price: "0.12345678" })).toBe("0.12345678");
  expect(price({ ...order, price: "0" })).toBe("Market price");
});

it("sends an entry with only the parts that belong to it", () => {
  const form = new FormData();
  form.set("occurred_at", "2026-02-01T10:30");
  form.set("received amount", "1.5");
  form.set("received asset", "btc");
  form.set("given amount", "20");
  form.set("given asset", "usdt");
  form.set("note", "");
  const occurred_at = new Date(2026, 1, 1, 10, 30).toISOString();
  const [received, given] = [
    { asset: "btc", amount: "1.5" },
    { asset: "usdt", amount: "20" },
  ];
  expect(readForm(form, "reward")).toEqual({ type: "reward", occurred_at, received, note: "" });
  expect(readForm(form, "withdrawal")).toEqual({
    type: "withdrawal",
    occurred_at,
    given,
    note: "",
  });
  expect(readForm(form, "convert")).toEqual({
    type: "convert",
    occurred_at,
    received,
    given,
    note: "",
  });
});
