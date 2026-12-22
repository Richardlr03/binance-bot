import type { QueryClient } from "@tanstack/react-query";
import { useMutation, useQueryClient, useSuspenseQuery } from "@tanstack/react-query";
import {
  createRootRouteWithContext,
  createRoute,
  createRouter,
  Outlet,
  redirect,
  useRouter,
} from "@tanstack/react-router";
import { sessionQuery, signOut } from "./api/session";
import { statusQuery } from "./api/status";
import { DashboardPage } from "./pages/dashboard/DashboardPage";
import { NotBuiltPage } from "./pages/NotBuiltPage";
import { ProblemPage } from "./pages/ProblemPage";
import { SignInPage } from "./pages/SignInPage";
import { Frame } from "./shell/Frame";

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
  const queryClient = useQueryClient();
  const router = useRouter();
  const leave = useMutation({
    mutationFn: signOut,
    onSuccess: async () => {
      // Nothing about the account stays in memory after signing out.
      queryClient.clear();
      queryClient.setQueryData(sessionQuery.queryKey, null);
      await router.navigate({ to: "/sign-in" });
    },
  });
  return (
    <Frame
      username={session?.username ?? ""}
      environment={status.environment}
      onSignOut={() => leave.mutate()}
    >
      <Outlet />
    </Frame>
  );
}

const page = <Path extends string>(path: Path, component: () => React.ReactNode) =>
  createRoute({ getParentRoute: () => signedIn, path, component });
const later = <Path extends string>(path: Path, title: string) =>
  page(path, () => <NotBuiltPage title={title} />);

const routeTree = root.addChildren([
  signInRoute,
  signedIn.addChildren([
    page("/", DashboardPage),
    later("/portfolio", "Portfolio"),
    later("/analytics", "Analytics"),
    later("/transactions", "Transaction history"),
    later("/bot", "Trading bot"),
    later("/strategies", "Strategies"),
    later("/positions", "Open positions"),
    later("/orders", "Order history"),
    later("/risk", "Risk management"),
    later("/settings", "Settings"),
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
