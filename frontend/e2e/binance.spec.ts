// Connecting Binance and looking at the result, with a stand-in for Binance on the other side.
import { type APIRequestContext, expect, type Page, test } from "@playwright/test";
import {
  buyInDemoTrading,
  code,
  createKeyOnBinance,
  enterKey,
  movePrice,
  resetDemoTrading,
  setTo,
  sidewaysOverflow,
  signIn,
} from "./account";
import { expectToFit, readSum } from "./figures";

const connection = (page: Page) => page.getByRole("region", { name: "Binance connection" });

/** Reads what is new, and waits until that is done. */
async function readNow(page: Page) {
  await page.goto("/settings");
  const history = page.getByRole("region", { name: "Your history" });
  await history.getByRole("button", { name: "Read it now" }).click();
  await expect(history.getByRole("button", { name: "Read it now" })).toBeDisabled();
  await expect(history.getByRole("button", { name: "Read it now" })).toBeEnabled({
    timeout: 60_000,
  });
}

/** The figures follow by themselves soon after the history. */
async function waitForFigures(page: Page) {
  await page.goto("/");
  await expect(page.getByRole("main")).toContainText("Prices of", { timeout: 60_000 });
}

/** What one line of a statement says, such as "Trades". */
function line(page: Page, pane: string, name: string) {
  const row = page
    .getByRole("region", { name: pane })
    .locator("dl > div", { has: page.getByText(name, { exact: true }) });
  return row.getByRole("definition");
}

async function disconnect(page: Page, request: APIRequestContext) {
  const settings = connection(page);
  await settings.getByRole("button", { name: "Disconnect" }).click();
  await settings.getByLabel("Code from your authenticator app").fill("000000");
  await settings.getByRole("button", { name: "Disconnect" }).click();
  await expect(settings.getByRole("alert")).toContainText("That code is wrong");
  await settings.getByLabel("Code from your authenticator app").fill(await code(request));
  await settings.getByRole("button", { name: "Disconnect" }).click();
  await expect(settings.getByRole("button", { name: "Make a key pair" })).toBeVisible();
}

