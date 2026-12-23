import { expect, test } from "@playwright/test";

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
  await page.route("/api/status", (route) =>
    route.fulfill({
      json: { environment: "paper", binance_account: "demo", binance: "not connected" },
    }),
  );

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
