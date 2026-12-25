import { expect, it } from "vitest";
import type { OpenBuy } from "../../api/bot";
import { amountOf, summaryOf } from "./PositionsPage";

const BUY: OpenBuy = {
  id: 1,
  run_id: 1,
  strategy_id: 1,
  strategy: "Averages",
  symbol: "BTCUSDT",
  coin: "BTC",
  opened_at: "2026-10-14T09:00:00Z",
  quantity: "0.500000000000000000",
  remaining: "0.500000000000000000",
  paid: "50050",
  price: "51000",
  cost: "25025",
  value: "25500",
  unrealised: "475",
  realised: "0",
  stop_loss: "48000",
  take_profit: null,
  protection: "placed",
  protection_note: null,
};

it("adds up what the open buys cost and are worth", () => {
  expect(summaryOf([BUY])).toBe("1 buy for 25,025.00 USDT, now worth 25,500.00 USDT");
  expect(summaryOf([BUY, { ...BUY, cost: "1000", value: "900.5" }])).toBe(
    "2 buys for 26,025.00 USDT, now worth 26,400.50 USDT",
  );
});

it("does not guess a value while a price is missing", () => {
  expect(summaryOf([BUY, { ...BUY, value: null }])).toBe("2 buys for 50,050.00 USDT");
});

it("says how much of a buy is left", () => {
  expect(amountOf(BUY)).toBe("0.5");
  expect(amountOf({ ...BUY, remaining: "0.2" })).toBe("0.2 of 0.5");
});
