import { describe, expect, it, vi } from "vitest";
import type { AmountOfCoin } from "../../api/transactions";
import { priceOf, sidesOf, sizeOf } from "./amounts";
import { paid, statusOf } from "./OrderList";
import { isFiltered, readList, wantedOrders, wantedTransactions } from "./search";
import { countOf, feesOf } from "./TransactionsPage";

const amount = (
  role: AmountOfCoin["role"],
  size: string,
  asset: string,
  value: string | null = null,
  wallet: AmountOfCoin["wallet"] = "spot",
): AmountOfCoin => ({ asset, amount: size, wallet, role, usdt_value: value });

describe("the sides of a transaction", () => {
  it("are what came in, what went out and the fee", () => {
    const sale = {
      amounts: [
        amount("given", "-2", "BNB", "-1200"),
        amount("received", "1200", "USDT", "1200"),
        amount("fee", "-0.0015", "BNB", "-0.9"),
      ],
    };
    expect(sidesOf(sale)).toEqual({
      received: [{ asset: "USDT", amount: "1200", wallet: null }],
      given: [{ asset: "BNB", amount: "2", wallet: null }],
      // What it was worth, and not the coin that it was paid with.
      fees: [{ asset: "USDT", amount: "0.9", wallet: null }],
    });
  });

  it("have the fee in its coin until somebody knows what that was worth", () => {
    const known = amount("fee", "-0.75", "USDT", "-0.75");
    const { fees } = sidesOf({ amounts: [known, amount("fee", "-0.0015", "BNB")] });
    expect(fees).toEqual([
      { asset: "USDT", amount: "0.75", wallet: null },
      { asset: "BNB", amount: "0.0015", wallet: null },
    ]);
  });

  it("add up the same coin", () => {
    const dust = {
      amounts: [
        amount("given", "-0.4", "SOL", "-40"),
        amount("received", "0.05", "BNB", "30"),
        amount("given", "-10", "XRP", null),
        amount("received", "0.02", "BNB", null),
      ],
    };
    expect(sidesOf(dust).received).toEqual([{ asset: "BNB", amount: "0.07", wallet: null }]);
    expect(sidesOf(dust).given.map(({ asset }) => asset)).toEqual(["SOL", "XRP"]);
  });

  it("name the wallets when it stayed in your account", () => {
    const transfer = {
      amounts: [
        amount("moved", "-100", "USDT", null, "spot"),
        amount("moved", "100", "USDT", null, "funding"),
      ],
    };
    expect(sidesOf(transfer)).toEqual({
      received: [{ asset: "USDT", amount: "100", wallet: "Funding" }],
      given: [{ asset: "USDT", amount: "100", wallet: "Spot" }],
      fees: [],
    });
  });

  it("leave out money that never was in the account", () => {
    const card = {
      amounts: [
        amount("paid in", "50", "EUR", "55"),
        amount("given", "-49", "EUR", "-53.9"),
        amount("fee", "-1", "EUR", "-1.1"),
        amount("received", "0.0005", "BTC", "53.9"),
      ],
    };
    expect(sidesOf(card).received).toEqual([{ asset: "BTC", amount: "0.0005", wallet: null }]);
  });

  it("have cents for USDT, and every digit of a coin", () => {
    const written = (asset: string, size: string) => sizeOf({ asset, amount: size, wallet: null });
    expect(written("USDT", "2354.138505")).toBe("2,354.14");
    expect(written("BTC", "0.04995")).toBe("0.04995");
    expect(written("USDC", "5000")).toBe("5,000");
    // Not "0.00", because it is something.
    expect(written("USDT", "0.00123")).toBe("0.0012");
  });
});

it("names what a price is in only when that is not USDT", () => {
  expect(priceOf({ price: "48300.01", price_in: "USDT" })).toBe("48,300.01");
  expect(priceOf({ price: "0.0312", price_in: "BTC" })).toBe("0.0312 BTC");
  expect(priceOf({ price: null, price_in: "USDT" })).toBeNull();
});

it("shows what an order got, or what it waits for", () => {
  const waiting = { average_price: null, price_in: "USDT", price: "90000", stop_price: null };
  expect(paid(waiting)).toBe("90,000.00");
  expect(paid({ ...waiting, average_price: "90010.5" })).toBe("90,010.50");
});

describe("the address of the list", () => {
  it("keeps only what this page knows", () => {
    const search = readList({
      type: "buy",
      state: "lost",
      side: "HOLD",
      coin: "BTC",
      from: "2026-02-30",
      to: "2026-03-01",
      search: 28457,
      page: 3,
    });
    expect(search).toEqual({
      show: undefined,
      type: "buy",
      with_fee: undefined,
      state: undefined,
      side: undefined,
      coin: "BTC",
      from: undefined,
      to: "2026-03-01",
      search: "28457",
      page: 3,
    });
  });

  it("has no page 1, 0 or 1.5", () => {
    for (const page of [1, 0, -2, 1.5, "2", null]) expect(readList({ page }).page).toBeUndefined();
  });

  it("asks for whole days on your own clock", () => {
    vi.stubEnv("TZ", "Australia/Sydney");
    const search = readList({ from: "2026-12-24", to: "2026-12-24" });
    const day = { since: "2026-12-23T13:00:00.000Z", until: "2026-12-24T13:00:00.000Z" };
    expect(wantedTransactions(search)).toMatchObject(day);
    expect(wantedOrders(search)).toMatchObject(day);
    vi.unstubAllEnvs();
  });

  it("does not take a name that every object has for a type", () => {
    expect(readList({ type: "constructor" }).type).toBeUndefined();
  });

  it("knows whether something is left out", () => {
    expect(isFiltered(readList({ page: 2 }))).toBe(false);
    expect(isFiltered(readList({ with_fee: true }))).toBe(true);
    expect(isFiltered(readList({ show: "orders", side: "BUY" }))).toBe(true);
    // A type says nothing about orders.
    expect(isFiltered(readList({ show: "orders", type: "sell" }))).toBe(false);
  });
});

it("never shows a sum of fees that nobody knows", () => {
  const found = { total: 9, page_size: 50, rows: [] };
  expect(feesOf({ ...found, fees: "12.5", fees_without_value: 0 })).toBe("12.50 USDT in fees");
  expect(feesOf({ ...found, fees: "0", fees_without_value: 0 })).toBe("0.00 USDT in fees");
  expect(feesOf({ ...found, fees: "0", fees_without_value: 7 })).toBe("");
  expect(feesOf({ ...found, fees: "12.5", fees_without_value: 1 })).toBe(
    "12.50 USDT in fees, not counting 1 fee of unknown value",
  );
});

it("counts what is in the list", () => {
  expect(countOf(1234, "order", false)).toBe("1,234 orders");
  expect(countOf(1, "order", true)).toBe("1 order matches");
  expect(countOf(2, "order", true)).toBe("2 orders match");
  expect(countOf(0, "order", true)).toBe("No order matches.");
  expect(countOf(0, "order", false)).toBe("There are no orders yet.");
});

it("says in words how an order ended", () => {
  expect(statusOf("NEW")).toBe("Open");
  expect(statusOf("PARTIALLY_FILLED")).toBe("Partly filled");
  expect(statusOf("CANCELED")).toBe("Cancelled");
  expect(statusOf("EXPIRED_IN_MATCH")).toBe("Expired");
  expect(statusOf("SOMETHING_NEW")).toBe("something new");
});
