import { describe, expect, it } from "vitest";
import type { Missing } from "../api/dashboard";
import { explainMissing, list } from "./Missing";

const ROW: Missing = {
  kind: "no price",
  asset: "JUNK",
  from_day: "2026-03-01",
  to_day: null,
  quantity: null,
};

describe("explainMissing", () => {
  it("says nothing when nothing is missing", () => {
    expect(explainMissing([])).toEqual([]);
  });

  it("has one sentence for each kind", () => {
    const found = explainMissing([
      { ...ROW, kind: "missing coins", asset: "BTC", quantity: "0.015" },
      { ...ROW, kind: "missing coins", asset: "SOL", quantity: "1200" },
      ROW,
      { ...ROW, kind: "no value" },
    ]);
    expect(found).toHaveLength(3);
    expect(found[0]).toMatch(/^You used 0\.015 BTC and 1,200 SOL of which/);
    expect(found[1]).toMatch(/^Binance has no price for JUNK from when/);
    expect(found[2]).toMatch(/^Your value does not include JUNK since 1 Mar 2026, because/);
  });

  it("names the days without a price", () => {
    const days = (to_day: string) => explainMissing([{ ...ROW, to_day }])[0];
    expect(days("2026-03-01")).toContain("JUNK on 1 Mar 2026,");
    expect(days("2026-03-09")).toContain("JUNK from 1 Mar 2026 to 9 Mar 2026,");
  });
});

it("shortens a long list", () => {
  expect(list(["A"])).toBe("A");
  expect(list(["A", "B", "C"])).toBe("A, B and C");
  expect(list(["A", "B", "C", "D", "E"])).toBe("A, B, C and 2 more");
});
