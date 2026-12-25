// The trading bot, from the first limits to the emergency stop. The engine is the real one, and the
// strategy is the order check that comes with the app. Only Binance is a stand-in.
import { type APIRequestContext, expect, type Locator, type Page, test } from "@playwright/test";
import {
  code,
  createKeyOnBinance,
  enterKey,
  movePrice,
  setTo,
  signIn,
  waitForNext,
} from "./account";
import { expectToFit } from "./figures";

const pane = (page: Page | Locator, name: string) =>
  page.getByRole("region", { name, exact: true });

// Tables turn into lists on a phone, and the other one is hidden then.
const row = (page: Page | Locator, name: string, text: string | RegExp) =>
  pane(page, name).locator("tr, li").filter({ hasText: text, visible: true });

/** Everything about one signal of a run, such as "1. Open long". */
const signal = (page: Page, name: string) => page.getByRole("group", { name, exact: true });

const status = (page: Page) => page.getByRole("status");

/** Of a transaction. It has a column in the table, and a line of its own on a phone. */
const profit = (transaction: Locator) =>
  transaction.locator("td:last-child").or(transaction.getByText(/^Profit/));

const GAIN = /\+[1-9]\d*\.\d\d/;
const LOSS = /\u2212[1-9]\d*\.\d\d/;

const BOTH = "1 long and 1 short";

const LIMITS = {
  // Of 4,049.05 USDT or 0.04 BTC, this is less than the smallest order that Binance accepts.
  "Allocation per trade, %": "0.05",
  "Maximum per coin, %": "80",
  "Maximum exposure, %": "90",
  "Minimum cash reserve, USDT": "1000",
  "Maximum open positions": "3",
  "Maximum daily loss, %": "10",
  "Risk per trade, %": "1",
  "Maximum slippage, %": "1",
};

async function start(page: Page, request: APIRequestContext) {
  await page.getByRole("button", { name: "Start" }).click();
  await page.getByLabel("Code from your authenticator app").fill(await code(request));
  await page.getByRole("button", { name: "Start" }).click();
  await expect(status(page)).toContainText("Running");
}

/** Everything about the run that a list shows first. */
async function openRun(page: Page, list: string, text: string) {
  await row(page, list, text).first().getByRole("link").last().click();
  await expect(pane(page, "The signal").first()).toBeVisible();
}

