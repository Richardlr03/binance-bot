import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { watchForUse } from "../lib/presence";
import { request } from "./client";

const server = vi.fn<typeof fetch>();

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal("fetch", server);
  vi.stubGlobal("document", { cookie: "other=1; __Host-csrf=abc" });
  server.mockImplementation(async () => Response.json({ fine: true }));
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

async function headersOf(method: "GET" | "POST"): Promise<Headers> {
  await request(method, "/api/anything");
  return new Headers(server.mock.lastCall?.[1]?.headers);
}

it("says when nobody uses the page, so that this does not keep you signed in", async () => {
  const page = new EventTarget();
  watchForUse(page);
  page.dispatchEvent(new Event("keydown"));
  expect((await headersOf("GET")).has("X-Away")).toBe(false);
  vi.advanceTimersByTime(60 * 60_000);
  expect((await headersOf("GET")).get("X-Away")).toBe("1");
});

it("proves with every change that it comes from this page", async () => {
  expect((await headersOf("POST")).get("X-CSRF-Token")).toBe("abc");
  expect((await headersOf("GET")).has("X-CSRF-Token")).toBe(false);
});

it("says what went wrong", async () => {
  server.mockImplementation(async () => Response.json({ detail: "Wrong code." }, { status: 403 }));
  await expect(request("GET", "/api/anything")).rejects.toThrow("Wrong code.");
  server.mockImplementation(async () => new Response("<html>", { status: 502 }));
  await expect(request("GET", "/api/anything")).rejects.toThrow("Cannot reach the app's server.");
  server.mockRejectedValue(new TypeError("Failed to fetch"));
  await expect(request("GET", "/api/anything")).rejects.toThrow("Cannot reach the app's server.");
});
