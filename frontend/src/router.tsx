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
import { botQuery, positionsQuery, runQuery } from "./api/bot";
import { dashboardQuery } from "./api/dashboard";
import { portfolioQuery } from "./api/portfolio";
import { riskQuery } from "./api/risk";
import { browsersQuery, sessionQuery, signOut } from "./api/session";
import { statusQuery } from "./api/status";
import { strategiesQuery } from "./api/strategies";
import { choicesQuery } from "./api/transactions";
import { AnalyticsPage } from "./pages/analytics/AnalyticsPage";
import { readPeriod } from "./pages/analytics/periods";
import { BotPage } from "./pages/bot/BotPage";
import { DashboardPage } from "./pages/dashboard/DashboardPage";
import { OrdersPage } from "./pages/orders/OrdersPage";
import { RunPage } from "./pages/orders/RunPage";
import { type EntrySearch, readEntries } from "./pages/orders/search";
import { ProblemPage } from "./pages/ProblemPage";
import { PortfolioPage } from "./pages/portfolio/PortfolioPage";
import { PositionsPage } from "./pages/positions/PositionsPage";
import { type ClosedSearch, readClosed } from "./pages/positions/search";
import { RiskPage } from "./pages/risk/RiskPage";
import { SignInPage } from "./pages/SignInPage";
import { SettingsPage } from "./pages/settings/SettingsPage";
import { NewStrategyPage } from "./pages/strategies/NewStrategyPage";
import { StrategiesPage } from "./pages/strategies/StrategiesPage";
import { StrategyPage } from "./pages/strategies/StrategyPage";
import { type RunSearch, readRuns } from "./pages/strategies/search";
import { type ListSearch, readList } from "./pages/transactions/search";
import { TransactionsPage } from "./pages/transactions/TransactionsPage";
import { Frame } from "./shell/Frame";
import { modeOf } from "./shell/mode";
import { useRefreshOn } from "./shell/useRefreshOn";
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
  useRefreshOn(status.changed);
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

// What these show is in their address, so that a bookmark or the back button returns to it.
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
const newStrategyRoute = createRoute({
  getParentRoute: () => signedIn,
  path: "/strategies/new",
  validateSearch: ({ file }): { file?: string | undefined } => ({
    file: typeof file === "string" ? file : undefined,
  }),
  loader: ({ context }) => context.queryClient.ensureQueryData(strategiesQuery),
  component: NewStrategyPage,
});
const strategyRoute = createRoute({
  getParentRoute: () => signedIn,
  path: "/strategies/$strategy",
  validateSearch: (search): RunSearch => readRuns(search),
  loader: ({ context }) => context.queryClient.ensureQueryData(strategiesQuery),
  component: StrategyPage,
});
const positionsRoute = createRoute({
  getParentRoute: () => signedIn,
  path: "/positions",
  validateSearch: (search): ClosedSearch => readClosed(search),
  loader: ({ context }) =>
    Promise.all([
      context.queryClient.ensureQueryData(positionsQuery),
      context.queryClient.ensureQueryData(strategiesQuery),
    ]),
  component: PositionsPage,
});
const ordersRoute = createRoute({
  getParentRoute: () => signedIn,
  path: "/orders",
  validateSearch: (search): EntrySearch => readEntries(search),
  loader: ({ context }) => context.queryClient.ensureQueryData(strategiesQuery),
  component: OrdersPage,
});
const runRoute = createRoute({
  getParentRoute: () => signedIn,
  path: "/orders/$run",
  loader: ({ context, params }) =>
    Promise.all([
      context.queryClient.ensureQueryData(runQuery(Number(params.run))),
      context.queryClient.ensureQueryData(strategiesQuery),
    ]),
  component: RunPage,
  errorComponent: ProblemPage,
});

const routeTree = root.addChildren([
  signInRoute,
  signedIn.addChildren([
    page("/", DashboardPage, [dashboardQuery]),
    page("/portfolio", PortfolioPage, [portfolioQuery, connectionQuery, syncQuery]),
    analyticsRoute,
    transactionsRoute,
    page("/bot", BotPage, [botQuery, strategiesQuery]),
    page("/strategies", StrategiesPage, [strategiesQuery]),
    newStrategyRoute,
    strategyRoute,
    positionsRoute,
    ordersRoute,
    runRoute,
    page("/risk", RiskPage, [riskQuery]),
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
