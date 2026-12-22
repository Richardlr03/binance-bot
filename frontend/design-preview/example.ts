// Made-up figures for judging the design and for browser tests. They are never part of the app:
// only design-preview.html uses them, and the normal build leaves that page out.
import { Decimal } from "decimal.js";
import type { DashboardData, DaySummary, Holding } from "../src/api/dashboard";

const DAYS = 420;
const LAST_DAY = Date.UTC(2026, 11, 22);
const DEPOSITS = new Map([
  [0, 6000],
  [96, 2000],
  [205, 1500],
  [301, 1500],
]);

/** The same "random" numbers every time, so that pictures can be compared. */
function repeatable(seed: number) {
  let state = seed;
  return () => {
    state = (state * 48271) % 2147483647;
    return state / 2147483647;
  };
}

function makeDays(): DaySummary[] {
  const random = repeatable(11);
  const days: DaySummary[] = [];
  let putIn = 0;
  let realised = 0;
  let unrealised = 0;
  let rewards = 0;
  let fees = 0;
  let trades = 0;
  for (let index = 0; index < DAYS; index++) {
    putIn += DEPOSITS.get(index) ?? 0;
    const mood = index > 110 && index < 185 ? -17 : index > 240 ? 9 : 3;
    unrealised += (random() - 0.5) * 120 + mood;
    if (random() < 0.32) {
      const closed = unrealised * 0.22;
      realised += closed;
      unrealised -= closed;
      fees += 0.12 + random() * 0.35;
      trades += 1 + Math.floor(random() * 2);
    }
    rewards += random() * 0.22;
    const parts = [putIn, realised, unrealised, rewards].map((part) => part.toFixed(8));
    const value = Decimal.sum(...parts);
    days.push({
      day: new Date(LAST_DAY - (DAYS - 1 - index) * 86_400_000).toISOString().slice(0, 10),
      portfolio_value: value.toFixed(8),
      net_invested: putIn.toFixed(8),
      realised: realised.toFixed(8),
      unrealised: unrealised.toFixed(8),
      rewards: rewards.toFixed(8),
      withdrawn_gains: "0",
      withdrawal_fees: "0",
      overall_return: value.minus(putIn).div(putIn).toFixed(8),
      fees_paid: fees.toFixed(8),
      trades,
    });
  }
  return days;
}

const COINS = [
  { symbol: "BTC", name: "Bitcoin", price: "93412.50", weight: 0.394, gain: 0.52, places: 5 },
  { symbol: "ETH", name: "Ethereum", price: "3240.18", weight: 0.248, gain: 0.31, places: 4 },
  { symbol: "USDT", name: "Tether", price: "1", weight: 0.18, gain: 0, places: 2 },
  { symbol: "SOL", name: "Solana", price: "187.35", weight: 0.123, gain: -0.11, places: 3 },
  { symbol: "BNB", name: "BNB", price: "872.30", weight: 0.041, gain: 0.2, places: 3 },
  { symbol: "PEPE", name: "Pepe", price: "0.00001184", weight: 0.014, gain: 0.08, places: 0 },
];

function makeHoldings(today: DaySummary): Holding[] {
  return COINS.map((coin) => {
    const value = new Decimal(today.portfolio_value).times(coin.weight);
    return {
      symbol: coin.symbol,
      name: coin.name,
      quantity: value.div(coin.price).toFixed(coin.places),
      price: coin.price,
      value: value.toFixed(8),
      unrealised: new Decimal(today.unrealised).times(coin.gain).toFixed(8),
      share: String(coin.weight),
    };
  });
}

export function makeExample(): DashboardData {
  const days = makeDays();
  const today = days.at(-1);
  if (!today) throw new Error("The example has no days");
  const holdings = makeHoldings(today);
  const available = holdings.find((holding) => holding.symbol === "USDT")?.value ?? "0";
  return { days, holdings, available };
}
