import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { isAway, watchForUse } from "./presence";

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

it("notices that nobody uses the page, and that someone is back", () => {
  const page = new EventTarget();
  watchForUse(page);
  page.dispatchEvent(new Event("keydown"));
  vi.advanceTimersByTime(5 * 60_000);
  expect(isAway()).toBe(false);
  vi.advanceTimersByTime(1);
  expect(isAway()).toBe(true);
  page.dispatchEvent(new Event("pointermove"));
  expect(isAway()).toBe(false);
});
