import { expect, it } from "vitest";
import { modeOf } from "./mode";

it("only calls virtual money virtual, and only real orders real", () => {
  expect(modeOf({ environment: "paper", binance_account: "demo" })).toBe("demo");
  expect(modeOf({ environment: "paper", binance_account: "real" })).toBe("read only");
  expect(modeOf({ environment: "live", binance_account: "real" })).toBe("live");
});