test("The bot: limits, a strategy, its orders and the emergency stop", async ({ page, request }, {
  project,
}) => {
  test.setTimeout(120_000);
  const problems: string[] = [];
  page.on("pageerror", (error) => problems.push(String(error)));
  const name = `Check on the ${project.name}`;
  await setTo(request, "demo");
  await page.goto("/bot");
  await signIn(page, await code(request));

  await test.step("without an account, it says what to do first", async () => {
    await expect(status(page)).toContainText("Stopped");
    await expect(page.getByRole("button", { name: "Start" })).toBeDisabled();
    await expect(page.getByText("Connect Demo Trading on the Settings page first.")).toBeVisible();
    await page.getByRole("link", { name: "Settings page" }).click();
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Settings");
  });

  await test.step("a key of Demo Trading may trade", async () => {
    const settings = pane(page, "Binance connection");
    await settings.getByRole("button", { name: "I already have a key with a secret key" }).click();
    const key = await createKeyOnBinance(request, "demo", { mayTrade: true });
    await settings.getByLabel("Secret key").fill(key.secret ?? "");
    await enterKey(page, request, key.api_key);
    await expect(settings).toContainText("Connected to Demo Trading.");
  });

  await test.step("the limits are yours to set", async () => {
    await page.goto("/risk");
    const limits = pane(page, "Your limits");
    for (const [label, value] of Object.entries(LIMITS)) {
      await limits.getByLabel(label).fill(value);
    }
    // The first ones need the code. Later, only looser ones do.
    const codeField = limits.getByLabel("Code from your authenticator app");
    if (await codeField.isVisible()) await codeField.fill(await code(request));
    await limits.getByRole("button", { name: "Save" }).click();
    await expect(limits.getByRole("status")).toHaveText("Saved.");
    await expect(codeField).toHaveCount(0);
    await expectToFit(page);
  });

  await test.step("a strategy is one of your files with its own settings", async () => {
    await page.goto("/strategies");
    await expect(row(page, "Your files", "unfinished.py")).toContainText(
      "SyntaxError: '(' was never closed (unfinished.py, line 1)",
    );
    await page.getByRole("link", { name: "Add a strategy" }).click();
    const form = pane(page, "The strategy");
    await form.getByLabel("Name").fill(name);
    await form.getByLabel("Runs").selectOption("Every 5 minutes");
    await form.getByLabel("What it opens").selectOption("both");
    await form.getByLabel("How many times").fill("0");
    await form.getByLabel("Distance in percent").fill("4");
    await form.getByLabel("Pairs", { exact: true }).fill("btc");
    await form.getByRole("button", { name: "Add", exact: true }).click();
    await expect(form.getByRole("list", { name: "Chosen pairs" })).toHaveText("BTCUSDT");
    await expect(form).toContainText(/Shorts can sell at most [\d.,]+ BTC of yours now\./);
    await form.getByLabel("Budget in USDT, if you want one").fill("300");
    await form.getByRole("button", { name: "Add the strategy" }).click();
    await expect(form).toContainText("How many timesThis must be at least 1.");
    await form.getByLabel("How many times").fill("2");
    await expectToFit(page);
    await form.getByRole("button", { name: "Add the strategy" }).click();
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Strategies");
    const isOn = page.getByRole("switch", { name: `${name} trades`, exact: true });
    await expect(isOn).not.toBeChecked();
    await isOn.click();
    await expect(isOn).toBeChecked();
    await expectToFit(page);
  });

  await test.step("starting needs the code from the authenticator app", async () => {
    // From here on there are always some minutes left until the next run.
    await waitForNext(request, 5);
    await page.goto("/bot");
    await page.getByRole("button", { name: "Start" }).click();
    await page.getByLabel("Code from your authenticator app").fill("000000");
    await page.getByRole("button", { name: "Start" }).click();
    await expect(page.getByRole("alert")).toContainText("That code is wrong");
    await page.getByRole("button", { name: "Cancel" }).click();
    await start(page, request);
    await expect(row(page, "What happened", "Bot started").first()).toBeVisible();
  });

  await test.step("a signal that the limits do not allow says why", async () => {
    await waitForNext(request, 5);
    const refused = row(page, "Last signals", "Not allowed by your limits");
    await expect(refused).toHaveCount(2, { timeout: 30_000 });
    await expect(refused.filter({ hasText: "Open long BTCUSDT" })).toContainText("Too small");
    await expect(refused.filter({ hasText: "Open short BTCUSDT" })).toContainText("Too small");
    await openRun(page, "Last signals", "Not allowed by your limits");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("2 signals, BTCUSDT");
    const long = signal(page, "1. Open long");
    await expect(pane(long, "The signal")).toContainText("Open long. The first half of the check");
    await expect(pane(long, "The checks")).toContainText(/2 of \d+ checks did not pass\./);
    await expect(row(long, "The checks", "Binance's smallest order")).toContainText("No");
    await expect(row(long, "The checks", "Large enough for its stop-loss")).toContainText("No");
    const short = signal(page, "2. Open short");
    await expect(row(short, "The checks", "Large enough to be bought back")).toContainText("No");
    await expect(row(short, "The checks", "A short has a stop-loss")).toContainText("Yes");
    await expect(pane(page, "The order")).toHaveCount(0);
    await expect(pane(page, "What it saw")).toContainText(/BTC for a short0\.04/);
    await expectToFit(page);
  });

  await test.step("a looser limit needs the code", async () => {
    await page.goto("/risk");
    const limits = pane(page, "Your limits");
    await limits.getByLabel("Allocation per trade, %").fill("5");
    await limits.getByRole("button", { name: "Save" }).click();
    const codeField = limits.getByLabel("Code from your authenticator app");
    await expect(codeField).toBeVisible();
    await codeField.fill(await code(request));
    await limits.getByRole("button", { name: "Save" }).click();
    await expect(limits.getByRole("status")).toHaveText("Saved.");
    await expect(limits).toContainText("202.45 USDT at the moment");
  });

  await test.step("the next run opens a long and a short, and one does not close the other", async () => {
    await waitForNext(request, 5);
    await page.goto("/positions");
    for (const position of ["Long BTC", "Short BTC"]) {
      const shown = row(page, BOTH, position);
      await expect(shown).toHaveCount(1, { timeout: 30_000 });
      await expect(shown).toContainText(name);
      await expect(shown).not.toContainText("is being placed", { timeout: 15_000 });
    }
    await expect(row(page, "Coins that your strategies trade", "BTC")).toHaveCount(1);
    await expectToFit(page);
    await openRun(page, BOTH, "Short BTC");
    const long = signal(page, "1. Open long");
    await expect(pane(long, "1. Open long: Filled")).toContainText(
      /Bought 0\.00\d+ BTC for \d+\.\d\d USDT\. It is still open\./,
    );
    await expect(pane(long, "The checks")).toContainText(/All \d+ checks passed\./);
    const decided = "This one decided the size.";
    await expect(row(long, "The checks", decided)).toContainText("Allocation per trade");
    const sales = pane(long, "Its other orders");
    await expect(sales).toContainText("Stop-loss of long. Waiting on Binance.");
    await expect(sales).toContainText("Take-profit of long. Waiting on Binance.");
    await sales.getByText("Stop-loss").first().click();
    await expect(sales).toContainText("Sells when the price falls to");

    // The long left less than this of the budget.
    const short = signal(page, "2. Open short");
    await expect(pane(short, "2. Open short: Filled")).toContainText(
      /Sold 0\.00\d+ BTC for \d+\.\d\d USDT\. It is still open\./,
    );
    await expect(row(short, "The checks", decided)).toContainText("Budget of the strategy");
    const purchases = pane(short, "Its other orders");
    await purchases.getByText("Stop-loss").first().click();
    await expect(purchases).toContainText("Buys back when the price rises to");
    await expectToFit(page);
  });

  await test.step("every page follows the price by itself", async () => {
    const pages = [
      ["/positions", BOTH, /([+\u2212][\d,.]+) USDT unrealised in total/],
      ["/bot", "Running", /Result today([+\u2212][\d,.]+)/],
      ["/risk", "In use", /Equity([\d,.]+)/],
    ] as const;
    for (const [address, name, figure] of pages) {
      await page.goto(address);
      const shown = pane(page, name);
      await expect(shown).toContainText(figure);
      const read = async () => figure.exec((await shown.textContent()) ?? "")?.[1];
      const before = await read();
      await movePrice(request, "BTCUSDT", "1.002");
      await expect.poll(read, { timeout: 5_000 }).not.toBe(before);
    }
  });

  await test.step("how much of the budget is used", async () => {
    await page.goto("/risk");
    await expect(pane(page, "Budgets of your strategies")).toContainText(
      new RegExp(`${name}2\\d\\d\\.\\d\\d of 300\\.00`),
    );
    await expect(pane(page, "In use")).toContainText("Different coins1 of 3");
    await expect(pane(page, "In use")).toContainText("Kept to buy back shorts");
    await expect(pane(page, "Today, since 00:00 UTC")).toContainText("Largest loss today");
  });

  await test.step("a higher price is good for the long and bad for the short", async () => {
    await movePrice(request, "BTCUSDT", "1.02");
    await page.goto("/positions");
    await expect(row(page, BOTH, "Long BTC")).toContainText(GAIN, { timeout: 5_000 });
    await expect(row(page, BOTH, "Short BTC")).toContainText(LOSS, { timeout: 5_000 });
  });

  await test.step("the run after that closes both, each with its own result", async () => {
    await waitForNext(request, 5);
    await page.goto("/bot");
    await expect(row(page, "Last trades", "Close long BTCUSDT")).toContainText(GAIN, {
      timeout: 30_000,
    });
    await expect(row(page, "Last trades", "Close short BTCUSDT")).toContainText(LOSS, {
      timeout: 30_000,
    });
    await expect(row(page, "Strategies", name)).toContainText(GAIN);
    await expectToFit(page);
    await openRun(page, "Last trades", "Close short BTCUSDT");
    const closed = pane(signal(page, "2. Close short"), "The short that it was about");
    await expect(closed).toContainText("It closed on");
    await expect(closed.getByRole("definition").getByRole("link")).toHaveCount(1);
    await expectToFit(page);
  });

  await test.step("the closed positions keep their entry, exit and profit", async () => {
    await page.goto("/positions");
    await expect(pane(page, "Nothing is open at the moment")).toBeVisible();
    const closed = pane(page, "Closed positions");
    await expect(closed).toContainText("2 positions");
    await expect(row(page, "Closed positions", "Long BTC")).toContainText(GAIN);
    await expect(row(page, "Closed positions", "Short BTC")).toContainText(LOSS);
    await expectToFit(page);
    await closed.getByRole("button", { name: "Shorts" }).click();
    await expect(closed).toContainText("1 position matches");
    await expect(row(page, "Closed positions", "Long BTC")).toHaveCount(0);
    await expect(page).toHaveURL(/\?side=short$/);
  });

  await test.step("in your transactions, only the trade that closes one has a profit", async () => {
    await page.goto("/transactions?type=buy");
    const bought = row(page, "Your transactions", "BTC");
    // The one that bought the short back, the one that opened the long, and one from before.
    await expect(profit(bought.first())).toContainText(LOSS, { timeout: 30_000 });
    await page.goto("/transactions?type=sell");
    const sold = row(page, "Your transactions", "BTC");
    await expect(sold).toHaveCount(2);
    await expect(profit(sold.first())).toContainText(GAIN);
    await expect(profit(sold.last()).filter({ hasText: /\d/ })).toHaveCount(0);
    await expectToFit(page);
  });

  await test.step("every order is in the history, and the address keeps the filter", async () => {
    await page.goto("/orders");
    const orders = pane(page, "Orders of the bot");
    // Two were too small. The others opened, protected and closed the long and the short.
    await expect(orders).toContainText("10 orders");
    await page.getByRole("combobox", { name: "Outcome" }).selectOption("Rejected");
    await expect(orders).toContainText("2 orders match");
    await expect(row(page, "Orders of the bot", "Too small for Binance")).toHaveCount(2);
    await page.getByRole("combobox", { name: "Outcome" }).selectOption("Any");
    await page.getByRole("combobox", { name: "Kind" }).selectOption("Stop-loss");
    await expect(row(page, "Orders of the bot", "Stop-loss of short BTCUSDT")).toContainText(
      "Cancelled",
    );
    await expect(page).toHaveURL(/\?kind=stop-loss$/);
    await page.reload();
    await expect(orders).toContainText("2 orders match");
    await expectToFit(page);
    await orders.getByRole("button", { name: "Show everything" }).click();
    await expect(orders).toContainText("10 orders");
  });

  await test.step("the runs of the strategy, also those without a signal", async () => {
    await waitForNext(request, 5);
    await page.goto("/strategies");
    await page.getByRole("link", { name, exact: true }).click();
    const runs = pane(page, "Its runs");
    await expect(runs).toContainText("The check is complete.", { timeout: 30_000 });
    // Three runs with two signals each, and one with nothing to do.
    await expect(row(page, "Its runs", "BTCUSDT")).toHaveCount(7);
    await runs.getByRole("button", { name: "With a signal" }).click();
    await expect(row(page, "Its runs", "BTCUSDT")).toHaveCount(6);
    await expect(page).toHaveURL(/\?kind=signals$/);
    await expectToFit(page);
  });

  await test.step("Analytics has the result of each strategy", async () => {
    await page.goto("/analytics");
    await expect(row(page, "Profit by strategy", name)).toContainText(GAIN, { timeout: 30_000 });
    await expect(row(page, "Profit by strategy", "Longs")).toContainText(GAIN);
    await expect(row(page, "Profit by strategy", "Shorts")).toContainText(LOSS);
    await expect(page.getByRole("slider", { name: `${name} by day` })).toBeVisible();
  });

  await test.step("stopping and an emergency stop", async () => {
    await page.goto("/bot");
    await page.getByRole("button", { name: "Stop", exact: true }).click();
    await expect(status(page)).toContainText("Stopped");
    await start(page, request);
    await page.getByRole("button", { name: "Emergency stop" }).click();
    await expect(status(page)).toContainText("There are no new orders until you lift it.");
    await expect(page.getByRole("button", { name: "Start" })).toHaveCount(0);
    const lift = page.getByRole("button", { name: "Lift the emergency stop" });
    await lift.click();
    await page.getByLabel("Code from your authenticator app").fill(await code(request));
    await lift.click();
    await expect(status(page)).toContainText("Stopped");
    await expect(row(page, "What happened", "Emergency stop").first()).toBeVisible();
  });

  await test.step("switching a pair off, and deleting the strategy", async () => {
    await page.goto("/strategies");
    const pair = page.getByRole("switch", { name: `${name} trades BTCUSDT` });
    await pair.click();
    await expect(pair).not.toBeChecked();
    await page.getByRole("link", { name, exact: true }).click();
    await page.getByRole("button", { name: "Delete" }).click();
    await page.getByRole("button", { name: `Delete ${name}` }).click();
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Strategies");
    await expect(page.getByRole("link", { name, exact: true })).toHaveCount(0);
    await page.goto("/orders");
    await expect(pane(page, "Orders of the bot")).toContainText("10 orders");
    await expect(row(page, "Orders of the bot", name).first()).toBeVisible();
  });

  expect(problems).toEqual([]);
});