test("Demo Trading: connecting, a trade, a reset and disconnecting", async ({ page, request }) => {
  test.setTimeout(90_000);
  const problems: string[] = [];
  page.on("pageerror", (error) => problems.push(String(error)));
  await setTo(request, "demo");
  await page.goto("/settings");
  await signIn(page, await code(request));
  const settings = connection(page);
  const history = page.getByRole("region", { name: "Your history" });

  await settings.getByRole("button", { name: "Make a key pair" }).click();
  const publicKey = await settings.getByLabel("Public key").inputValue();
  await test.step("the steps lead to Demo Trading, not to the real account", async () => {
    await expect(settings.getByRole("link", { name: "API Management" })).toHaveAttribute(
      "href",
      "https://demo.binance.com/en/my/settings/api-management",
    );
    expect(await sidewaysOverflow(page)).toBe(0);
  });

  await test.step("a key of the real account does not work here", async () => {
    const wrongPlace = await createKeyOnBinance(request, "real", { publicKey });
    await enterKey(page, request, wrongPlace.api_key);
    await expect(settings).toContainText("Demo Trading does not accept the key.");
    await expect(settings).toContainText("or a key of your real account");
  });

  await test.step("a key of Demo Trading does", async () => {
    const { api_key } = await createKeyOnBinance(request, "demo", { publicKey });
    await enterKey(page, request, api_key);
    await expect(settings).toContainText(
      "Connected to Demo Trading. The money in this account is virtual.",
    );
    await expect(history).toContainText(/Last read on .+ Next time: /, { timeout: 60_000 });
    await expect(history.getByRole("row")).toHaveCount(1 + 2);
    await expect(history.getByRole("row", { name: /^Trades/ })).toContainText("1");
  });

  const check = page.getByRole("region", { name: "Does your history add up?" });
  const coins = page.getByRole("region", { name: "Your coins" });
  const orders = page.getByRole("region", { name: "Open orders" });
  const beginning = page.getByRole("region", { name: "Where your history begins" });
  await test.step("the history begins with the virtual coins", async () => {
    await page.goto("/portfolio");
    // The one trade came before that. It is part of the coins, so it must not count again.
    await expect(check).toContainText(
      "Yes. Both coins in your history add up exactly to your balance in Demo Trading.",
    );
    await expect(orders).toContainText("Sell, limit");
    await expect(coins.getByText("0.02").filter({ visible: true })).toBeVisible();
    await expect(beginning).toContainText("with the virtual coins you had at that moment");
    for (const name of ["Added by you", "What Binance cannot supply", "In other wallets"]) {
      await expect(page.getByRole("region", { name })).toHaveCount(0);
    }
    expect(await sidewaysOverflow(page)).toBe(0);
  });

  await test.step("the virtual coins are money put in, not profit", async () => {
    await waitForFigures(page);
    const { parts, total } = await readSum(page.getByRole("region", { name: "How it adds up" }));
    expect(parts).toBe(total);
    await expect(line(page, "How it adds up", "Trades")).toHaveText("0");
    await expect(line(page, "How it adds up", "Realised P&L")).toHaveText("0.00");
    await page.goto("/transactions");
    const transactions = page.getByRole("region", { name: "Your transactions" });
    // One row for each coin.
    await expect(transactions).toContainText("2 transactions, 0.00 USDT in fees");
    await expect(transactions).toContainText("Starting funds");
    await expect(beginning).toContainText("What you did before is not in this list.");
  });

  await test.step("a trade on a pair that the app never saw is found", async () => {
    await buyInDemoTrading(request);
    await readNow(page);
    await expect(history.getByRole("row", { name: /^Trades/ })).toContainText("2");
    await page.goto("/portfolio");
    await expect(check).toContainText("Yes. All 3 coins");
  });

  await test.step("it counts as a trade with a fee", async () => {
    await page.goto("/");
    await expect(line(page, "How it adds up", "Trades")).toHaveText("1", { timeout: 30_000 });
    await expect(line(page, "How it adds up", "Fees paid")).toHaveText("0.75");
    await page.goto("/transactions?type=buy");
    const bought = page.getByRole("region", { name: "Your transactions" });
    await expect(bought).toContainText("1 transaction matches, 0.75 USDT in fees");
    const purchase = bought.locator("tr, li").filter({ hasText: /Buy ?SOL/, visible: true });
    await expect(purchase).toHaveCount(1);
    await expect(purchase).toContainText("0.75 USDT");
    await page.goto("/analytics");
    await expect(page.getByRole("region", { name: "Profit by trading pair" })).toContainText(
      "SOLUSDT",
    );
    await expectToFit(page);
  });

  await test.step("after a reset, the history can start again", async () => {
    await resetDemoTrading(request);
    await readNow(page);
    await page.goto("/portfolio");
    await expect(check).toContainText("Did you reset your virtual funds on Binance?");
    expect(await sidewaysOverflow(page)).toBe(0);
    await beginning.getByRole("button", { name: "Start again" }).click();
    await expect(beginning).toContainText("This cannot be undone.");
    await beginning.getByRole("button", { name: "Start again" }).click();
    await expect(check).toContainText("Yes. Both coins", { timeout: 60_000 });
    await expect(orders).toContainText("You have none in Demo Trading.");
    await expect(check).not.toContainText("reset");
    await waitForFigures(page);
    await expect(line(page, "How it adds up", "Trades")).toHaveText("0");
  });

  await test.step("disconnecting keeps the history", async () => {
    await page.goto("/settings");
    await disconnect(page, request);
    await page.goto("/portfolio");
    await expect(page.getByText("Binance is not connected any more")).toBeVisible();
    await expect(coins).toContainText("BTC");
    await expect(beginning.getByRole("button")).toHaveCount(0);
  });

  await test.step("the real account does not show anything of it", async () => {
    await setTo(request, "real");
    await page.reload();
    await expect(page.getByRole("main")).toContainText("Real account, read only");
    await expect(page.getByRole("main")).not.toContainText("Demo Trading");
    await expect(beginning).toHaveCount(0);
  });

  expect(problems).toEqual([]);
});

