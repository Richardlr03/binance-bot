// The trading bot, from the first limits to the emergency stop. The engine is the real one, and the
// strategy is the order check that comes with the app. Only Binance is a stand-in.
import { type APIRequestContext, expect, type Page, test } from "@playwright/test";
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

const pane = (page: Page, name: string) => page.getByRole("region", { name, exact: true });

// Tables turn into lists on a phone, and the other one is hidden then.
const row = (page: Page, name: string, text: string | RegExp) =>
  pane(page, name).locator("tr, li").filter({ hasText: text, visible: true });

const status = (page: Page) => page.getByRole("status");

const LIMITS = {
  // Of 4,049.05 USDT, this is less than the smallest order that Binance accepts.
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
  await expect(pane(page, "The signal")).toBeVisible();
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
    await form.getByLabel("How many times").fill("0");
    await form.getByLabel("Distance in percent").fill("4");
    await form.getByLabel("Pairs", { exact: true }).fill("btc");
    await form.getByRole("button", { name: "Add", exact: true }).click();
    await expect(form.getByRole("list", { name: "Chosen pairs" })).toHaveText("BTCUSDT");
    await form.getByLabel("Budget in USDT, if you want one").fill("200");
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
    await expect(row(page, "Last signals", "Not allowed by your limits")).toContainText(
      "Too small for Binance",
      { timeout: 30_000 },
    );
    await openRun(page, "Last signals", "Not allowed by your limits");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Buy BTCUSDT");
    await expect(pane(page, "The signal")).toContainText("Buy. The first half of the check");
    await expect(pane(page, "The checks")).toContainText(/2 of \d+ checks did not pass\./);
    await expect(row(page, "The checks", "Binance's smallest order")).toContainText("No");
    await expect(row(page, "The checks", "Large enough for its stop-loss")).toContainText("No");
    await expect(pane(page, "The order")).toHaveCount(0);
    await expectToFit(page);
  });

  await test.step("a looser limit needs the code", async () => {
    await page.goto("/risk");
    const limits = pane(page, "Your limits");
    await limits.getByLabel("Allocation per trade, %").fill("50");
    await limits.getByRole("button", { name: "Save" }).click();
    const codeField = limits.getByLabel("Code from your authenticator app");
    await expect(codeField).toBeVisible();
    await codeField.fill(await code(request));
    await limits.getByRole("button", { name: "Save" }).click();
    await expect(limits.getByRole("status")).toHaveText("Saved.");
    await expect(limits).toContainText("2,024.53 USDT at the moment");
  });

  await test.step("the next run buys, and the buy gets its stop-loss and take-profit", async () => {
    await waitForNext(request, 5);
    await page.goto("/positions");
    const buys = pane(page, "Bought by your strategies");
    await expect(buys).toContainText(/1 buy for 1\d\d\.\d\d USDT, now worth 1\d\d\.\d\d USDT/, {
      timeout: 30_000,
    });
    await expect(row(page, "Bought by your strategies", "BTCUSDT")).toContainText(name);
    await expectToFit(page);
    await openRun(page, "Bought by your strategies", "BTCUSDT");
    await expect(pane(page, "Filled")).toContainText(
      /Bought 0\.00\d+ BTC for 1\d\d\.\d\d USDT\. It is still open\./,
    );
    await expect(pane(page, "The checks")).toContainText(/All \d+ checks passed\./);
    await expect(row(page, "The checks", "This one decided the size.")).toContainText(
      "Budget of the strategy",
    );
    const others = pane(page, "Its other orders");
    await expect(others).toContainText("Stop-loss. Waiting on Binance.");
    await expect(others).toContainText("Take-profit. Waiting on Binance.");
    await others.getByText("Stop-loss").first().click();
    await expect(others).toContainText("Sells when the price falls to");
    await expectToFit(page);
  });

  await test.step("every page follows the price by itself", async () => {
    const pages = [
      ["/positions", "Bought by your strategies", /now worth ([\d,.]+) USDT/],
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
      new RegExp(`${name}1\\d\\d\\.\\d\\d of 200\\.00`),
    );
    await expect(pane(page, "In use")).toContainText("Coins held at once1 of 3");
    await expect(pane(page, "Today, since 00:00 UTC")).toContainText("Largest loss today");
  });

  await test.step("the run after that sells it again, for more", async () => {
    await movePrice(request, "BTCUSDT", "1.02");
    await waitForNext(request, 5);
    await page.goto("/bot");
    await expect(row(page, "Last trades", "Sale BTCUSDT")).toContainText(/\+[1-9]\.\d\d/, {
      timeout: 30_000,
    });
    await expect(row(page, "Last trades", "Buy BTCUSDT")).toHaveCount(1);
    await expect(row(page, "Strategies", name)).toContainText(/\+[1-9]\.\d\d/);
    await expectToFit(page);
    await openRun(page, "Last trades", "Sale BTCUSDT");
    await expect(pane(page, "The buys that it closed").getByRole("link")).toHaveCount(1);
    await page.goto("/positions");
    await expect(pane(page, "Bought by your strategies")).toContainText(
      "The bot holds nothing at the moment.",
    );
  });

  await test.step("every order is in the history, and the address keeps the filter", async () => {
    await page.goto("/orders");
    const orders = pane(page, "Orders of the bot");
    await expect(orders).toContainText("5 orders");
    await page.getByRole("combobox", { name: "Outcome" }).selectOption("Rejected");
    await expect(orders).toContainText("1 order matches");
    await expect(row(page, "Orders of the bot", "Too small for Binance")).toHaveCount(1);
    await page.getByRole("combobox", { name: "Outcome" }).selectOption("Any");
    await page.getByRole("combobox", { name: "Kind" }).selectOption("Stop-loss");
    await expect(row(page, "Orders of the bot", "Stop-loss BTCUSDT")).toContainText("Cancelled");
    await expect(page).toHaveURL(/\?kind=stop-loss$/);
    await page.reload();
    await expect(orders).toContainText("1 order matches");
    await expectToFit(page);
    await orders.getByRole("button", { name: "Show everything" }).click();
    await expect(orders).toContainText("5 orders");
  });

  await test.step("the runs of the strategy, also those without a signal", async () => {
    await waitForNext(request, 5);
    await page.goto("/strategies");
    await page.getByRole("link", { name, exact: true }).click();
    const runs = pane(page, "Its runs");
    await expect(runs).toContainText("The check is complete.", { timeout: 30_000 });
    await expect(row(page, "Its runs", "BTCUSDT")).toHaveCount(4);
    await runs.getByRole("button", { name: "Buy and sell" }).click();
    await expect(row(page, "Its runs", "BTCUSDT")).toHaveCount(3);
    await expect(page).toHaveURL(/\?kind=signals$/);
    await expectToFit(page);
  });

  await test.step("Analytics has the result of each strategy", async () => {
    await page.goto("/analytics");
    await expect(row(page, "Profit by strategy", name)).toContainText(/\+[1-9]\.\d\d/, {
      timeout: 30_000,
    });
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
    await expect(pane(page, "Orders of the bot")).toContainText("5 orders");
    await expect(row(page, "Orders of the bot", name).first()).toBeVisible();
  });

  expect(problems).toEqual([]);
});
