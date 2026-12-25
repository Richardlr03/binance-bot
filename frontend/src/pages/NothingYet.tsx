import { Link } from "@tanstack/react-router";
import type { Dashboard } from "../api/dashboard";
import { Attention } from "../ui/Notice";
import { Progress } from "../ui/Progress";

/** What a page says while there are no figures to show, and when that changes. */
export function NothingYet({ data }: { data: Dashboard | null }) {
  return (
    <div className="grid max-w-lg content-start gap-2">
      <h2 className="text-title font-semibold">{titleOf(data)}</h2>
      <div className="text-muted">{data === null ? <NotConnected /> : <Working data={data} />}</div>
    </div>
  );
}

function titleOf(data: Dashboard | null): string {
  if (data === null) return "Binance is not connected";
  return isEmpty(data)
    ? "There is nothing in your history yet"
    : "Your figures are being worked out";
}

/** Without a time, your balances were never read. Then nobody knows whether there is anything. */
function isEmpty({ figures }: Dashboard): boolean {
  return figures.up_to_date && figures.as_of !== null;
}

function NotConnected() {
  return (
    <p>
      You can connect it in <To page="/settings">Settings</To>. Your figures then appear here.
    </p>
  );
}

function Working({ data }: { data: Dashboard }) {
  const { figures } = data;
  if (figures.error) return <Attention>{figures.error}</Attention>;
  if (isEmpty(data)) {
    return <p>Your figures appear here after your first deposit or trade.</p>;
  }
  if (figures.prices_total) {
    return (
      <Progress ratio={figures.prices_done / figures.prices_total}>
        Looking up what your coins were worth: {figures.prices_done.toLocaleString("en-US")} of{" "}
        {figures.prices_total.toLocaleString("en-US")}
      </Progress>
    );
  }
  return (
    <p>
      Your history is read first, and <To page="/settings">Settings</To> shows how far that is. The
      figures follow by themselves.
    </p>
  );
}

export function To({
  page,
  children,
}: {
  page: "/portfolio" | "/settings" | "/risk" | "/strategies" | "/orders" | "/positions" | "/bot";
  children: string;
}) {
  return (
    <Link to={page} className="text-ink underline underline-offset-4">
      {children}
    </Link>
  );
}