test("The real account: connecting, reading the history and disconnecting", async ({
  page,
  request,
}) => {
  // It goes through everything in one piece, and reads the history twice.
  test.setTimeout(90_000);
  const problems: string[] = [];
  page.on("pageerror", (error) => problems.push(String(error)));
  await setTo(request, "real");
  await page.goto("/settings");
  await signIn(page, await code(request));
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Settings");
  const settings = connection(page);
  const history = page.getByRole("region", { name: "Your history" });

  await test.step("a key that can trade is refused and deleted", async () => {
    await settings.getByRole("button", { name: "I already have a key with a secret key" }).click();
    const tooPowerful = await createKeyOnBinance(request, "real", { mayTrade: true });
    await settings.getByLabel("Secret key").fill(tooPowerful.secret ?? "");
    await enterKey(page, request, tooPowerful.api_key);
    await expect(settings).toContainText(
      "The key was deleted. This key can do more than read. Switch these off on Binance: Spot & Margin Trading.",
    );
    await expect(page.getByRole("region", { name: "Latest problems" })).toContainText(
      "Binance key refused and deleted",
    );
  });

  await settings.getByRole("button", { name: "Make a key pair" }).click();
  const publicKey = await settings.getByLabel("Public key").inputValue();
  expect(publicKey).toContain("BEGIN PUBLIC KEY");

  await test.step("a mistyped key can be entered again", async () => {
    await enterKey(page, request, "0".repeat(64));
    await expect(settings).toContainText("Binance does not accept the key. It may be mistyped");
    await expect(settings.getByLabel("Public key")).toHaveValue(publicKey);
  });

  await test.step("a key that can only read is accepted", async () => {
    const { api_key } = await createKeyOnBinance(request, "real", { publicKey });
    await enterKey(page, request, api_key);
    await expect(settings).toContainText(
      "Connected. This key can read your account and do nothing else.",
    );
    await expect(settings).toContainText("Any internet address");
    // Without waiting for the next time this page would look again.
    await expect(history).toContainText("Reading your history", { timeout: 4_000 });
    await expect(history).not.toContainText("The sync program is not running");
  });

  await test.step("the history is read", async () => {
    await expect(history).toContainText(/Last read on .+ Next time: /, { timeout: 60_000 });
    await expect(history.getByRole("row", { name: /^Trades/ })).toContainText("5");
    await readNow(page);
    expect(await sidewaysOverflow(page)).toBe(0);
  });

  const statement = page.getByRole("region", { name: "How it adds up" });
  await test.step("the Dashboard says what it is all worth", async () => {
    await waitForFigures(page);
    const { parts, total } = await readSum(statement);
    expect(parts).toBe(total);
    expect(total).toBeGreaterThan(0);
    await expect(line(page, "How it adds up", "Trades")).toHaveText("6");
    await expect(line(page, "How it adds up", "Withdrawal fees")).toHaveText(/^\u2212/);
    // Another day in the chart makes the statement show that day, and it still adds up.
    await page.getByRole("slider", { name: "Portfolio value by day" }).press("PageDown");
    await expect(statement).not.toContainText("USDT");
    const before = await readSum(statement);
    expect(before.parts).toBe(before.total);
    expect(before.total).not.toBe(total);
    await page.keyboard.press("Escape");
    await expect(statement).toContainText("USDT");
    await expectToFit(page);
  });

  await test.step("new prices show up by themselves, also while you point at today", async () => {
    await expect(page.getByRole("main")).toContainText(/Prices of \d+ \w+, \d\d:\d\d:\d\d/);
    const chart = page.getByRole("slider", { name: "Portfolio value by day" });
    for (const key of ["Escape", "End"]) {
      await chart.press(key);
      const { total } = await readSum(statement);
      await movePrice(request, "BTCUSDT", "1.05");
      await expect
        .poll(async () => (await readSum(statement)).total, { timeout: 5_000 })
        .toBeGreaterThan(total);
      const { parts, total: now } = await readSum(statement);
      expect(parts).toBe(now);
    }
    // The chart still points at today, and says the same as the statement.
    const today = await chart.getAttribute("aria-valuemax");
    await expect(chart).toHaveAttribute("aria-valuenow", today ?? "");
    await page.keyboard.press("Escape");
  });

  await test.step("Analytics goes from the value at the start to the value at the end", async () => {
    await page.goto("/analytics");
    const period = page.getByRole("region", { name: "In this period" });
    const everything = await readSum(period);
    expect(everything.parts).toBe(everything.total);
    await expect(line(page, "In this period", "Value at the start")).toHaveText("0.00");
    await expect(line(page, "In this period", "Trades")).toHaveText("6");
    await expect(line(page, "Closed trades", "Win rate")).toContainText("%");

    await page.getByRole("button", { name: "One month" }).click();
    await expect(line(page, "In this period", "Trades")).toHaveText("0");
    const month = await readSum(period);
    expect(month.parts).toBe(month.total);
    expect(month.total).toBe(everything.total);
    // The address keeps the period, so a bookmark or a reload shows the same.
    await page.reload();
    await expect(line(page, "In this period", "Trades")).toHaveText("0");
    await expect(page.getByRole("button", { name: "One month" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });

  await test.step("its charts can be read with the keyboard, and as tables", async () => {
    await page.getByRole("button", { name: "Everything", exact: true }).click();
    await expect(line(page, "In this period", "Trades")).toHaveText("6");
    const views = page.getByRole("group", { name: "What to show" });
    for (const view of ["Value", "Growth", "Profit"]) {
      await views.getByRole("button", { name: view }).click();
      const chart = page.getByRole("slider", { name: `${view} over time` });
      await chart.press("Home");
      await expect(chart).toHaveAttribute("aria-valuenow", "0");
      await expect(chart).toHaveAttribute(
        "aria-valuetext",
        new RegExp(`20\\d\\d: ${view === "Profit" ? "Realised" : view} `),
      );
    }
    await page
      .getByRole("region", { name: "One coin over time" })
      .getByLabel("Coin")
      .selectOption("BTC");
    await expect(page.getByRole("slider", { name: "BTC by day" })).toBeVisible();
    // Each of these buttons gets another name once it was used.
    const asTable = page.getByRole("button", { name: "Show as a table" });
    for (let left = await asTable.count(); left > 0; left--) await asTable.first().click();
    await expect(page.getByRole("slider")).toHaveCount(0);
    await expect(
      page.getByRole("region", { name: "Every day of BTC" }).getByRole("row"),
    ).not.toHaveCount(1);
    await expectToFit(page);
  });

  await test.step("a period without any history says so", async () => {
    await page.goto("/analytics?from=2020-01-01&to=2020-02-01");
    await expect(page.getByRole("alert")).toHaveText("Your history has nothing in this period.");
    await page.getByRole("button", { name: "Everything", exact: true }).click();
    await expect(page.getByRole("region", { name: "In this period" })).toBeVisible();
  });

  await test.step("the transactions can be filtered and searched", async () => {
    await page.goto("/transactions");
    const transactions = page.getByRole("region", { name: "Your transactions" });
    await expect(transactions).toContainText(/^\d+ transactions, [\d.]+ USDT in fees/);
    const all = (await transactions.innerText()).split(",")[0] ?? "";
    await expectToFit(page);

    await page.getByRole("combobox", { name: "Type" }).selectOption({ label: "Convert (1)" });
    await expect(transactions).toContainText("1 transaction matches");
    await expect(transactions).toContainText("0.00312");
    await expect(page).toHaveURL(/\?type=convert$/);
    await page.getByRole("searchbox").fill("nothing like this");
    await expect(transactions).toContainText("No transaction matches.");
    await transactions.getByRole("button", { name: "Show everything" }).click();
    await expect(transactions).toContainText(all);
    await expect(page.getByRole("searchbox")).toHaveValue("");

    await page.getByRole("searchbox").fill("launchpool");
    await expect(transactions).toContainText("1 transaction matches");
    await expect(transactions).toContainText("42");
  });

  await test.step("the orders have a list of their own", async () => {
    await page.getByRole("button", { name: "Orders", exact: true }).click();
    const orders = page.getByRole("region", { name: "Your orders" });
    await expect(orders).toContainText("No order matches.");
    await orders.getByRole("button", { name: "Show everything" }).click();
    await expect(orders).toContainText("6 orders");
    await page.getByRole("combobox", { name: "Status" }).selectOption("Open");
    await expect(orders).toContainText("1 order matches");
    await expect(orders.getByText("0.005 of 0.02").filter({ visible: true })).toBeVisible();
    await expectToFit(page);
  });

  await page.goto("/portfolio");
  const check = page.getByRole("region", { name: "Does your history add up?" });
  await test.step("the Portfolio shows the coins and the one thing that is missing", async () => {
    const coins = page.getByRole("region", { name: "Your coins" });
    await expect(coins.getByText("BTC", { exact: true }).filter({ visible: true })).toBeVisible();
    await expect(coins).toContainText(/[\d,]+\.\d\d USDT in total/);
    await expect(check).toContainText(/\d+ of the \d+ coins in your history add up/);
    await expect(check.getByText("+50").filter({ visible: true })).toBeVisible();
    await expect(page.getByRole("region", { name: "What Binance cannot supply" })).toContainText(
      "P2P trades before",
    );
    await expect(page.getByRole("region", { name: "In other wallets" })).toContainText(
      "about 12.50 USDT",
    );
    await expect(page.getByRole("region", { name: "Open orders" })).toContainText("Sell, limit");
    await expectToFit(page);
  });

  await test.step("an entry by hand fills the gap, and can be removed again", async () => {
    const byHand = page.getByRole("region", { name: "Added by you" });
    await byHand.getByRole("button", { name: "Add an entry" }).click();
    await byHand.getByLabel("When, on your own clock").fill(monthsAgo(9));
    await byHand.getByLabel("Amount that came in").fill("50");
    await byHand.getByLabel("Coin", { exact: true }).fill("usdt");
    await byHand.getByLabel("Note, if you like").fill("Bought from someone");
    await byHand.getByRole("button", { name: "Add", exact: true }).click();
    await expect(byHand).toContainText("Coins came in: +50 USDT");
    await expect(check).toContainText(/Yes\. All \d+ coins/);
    expect(await sidewaysOverflow(page)).toBe(0);
    await byHand.getByRole("button", { name: "Remove" }).click();
    await expect(byHand).not.toContainText("Coins came in: +50 USDT");
    await expect(check.getByText("+50").filter({ visible: true })).toBeVisible();
  });

  await test.step("disconnecting keeps the history", async () => {
    await page.goto("/settings");
    await disconnect(page, request);
    await page.goto("/portfolio");
    await expect(page.getByText("Binance is not connected any more")).toBeVisible();
    await expect(page.getByRole("region", { name: "Your coins" })).toContainText("BTC");
  });

  expect(problems).toEqual([]);
});

test("signing out everywhere ends the session of every browser", async ({
  page,
  request,
  browser,
}) => {
  await page.goto("/settings");
  await signIn(page, await code(request));
  const other = await browser.newContext();
  const elsewhere = await other.newPage();
  await elsewhere.goto("http://localhost:4173/orders");
  await signIn(elsewhere, await code(request));
  await expect(elsewhere.getByRole("heading", { level: 1 })).toHaveText("Order history");

  await page.reload();
  const browsers = page.getByRole("region", { name: "Signed-in browsers" });
  await expect(browsers.getByText(/, this one$/)).toHaveCount(1);
  expect(await browsers.getByRole("listitem").count()).toBeGreaterThanOrEqual(2);
  await browsers.getByRole("button", { name: "Sign out everywhere" }).click();
  await expect(page.getByRole("heading", { name: "Sign in to Binance bot" })).toBeVisible();
  await elsewhere.reload();
  await expect(elsewhere.getByRole("heading", { name: "Sign in to Binance bot" })).toBeVisible();
  await other.close();
});

/** In the form that the date field uses. */
function monthsAgo(months: number): string {
  const day = new Date();
  day.setMonth(day.getMonth() - months);
  return day.toISOString().slice(0, 16);
}
