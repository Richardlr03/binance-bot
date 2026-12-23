import type { Status } from "../api/status";

/** What is at stake here. Shown on every page, because the pages look the same in all of them. */
export const MODES = {
  demo: {
    name: "Demo Trading",
    meaning: "Virtual money on Binance. The bot's orders go there too.",
    colour: "text-ink",
  },
  "read only": {
    name: "Real account, read only",
    meaning: "The bot places no orders.",
    colour: "text-ink",
  },
  live: { name: "Live trading", meaning: "The bot's orders are real.", colour: "text-attention" },
};

export type Mode = keyof typeof MODES;

export function modeOf({
  environment,
  binance_account: account,
}: Pick<Status, "environment" | "binance_account">): Mode {
  if (environment === "live") return "live";
  return account === "demo" ? "demo" : "read only";
}
