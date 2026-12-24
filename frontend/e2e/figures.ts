// What the tests need to read figures on a page, and to see that a page fits.
import { expect, type Locator, type Page } from "@playwright/test";
import { sidewaysOverflow } from "./account";

/** The lines of a sum in whole cents, so that adding them is exact. The last line is the total. */
export async function readSum(pane: Locator) {
  const lines = pane.locator("dl").first();
  await expect(lines).toBeVisible();
  const amounts = await lines.locator("dd").allInnerTexts();
  const cents = amounts.map((text) => {
    const amount = text.replace("\u2212", "-");
    expect(amount).toMatch(/^[+-]?[\d,]+\.\d\d$/);
    return Number(amount.replace(/[+,.]/g, ""));
  });
  const total = cents.pop();
  if (total === undefined) throw new Error("There is no sum in this pane");
  return { parts: cents.reduce((sum, part) => sum + part, 0), total };
}

/** From the smallest phone to a large screen. Charts need a moment to follow. */
export async function expectToFit(page: Page) {
  const size = page.viewportSize();
  for (const width of [320, 360, 412, 768, 1024, 1280, 1920]) {
    await page.setViewportSize({ width, height: 900 });
    await expect
      .poll(() => sidewaysOverflow(page), { message: `${page.url()} at ${width} pixels wide` })
      .toBe(0);
  }
  if (size) await page.setViewportSize(size);
}
