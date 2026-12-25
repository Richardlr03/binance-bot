import { expect, it } from "vitest";
import type { HeldCoin } from "../../api/bot";
import { endOf } from "./Closed";
import { sharesOf } from "./Coins";
import { amountOf, headingOf, unrealisedOf } from "./Open";
import { readClosed } from "./search";

it("counts longs and shorts on their own", () => {
  const [long, short] = [{ side: "long" }, { side: "short" }] as const;
  expect(headingOf([])).toBe("Nothing is open at the moment");
  expect(headingOf([long])).toBe("1 long");
  expect(headingOf([short, long, short])).toBe("1 long and 2 shorts");
});

it("adds up their results, but does not guess while a price is missing", () => {
  expect(unrealisedOf([{ unrealised: "300" }, { unrealised: "-100.5" }])).toBe("199.5");
  expect(unrealisedOf([{ unrealised: "300" }, { unrealised: null }])).toBeNull();
  expect(unrealisedOf([])).toBe("0");
});

it("says how much of a position is left", () => {
  const quantity = "0.500000000000000000";
  expect(amountOf({ quantity, remaining: quantity })).toBe("0.5");
  expect(amountOf({ quantity, remaining: "0.2" })).toBe("0.2 of 0.5");
});

it("says what closed it, also when that were several things", () => {
  expect(endOf({ ended_by: ["take-profit"] })).toBe("Take-profit");
  expect(endOf({ ended_by: ["signal", "stop-loss"] })).toBe("Signal, Stop-loss");
});

it("tells whose coins they are", () => {
  const coin: HeldCoin = {
    symbol: "BTCUSDT",
    coin: "BTC",
    owned: "0.7",
    price: "50000",
    value: "35000",
    in_longs: "0.5",
    yours: "0.2",
    in_shorts: "0.1",
  };
  expect(sharesOf(coin)).toBe(
    "0.7 at 50,000.00, of which longs bought 0.5. Shorts will buy back 0.1.",
  );
  expect(sharesOf({ ...coin, in_longs: "0", in_shorts: "0" })).toBe("0.7 at 50,000.00.");
});

it("reads from the address which closed positions to show", () => {
  expect(readClosed({})).toEqual({ strategy: undefined, side: undefined, page: undefined });
  expect(readClosed({ strategy: 3, side: "short", page: 2 })).toEqual({
    strategy: 3,
    side: "short",
    page: 2,
  });
  expect(readClosed({ strategy: "3", side: "sideways", page: 1 })).toEqual(readClosed({}));
});
