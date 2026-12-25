import { expect, it } from "vitest";
import type { SettingField, StrategyFile } from "../../api/strategies";
import { forShorts, read } from "./PairPicker";
import { rangeOf, readForm } from "./StrategyForm";
import { readRuns } from "./search";

const FIELD: SettingField = {
  name: "fast",
  label: "Fast",
  help: null,
  kind: "whole number",
  optional: false,
  has_default: false,
  default: null,
  choices: [],
  at_least: null,
  more_than: null,
  at_most: null,
  less_than: null,
};
const FILE: StrategyFile = {
  name: "averages",
  description: null,
  fields: [
    FIELD,
    { ...FIELD, name: "with_volume", kind: "yes or no" },
    { ...FIELD, name: "candles", kind: "choice", choices: ["1h", "4h"] },
    { ...FIELD, name: "note", kind: "text", optional: true },
  ],
  code_hash: "abc",
  error: null,
};

function form(values: Record<string, string>): FormData {
  const data = new FormData();
  for (const [name, value] of Object.entries(values)) data.set(name, value);
  return data;
}

it("sends what was typed, and only the limits that were filled in", () => {
  const typed = form({
    name: " Averages ",
    run_every: "1h",
    budget: "",
    "parameters.fast": "5",
    "parameters.with_volume": "no",
    "parameters.candles": "4h",
    "parameters.note": "",
    "risk_limits.max_per_coin": " 10 ",
    "risk_limits.max_slippage": "",
  });
  expect(readForm(typed, FILE, ["BTCUSDT"])).toEqual({
    name: "Averages",
    parameters: { fast: "5", with_volume: false, candles: "4h", note: "" },
    run_every: "1h",
    pairs: ["BTCUSDT"],
    code_hash: "abc",
    budget: null,
    risk_limits: { max_per_coin: "10" },
  });
});

it("says which numbers a setting takes", () => {
  expect(rangeOf(FIELD)).toBe("");
  expect(rangeOf({ ...FIELD, at_least: "1", less_than: "50" })).toBe("At least 1, less than 50.");
  expect(rangeOf({ ...FIELD, more_than: "0" })).toBe("More than 0.");
});

it("finds a pair by its name or its coin", () => {
  const pairs = ["BTCUSDT", "ETHUSDT", "USDTTRY"];
  expect(read("btcusdt", pairs)).toBe("BTCUSDT");
  expect(read(" eth ", pairs)).toBe("ETHUSDT");
  expect(read("BTC/USDT", pairs)).toBe("BTCUSDT");
  expect(read("bt", pairs)).toBeUndefined();
  expect(read("", pairs)).toBeUndefined();
});

it("says how many of your coins shorts can sell", () => {
  const coins = { coins_for_shorts: { BTCUSDT: "0.0001998", ETHUSDT: "2.5" } };
  expect(forShorts(["BTCUSDT"], coins)).toBe("Shorts can sell at most 0.0001998 BTC of yours now.");
  expect(forShorts(["BTCUSDT", "ETHUSDT", "SOLUSDT"], coins)).toBe(
    "Shorts can sell at most 0.0001998 BTC, 2.5 ETH and 0 SOL of yours now. Without coins, only longs can open.",
  );
});

it("reads which runs to show from the address", () => {
  expect(readRuns({})).toEqual({ kind: undefined, symbol: undefined, page: undefined });
  expect(readRuns({ kind: "signals", symbol: "BTCUSDT", page: 3 })).toEqual({
    kind: "signals",
    symbol: "BTCUSDT",
    page: 3,
  });
  expect(readRuns({ kind: "all", page: -1 })).toEqual({
    kind: undefined,
    symbol: undefined,
    page: undefined,
  });
});
