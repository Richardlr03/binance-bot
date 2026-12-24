import type { AmountOfCoin, Transaction } from "../../api/transactions";
import { addAll, directionOf, isZero, subtract } from "../../lib/money";

export interface CoinAmount {
  asset: string;
  /** Never below zero. The side it is on says where it went. */
  amount: string;
  /** Only when it went from one of your wallets to another. */
  wallet: string | null;
}

const WALLETS = { spot: "Spot", funding: "Funding", earn: "Simple Earn" };

/** What came in, what went out and what it cost. The same coin is added up. */
export function sidesOf({ amounts }: Pick<Transaction, "amounts">) {
  const moved = amounts.filter(({ role }) => role === "moved");
  const isIn = ({ amount }: AmountOfCoin) => !amount.startsWith("-");
  return {
    // "paid in" and "paid out" are left out: that money never was in your account, and what it
    // paid for is there already.
    received: addUp(amounts.filter(({ role }) => role === "received").concat(moved.filter(isIn))),
    given: addUp(
      amounts
        .filter(({ role }) => role === "given")
        .concat(moved.filter((amount) => !isIn(amount))),
    ),
    fees: addUp(amounts.filter(({ role }) => role === "fee")),
  };
}

function addUp(amounts: AmountOfCoin[]): CoinAmount[] {
  const found = new Map<string, CoinAmount>();
  for (const { asset, amount, wallet, role } of amounts) {
    const place = role === "moved" && wallet ? WALLETS[wallet] : null;
    const key = `${asset} ${place}`;
    const before = found.get(key)?.amount ?? "0";
    found.set(key, {
      asset,
      amount: amount.startsWith("-") ? subtract(before, amount) : addAll([before, amount]),
      wallet: place,
    });
  }
  return [...found.values()].filter(({ amount }) => !isZero(amount));
}

/** In USDT. Null when nobody knows, and when it only moved within your account. */
export function worthOf({ amounts }: Pick<Transaction, "amounts">): string | null {
  return valueIn(amounts, "received") ?? valueIn(amounts, "given");
}

export function valueIn(
  amounts: AmountOfCoin[],
  role: "received" | "given" | "fee",
): string | null {
  const values = amounts
    .filter((amount) => amount.role === role)
    .map((amount) => amount.usdt_value);
  if (values.length === 0) return null;
  const known = values.filter((value) => value !== null);
  if (known.length < values.length) return null;
  const sum = addAll(known);
  return directionOf(sum, 8) === "loss" ? subtract("0", sum) : sum;
}
