import type { Gap, Portfolio } from "../../api/portfolio";
import { formatDay } from "../../lib/dates";
import { formatMoney } from "../../lib/money";
import { Pane } from "../../shell/Frame";

/** The day Binance opened. A gap that starts there covers everything before its end. */
const LAUNCH = "2017-07-14";

export function Gaps({ gaps }: { gaps: Gap[] }) {
  return (
    <Pane aria-labelledby="gaps" className="last:grow">
      <h2 id="gaps" className="pb-2 font-semibold">
        What Binance cannot supply
      </h2>
      {gaps.length === 0 ? (
        <p className="text-muted">No gaps are known.</p>
      ) : (
        <ul>
          {gaps.map((gap) => (
            <li key={`${gap.title} ${gap.reason}`} className="border-t border-rule py-2">
              <p>
                {gap.title} {period(gap)}
              </p>
              <p className="text-small text-muted">
                {gap.reason}
                {gap.pair_count > 0 ? ` This is about ${pairs(gap)}.` : ""}
              </p>
            </li>
          ))}
        </ul>
      )}
    </Pane>
  );
}

/** "before 3 Sept 2025", or "from 2 Mar 2026 to 3 Sept 2026" */
export function period({ after, before }: Pick<Gap, "after" | "before">): string {
  const first = after.slice(0, 10);
  const last = formatDay(before.slice(0, 10));
  return first <= LAUNCH ? `before ${last}` : `from ${formatDay(first)} to ${last}`;
}

/** "BTCUSDT and ETHUSDT", or "BTCUSDT, ETHUSDT and 12 more pairs" */
export function pairs({ pairs: names, pair_count: count }: Pick<Gap, "pairs" | "pair_count">) {
  const more = count - names.length;
  const all = more > 0 ? [...names, `${more} more ${more === 1 ? "pair" : "pairs"}`] : names;
  return new Intl.ListFormat("en-GB").format(all);
}

export function OtherWallets({ wallets }: { wallets: Portfolio["other_wallets"] }) {
  if (wallets.length === 0) return null;
  return (
    <Pane aria-labelledby="other-wallets" className="grow">
      <h2 id="other-wallets" className="pb-2 font-semibold">
        In other wallets
      </h2>
      <p className="pb-2 text-muted">
        This app covers Spot, Funding and Simple Earn. What is elsewhere is not part of your
        portfolio here.
      </p>
      <dl>
        {wallets.map((wallet) => (
          <div key={wallet.name} className="flex justify-between gap-4 border-t border-rule py-2">
            <dt>{wallet.name}</dt>
            <dd>about {formatMoney(wallet.value_usdt)} USDT</dd>
          </div>
        ))}
      </dl>
    </Pane>
  );
}
