import { expect, test } from "@playwright/test";
import { code, openMenuOnPhone, setTo, sidewaysOverflow, signIn } from "./account";

const PAGES = [
  ["Dashboard", "/"],
  ["Portfolio", "/portfolio"],
  ["Analytics", "/analytics"],
  ["Transaction history", "/transactions"],
  ["Trading bot", "/bot"],
  ["Strategies", "/strategies"],
  ["Open positions", "/positions"],
  ["Order history", "/orders"],
  ["Risk management", "/risk"],
  ["Settings", "/settings"],
] as const;

test("signing in, opening every page and signing out", async ({ page, context, request }) => {
  const problems: string[] = [];
  page.on("pageerror", (error) => problems.push(String(error)));
  await setTo(request, "demo");
  const fresh = await code(request);

  await test.step("a page asks for a sign-in first", async () => {
    await page.goto("/orders");
    await expect(page.getByRole("heading", { name: "Sign in to Binance bot" })).toBeVisible();
  });

  await test.step("a wrong code is refused", async () => {
    await signIn(page, fresh === "000000" ? "111111" : "000000");
    await expect(page.getByRole("alert")).toHaveText("The username, password or code is wrong.");
    await expect(page.getByLabel("Code from your authenticator app")).toBeFocused();
    await expect(page.getByLabel("Code from your authenticator app")).toHaveValue("");
  });

  await test.step("the right details open the page that was asked for", async () => {
    await signIn(page, fresh);
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Order history");
  });

  await test.step("the page cannot read the session cookie", async () => {
    const cookies = await context.cookies();
    expect(cookies.find(({ name }) => name === "__Host-session")).toMatchObject({
      httpOnly: true,
      secure: true,
      sameSite: "Strict",
    });
    expect(await page.evaluate(() => document.cookie)).not.toContain("__Host-session");
  });

  for (const [name, path] of PAGES) {
    await test.step(`${name} opens and fits the screen`, async () => {
      await openMenuOnPhone(page);
      await page.getByRole("navigation").getByRole("link", { name, exact: true }).click();
      await expect(page).toHaveURL(path);
      await expect(page.getByRole("heading", { level: 1 })).toHaveText(name);
      const mode = page.getByRole("main").getByText("Demo Trading", { exact: true });
      await expect(mode).toBeVisible();
      expect(await sidewaysOverflow(page)).toBe(0);
    });
  }

  await test.step("the Dashboard says that Binance is not connected", async () => {
    await page.goto("/");
    await expect(page.getByRole("heading", { name: "Binance is not connected" })).toBeVisible();
    await expect(page.getByText("There are no holdings to show yet.")).toBeVisible();
  });

  await test.step("signing out ends the session", async () => {
    await openMenuOnPhone(page);
    await page.getByRole("button", { name: "Sign out" }).click();
    await expect(page.getByRole("heading", { name: "Sign in to Binance bot" })).toBeVisible();
    await page.goto("/orders");
    await expect(page.getByRole("heading", { name: "Sign in to Binance bot" })).toBeVisible();
  });

  expect(problems).toEqual([]);
});
