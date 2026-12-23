import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  RouterProvider,
} from "@tanstack/react-router";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { DashboardView } from "../src/pages/dashboard/DashboardView";
import { Frame, Page } from "../src/shell/Frame";
import { makeExample } from "./example";
import "../src/styles.css";

const example = makeExample();

function Preview() {
  return (
    <>
      <p className="sticky top-0 z-10 bg-attention px-4 py-1.5 text-center font-semibold text-ground">
        Example figures, made up to show the design. This is not your account.
      </p>
      <Frame username="example" mode="demo" onSignOut={() => undefined}>
        <Page title="Dashboard">
          <DashboardView data={example} isConnected />
        </Page>
      </Frame>
    </>
  );
}

const router = createRouter({
  routeTree: createRootRoute({ component: Preview, notFoundComponent: Preview }),
  history: createMemoryHistory({ initialEntries: ["/"] }),
});

const container = document.getElementById("root");
if (container) {
  createRoot(container).render(
    <StrictMode>
      <RouterProvider router={router as never} />
    </StrictMode>,
  );
}
