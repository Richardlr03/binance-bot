import { expect, it } from "vitest";
import { readLimits } from "./limits";

it("sends every limit, so that a missing one is noticed", () => {
  const form = new FormData();
  form.set("allocation_per_trade", " 20 ");
  form.set("default_stop_loss", "");
  form.set("default_take_profit", "8");
  const kept = [
    { key: 1, coin: " btc ", amount: "0.5" },
    { key: 2, coin: "", amount: "" },
  ];
  expect(readLimits(form, kept)).toEqual({
    allocation_per_trade: "20",
    max_per_coin: "",
    max_exposure: "",
    min_cash_reserve: "",
    max_open_positions: "",
    max_daily_loss: "",
    risk_per_trade: "",
    max_slippage: "",
    default_stop_loss: null,
    default_take_profit: "8",
    protected: { BTC: "0.5" },
  });
});
