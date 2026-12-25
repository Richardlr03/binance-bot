/**
 * For a page that shows prices: it asks again every second, because Binance sends new ones about that
 * often. It only asks the app on this computer, and does not ask while nobody can see the page.
 */
export function live<Query extends object>(query: Query) {
  return { ...query, refetchInterval: 1_000 };
}
