import { Decimal } from "decimal.js";
import { describe, expect, it } from "vitest";
import {
  addAll,
  directionOf,
  formatMoney,
  formatPercent,
  formatPrice,
  formatQuantity,
  formatUsdt,
  roundToAddUp,
  subtract,
} from "./money";

describe("formatMoney", () => {
  it.each([
    ["0", "0.00"],
    ["999.995", "1,000.00"],
    ["1234567.891", "1,234,567.89"],
    ["-61.2", "\u221261.20"],
    ["-0.004", "0.00"],
    ["0.1", "0.10"],
    ["12345678901234567890.12", "12,345,678,901,234,567,890.12"],
  ])("shows %s as %s", (value, shown) => {
    expect(formatMoney(value)).toBe(shown);
  });

  it("marks gains with a plus only when asked, and never marks zero", () => {
    expect(formatMoney("5", { signed: true })).toBe("+5.00");
    expect(formatMoney("5")).toBe("5.00");
    expect(formatMoney("0.001", { signed: true })).toBe("0.00");
  });
});

it("never shows an amount of USDT as nothing", () => {
  expect(formatUsdt("0")).toBe("0.00");
  expect(formatUsdt("2.359754")).toBe("2.36");
  expect(formatUsdt("0.00966")).toBe("0.01");
  expect(formatUsdt("0.0012345")).toBe("0.0012");
});

describe("formatQuantity", () => {
  it.each([
    ["0.05421000", "0.05421"],
    ["2310.88000000", "2,310.88"],
    ["1000000", "1,000,000"],
    ["0.00000001", "0.00000001"],
    ["-0.5", "\u22120.5"],
    ["0", "0"],
  ])("shows %s as %s", (value, shown) => {
    expect(formatQuantity(value)).toBe(shown);
  });
});

it("stays exact for amounts with more digits than ordinary numbers can hold", () => {
  const large = "98765432109876543210.12345678";
  expect(addAll([large, "0.00000001", "0.2", "0.1"])).toBe("98765432109876543210.42345679");
  expect(subtract(large, "0.00000009")).toBe("98765432109876543210.12345669");
});

it.each([
  ["0", "0.00"],
  ["0.00001234", "0.00001234"],
  ["0.0235294117647058823", "0.0235294"],
  ["0.5", "0.50"],
  ["1", "1.00"],
  ["1.00102", "1.00102"],
  ["23.456789", "23.4568"],
  ["150.25", "150.25"],
  ["999.99996", "1,000.00"],
  ["93412.5", "93,412.50"],
  ["93412.5678", "93,412.57"],
])("shows a price of %s as %s", (price, shown) => {
  expect(formatPrice(price)).toBe(shown);
});

it("shows a ratio as a percentage", () => {
  expect(formatPercent("0.16785", { signed: true })).toBe("+16.79%");
  expect(formatPercent("-0.5")).toBe("\u221250.00%");
});

it("never colours a figure that is shown as zero", () => {
  expect(directionOf("0.004")).toBe("flat");
  expect(directionOf("-0.004")).toBe("flat");
  expect(directionOf("0.005")).toBe("gain");
  expect(directionOf("-0.01")).toBe("loss");
});

describe("roundToAddUp", () => {
  it("adds up where rounding each figure alone would not", () => {
    expect(roundToAddUp(["0.333", "0.333", "0.334"])).toEqual(["0.33", "0.33", "0.34"]);
    expect(roundToAddUp(["10.004", "0.004", "0.004"])).toEqual(["10.01", "0.00", "0.00"]);
  });

  it("holds for many random sets, with every figure within a cent", () => {
    let seed = 20261222;
    const random = () => {
      seed = (seed * 48271) % 2147483647;
      return seed / 2147483647;
    };
    for (let round = 0; round < 2000; round++) {
      const parts = Array.from({ length: 1 + Math.floor(random() * 6) }, () =>
        random() < 0.2 ? "0" : ((random() - 0.4) * 10 ** Math.floor(random() * 6)).toFixed(8),
      );
      const shown = roundToAddUp(parts);
      expect(addAll(shown)).toBe(new Decimal(formatPlain(addAll(parts))).toFixed());
      for (const [index, part] of parts.entries()) {
        const difference = new Decimal(shown[index] ?? Number.NaN).minus(part).abs();
        expect(difference.lessThan("0.01")).toBe(true);
        if (part === "0") expect(shown[index]).toBe("0.00");
      }
    }
  });
});

function formatPlain(value: string): string {
  return new Decimal(value).toDecimalPlaces(2, Decimal.ROUND_HALF_UP).toFixed();
}
