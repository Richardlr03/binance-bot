import { expect, it } from "vitest";
import { describeBrowser } from "./browsers";

const CHROME = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko)";

it.each([
  [`${CHROME} Chrome/148.0.0.0 Safari/537.36`, "Chrome on Windows"],
  [`${CHROME} Chrome/148.0.0.0 Safari/537.36 Edg/148.0.0.0`, "Edge on Windows"],
  ["Mozilla/5.0 (Windows NT 10.0; rv:150.0) Gecko/20100101 Firefox/150.0", "Firefox on Windows"],
  [
    "Mozilla/5.0 (iPhone; CPU iPhone OS 26_0 like Mac OS X) AppleWebKit/605.1.15 Version/26.0 Mobile/15E148 Safari/604.1",
    "Safari on iPhone",
  ],
  [
    "Mozilla/5.0 (Linux; Android 16; Pixel 9) AppleWebKit/537.36 Chrome/148.0.0.0 Mobile Safari/537.36",
    "Chrome on Android",
  ],
  ["curl/8.17.0", "Unknown browser"],
  ["", "Unknown browser"],
  [null, "Unknown browser"],
])("reads %s", (userAgent, description) => {
  expect(describeBrowser(userAgent)).toBe(description);
});
