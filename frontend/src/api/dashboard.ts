// What the Dashboard shows. The server starts sending this in Phase 3, once history is imported.
// Amounts are text, so that nothing is lost on the way. All of them are in USDT unless noted.

export interface DaySummary {
  day: string;
  portfolio_value: string;
  net_invested: string;
  realised: string;
  unrealised: string;
  rewards: string;
  withdrawn_gains: string;
  withdrawal_fees: string;
  /** Total profit divided by all money put in, so 0.05 is 5%. */
  overall_return: string;
  /** Counted from the start of the account up to this day. */
  fees_paid: string;
  trades: number;
}

export interface Holding {
  symbol: string;
  name: string;
  /** In the coin itself. */
  quantity: string;
  price: string;
  value: string;
  unrealised: string;
  /** Part of the portfolio, so 0.4 is 40%. */
  share: string;
}

export interface DashboardData {
  /** Oldest first, one for each day, ending today. */
  days: DaySummary[];
  /** Largest first. */
  holdings: Holding[];
  available: string;
}
