import type { AmountOfCoin, Transaction } from "../../api/transactions";
import {
  addAll,
  directionOf,
  formatPrice,
  formatQuantity,
  formatUsdt,
  isZero,
  subtract,
} from "../../lib/money";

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
    fees: feesIn(amounts),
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

/** What the fee was worth in USDT. As long as nobody knows that, the coins that it was paid with. */
function feesIn(amounts: AmountOfCoin[]): CoinAmount[] {
  const fees = amounts.filter(({ role }) => role === "fee");
  const values = fees.map(({ usdt_value: value }) => value).filter((value) => value !== null);
  if (fees.length === 0 || values.length < fees.length) return addUp(fees);
  const sum = addAll(values);
  const amount = directionOf(sum, 8) === "loss" ? subtract("0", sum) : sum;
  return isZero(amount) ? [] : [{ asset: "USDT", amount, wallet: null }];
}

/** USDT in cents, and every digit of a coin. */
export function sizeOf({ asset, amount }: CoinAmount): string {
  return asset === "USDT" ? formatUsdt(amount) : formatQuantity(amount);
}

interface Priced {
  price: string | null;
  price_in: string | null;
}

/** Everything here is in USDT. So only another kind of money is named. */
export function priceOf({ price, price_in: money }: Priced): string | null {
  if (price === null) return null;
  return money === null || money === "USDT" ? formatPrice(price) : `${formatPrice(price)} ${money}`;
}
