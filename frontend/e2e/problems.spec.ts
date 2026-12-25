import { expect, type Page, test } from "@playwright/test";

/** Stands in for the server, for what cannot be made to happen on the real one. */
async function answer(page: Page, answers: Record<string, unknown>) {
  for (const [address, json] of Object.entries(answers)) {
    await page.route(address, (route) => route.fulfill({ json }));
  }
}

const STATUS = {
  environment: "paper",
  binance_account: "real",
  binance: "not connected",
  changed: "",
};

test("says so when the server is away, and works once it is back", async ({ page }) => {
  await page.route("/api/**", (route) => route.abort());
  await page.goto("/");
  await expect(page.getByText("Cannot reach the app's server.")).toBeVisible({ timeout: 15_000 });

  await page.unroute("/api/**");
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByRole("heading", { name: "Sign in to Binance bot" })).toBeVisible();
});

test("a wrong address leads back to the Dashboard", async ({ page }) => {
  await page.goto("/no-such-page");
  await expect(page.getByText("There is no page at this address.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Go to the Dashboard" })).toBeVisible();
});

test("signing in never leads to another site", async ({ page }) => {
  // Stands in for the server, because only what the page does afterwards matters here.
  let isSignedIn = false;
  await page.route("/api/session", (route) => {
    if (route.request().method() === "POST") isSignedIn = true;
    return isSignedIn
      ? route.fulfill({ json: { username: "someone", expires_at: "2027-01-01T00:00:00Z" } })
      : route.fulfill({ status: 401, json: { detail: "Sign in to continue." } });
  });
  await answer(page, {
    "/api/status": STATUS,
    "/api/strategies": { intervals: [], files: [], strategies: [] },
  });
  for (const address of ["/api/dashboard", "/api/bot/orders"]) {
    await page.route(address, (route) =>
      route.fulfill({ status: 409, json: { detail: "Binance is not connected." } }),
    );
  }

  for (const [next, landing] of [
    ["/orders", "Order history"],
    ["https://evil.example", "Dashboard"],
    ["//evil.example", "Dashboard"],
    ["/\\evil.example", "Dashboard"],
    ["/\t/evil.example", "Dashboard"],
    ["//", "Dashboard"],
    ["javascript:alert(1)", "Dashboard"],
  ] as const) {
    isSignedIn = false;
    await page.goto(`/sign-in?next=${encodeURIComponent(next)}`);
    await page.getByLabel("Username").fill("someone");
    await page.getByLabel("Password").fill("a password");
    await page.getByLabel("Code from your authenticator app").fill("123456");
    await page.getByRole("button", { name: "Sign in" }).click();
    await expect(page.getByRole("heading", { level: 1 }), next).toHaveText(landing);
    expect(new URL(page.url()).origin).toBe("http://localhost:4173");
  }
});

/** Settings, when Binance answers so fast that the page never sees the key being checked. */
async function openSettings(page: Page, publicKey: string | null, checked: object) {
  const connection = {
    status: publicKey ? "preparing" : "not connected",
    reason: null,
    key_type: null,
    public_key: publicKey,
    api_key_last4: null,
    restricted_to_address: null,
    checked_at: null,
    account: null,
  };
  await answer(page, {
    "/api/session": { username: "someone", expires_at: "2027-01-01T00:00:00Z" },
    "/api/status": STATUS,
    "/api/binance": connection,
    "/api/sync": { program_is_running: true, run: null, next_at: null, streams: [] },
    "/api/problems": [],
    "/api/sessions": [],
  });
  await page.route("/api/binance/connect", (route) => {
    Object.assign(connection, checked);
    return route.fulfill({ status: 202, json: null });
  });
  await page.goto("/settings");
  return page.getByRole("region", { name: "Binance connection" });
}

test("a secret key that is refused at once does not stay in the form", async ({ page }) => {
  const reason = "This key can do more than read.";
  const pane = await openSettings(page, null, { status: "refused", reason });
  await pane.getByRole("button", { name: "I already have a key with a secret key" }).click();
  await pane.getByLabel("API key").fill("an API key");
  await pane.getByLabel("Secret key").fill("a secret key");
  await pane.getByLabel("Code from your authenticator app").fill("123456");
  await pane.getByRole("button", { name: "Connect", exact: true }).click();
  await expect(pane).toContainText(`The key was deleted. ${reason}`);
  await expect(pane.getByRole("button", { name: "Make a key pair" })).toBeVisible();
  await expect(pane.getByRole("textbox")).toHaveCount(0);
});

test("an API key that Binance does not know does not stay in the form", async ({ page }) => {
  const reason = "Binance does not know this key.";
  const pane = await openSettings(page, "the public key", { reason });
  await pane.getByLabel("API key").fill("an API key");
  await pane.getByLabel("Code from your authenticator app").fill("123456");
  await pane.getByRole("button", { name: "Connect", exact: true }).click();
  await expect(pane).toContainText(reason);
  // The key pair is still good, so another API key can be entered.
  await expect(pane.getByLabel("Public key")).toHaveValue("the public key");
  await expect(pane.getByLabel("API key")).toHaveValue("");
});
