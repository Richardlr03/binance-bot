import type { FetchQueryOptions, QueryClient } from "@tanstack/react-query";
import { useSuspenseQuery } from "@tanstack/react-query";
import {
  createRootRouteWithContext,
  createRoute,
  createRouter,
  Outlet,
  redirect,
} from "@tanstack/react-router";
import { connectionQuery, problemsQuery, syncQuery } from "./api/binance";
import { dashboardQuery } from "./api/dashboard";
import { portfolioQuery } from "./api/portfolio";
import { browsersQuery, sessionQuery, signOut } from "./api/session";
import { statusQuery } from "./api/status";
import { choicesQuery } from "./api/transactions";
import { AnalyticsPage } from "./pages/analytics/AnalyticsPage";
import { readPeriod } from "./pages/analytics/periods";
import { DashboardPage } from "./pages/dashboard/DashboardPage";
import { NotBuiltPage } from "./pages/NotBuiltPage";
import { ProblemPage } from "./pages/ProblemPage";
import { PortfolioPage } from "./pages/portfolio/PortfolioPage";
import { SignInPage } from "./pages/SignInPage";
import { SettingsPage } from "./pages/settings/SettingsPage";
import { type ListSearch, readList } from "./pages/transactions/search";
import { TransactionsPage } from "./pages/transactions/TransactionsPage";
import { Frame } from "./shell/Frame";
import { modeOf } from "./shell/mode";
import { useSignOut } from "./shell/useSignOut";

const root = createRootRouteWithContext<{ queryClient: QueryClient }>()({
  component: Outlet,
  errorComponent: ProblemPage,
  notFoundComponent: () => <ProblemPage error={new Error("There is no page at this address.")} />,
});

const signInRoute = createRoute({
  getParentRoute: () => root,
  path: "/sign-in",
  // Always sets "next", because the router keeps the address's own value when this leaves it out.
  validateSearch: (search): { next?: string | undefined } => ({ next: pageOfThisApp(search.next) }),
  beforeLoad: async ({ context }) => {
    if (await context.queryClient.ensureQueryData(sessionQuery)) throw redirect({ to: "/" });
  },
  component: SignInPage,
});

/** Nothing for an address elsewhere, so a link cannot lead to another site after signing in. */
function pageOfThisApp(address: unknown): string | undefined {
  if (typeof address !== "string") return undefined;
  // The browser reads it the way it would follow it, which sees through every odd spelling.
  const url = URL.parse(address, window.location.origin);
  return url?.origin === window.location.origin ? url.pathname + url.search + url.hash : undefined;
}

const signedIn = createRoute({
  getParentRoute: () => root,
  id: "signed-in",
  beforeLoad: async ({ context, location }) => {
    const session = await context.queryClient.ensureQueryData(sessionQuery);
    if (!session) {
      throw redirect({
        to: "/sign-in",
        search: location.href === "/" ? {} : { next: location.href },
      });
    }
  },
  loader: ({ context }) => context.queryClient.ensureQueryData(statusQuery),
  component: SignedInFrame,
});

function SignedInFrame() {
  const { data: session } = useSuspenseQuery(sessionQuery);
  const { data: status } = useSuspenseQuery(statusQuery);
  const leave = useSignOut(signOut);
  return (
    <Frame
      username={session?.username ?? ""}
      mode={modeOf(status)}
      onSignOut={() => leave.mutate()}
    >
      <Outlet />
    </Frame>
  );
}

/** `needs` is what the page asks the server for before it opens. */
const page = <Path extends string>(
  path: Path,
  component: () => React.ReactNode,
  // biome-ignore lint/suspicious/noExplicitAny: every question has an answer of its own type.
  needs: FetchQueryOptions<any, any, any, any>[] = [],
) =>
  createRoute({
    getParentRoute: () => signedIn,
    path,
    component,
    loader: ({ context }) =>
      Promise.all(needs.map((query) => context.queryClient.ensureQueryData(query))),
  });
const later = <Path extends string>(path: Path, title: string) =>
  page(path, () => <NotBuiltPage title={title} />);

// What these two show is in their address, so that a bookmark or the back button returns to it.
const analyticsRoute = createRoute({
  getParentRoute: () => signedIn,
  path: "/analytics",
  validateSearch: readPeriod,
  loader: ({ context }) => context.queryClient.ensureQueryData(dashboardQuery),
  component: AnalyticsPage,
});
const transactionsRoute = createRoute({
  getParentRoute: () => signedIn,
  path: "/transactions",
  validateSearch: (search): ListSearch => readList(search),
  loader: ({ context }) => context.queryClient.ensureQueryData(choicesQuery),
  component: TransactionsPage,
});

const routeTree = root.addChildren([
  signInRoute,
  signedIn.addChildren([
    page("/", DashboardPage, [dashboardQuery]),
    page("/portfolio", PortfolioPage, [portfolioQuery, connectionQuery, syncQuery]),
    analyticsRoute,
    transactionsRoute,
    later("/bot", "Trading bot"),
    later("/strategies", "Strategies"),
    later("/positions", "Open positions"),
    later("/orders", "Order history"),
    later("/risk", "Risk management"),
    page("/settings", SettingsPage, [connectionQuery, syncQuery, problemsQuery, browsersQuery]),
  ]),
]);

export function makeRouter(queryClient: QueryClient) {
  return createRouter({ routeTree, context: { queryClient }, defaultPreload: "intent" });
}

declare module "@tanstack/react-router" {
  interface Register {
    router: ReturnType<typeof makeRouter>;
  }
}
