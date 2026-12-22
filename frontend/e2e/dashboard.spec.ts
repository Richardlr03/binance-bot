// The filled Dashboard, using the example figures of the design preview.
import { expect, type Page, test } from "@playwright/test";

test.beforeEach(async ({ page }) => {
  await page.goto("/design-preview.html");
  await expect(page.getByRole("slider")).toBeVisible();
});

/** Reads the figures of the statement in whole cents, so that adding them is exact. */
async function statement(page: Page) {
  const pane = page.getByRole("region", { name: "How it adds up" });
  const cents = async (name: string) => {
    const row = pane.locator("div", { has: page.getByText(name, { exact: true }) }).last();
    const text = await row.getByRole("definition").innerText();
    return Number(text.replace("\u2212", "-").replace(/[+,.]/g, ""));
  };
  return {
    parts:
      (await cents("Net invested")) +
      (await cents("Realised P&L")) +
      (await cents("Unrealised P&L")) +
      (await cents("Rewards")),
    total: await cents("Portfolio value"),
  };
}

test("the statement adds up on every day the chart can show", async ({ page }) => {
  const slider = page.getByRole("slider");
  await slider.focus();
  const seen = new Set<number>();
  for (const key of [
    "End",
    ...Array(12).fill("PageDown"),
    ...Array(9).fill("ArrowRight"),
    "Home",
  ]) {
    await page.keyboard.press(key);
    const { parts, total } = await statement(page);
    expect(parts).toBe(total);
    seen.add(total);
  }
  expect(seen.size).toBeGreaterThan(20);

  await page.keyboard.press("Escape");
  await expect(page.getByText("Portfolio value", { exact: true }).first()).toBeVisible();
});

test("pointing at the chart shows that day, and leaving it shows today", async ({
  page,
  isMobile,
}) => {
  test.skip(isMobile, "There is no pointer to hover with on a phone");
  const box = await page.getByRole("slider").boundingBox();
  if (!box) throw new Error("The chart is not on the page");
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await expect(page.getByText(/^Portfolio value on \d+ \w+ 2026$/)).toBeVisible();
  await page.mouse.move(5, 5);
  await expect(page.getByText(/^Portfolio value on/)).toHaveCount(0);
});

test("the table shows the same days as the chart", async ({ page }) => {
  await page.getByRole("button", { name: "One week" }).click();
  await page.getByRole("button", { name: "Show as a table" }).click();
  const rows = page.getByRole("region", { name: "Portfolio value by day" }).getByRole("row");
  await expect(rows).toHaveCount(1 + 8);
  await expect(rows.nth(1)).toContainText("22 Dec 2026");
  await expect(rows.last()).toContainText("15 Dec 2026");
});

test("the table never cuts off a figure", async ({ page }) => {
  await page.getByRole("button", { name: "Show as a table" }).click();
  const table = page.getByRole("region", { name: "Portfolio value by day" });
  for (const width of [320, 360, 412, 700, 1440]) {
    await page.setViewportSize({ width, height: 800 });
    const hidden = await table.evaluate((element) => element.scrollWidth - element.clientWidth);
    expect(hidden, `at ${width} pixels wide`).toBe(0);
  }
});

test("fits narrow screens without scrolling sideways", async ({ page }) => {
  for (const width of [320, 360, 768, 1024, 1280, 1920]) {
    await page.setViewportSize({ width, height: 800 });
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth,
    );
    expect(overflow, `at ${width} pixels wide`).toBe(0);
  }
});
