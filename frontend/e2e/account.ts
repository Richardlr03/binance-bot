import { type APIRequestContext, expect, type Page } from "@playwright/test";
import type { Status } from "../src/api/status";

/** Only exists in the in-memory test database, for as long as the browser tests run. */
export const account = {
  username: "browser-test",
  password: "only for browser tests",
  totpSecret: "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP", // pragma: allowlist secret
};

/** Does something that happens outside this app, which its test server plays. */
async function outside(request: APIRequestContext, what: string, data?: object) {
  const answer = await request.post(`http://127.0.0.1:8100/stand-in/${what}`, { data });
  expect(answer.ok()).toBe(true);
  return answer;
}

/** What the authenticator app shows. Always a new code, because each one works once. */
export async function code(request: APIRequestContext): Promise<string> {
  return (await outside(request, "code")).json();
}

type Account = Status["binance_account"];

/** What the setting BOT_BINANCE_ACCOUNT does. The app cannot be switched on any page. */
export async function setTo(request: APIRequestContext, account: Account) {
  await outside(request, "setting", { account });
}

export interface KeyOnBinance {
  api_key: string;
  secret: string | null;
}

/** What Binance's website does. With a public key, the new API key has no secret of its own. */
export async function createKeyOnBinance(
  request: APIRequestContext,
  account: Account,
  { publicKey = null as string | null, mayTrade = false } = {},
): Promise<KeyOnBinance> {
  const data = { account, public_key: publicKey, may_trade: mayTrade };
  return (await outside(request, "key", data)).json();
}

/** Pastes the API key into the settings page and connects. */
export async function enterKey(page: Page, request: APIRequestContext, apiKey: string) {
  const pane = page.getByRole("region", { name: "Binance connection" });
  await pane.getByLabel("API key").fill(apiKey);
  await pane.getByLabel("Code from your authenticator app").fill(await code(request));
  await pane.getByRole("button", { name: "Connect", exact: true }).click();
}

/** Until the next time that this many minutes are over, such as 12:05 or 12:10. */
export async function waitForNext(request: APIRequestContext, minutes: number) {
  await outside(request, "wait", { minutes });
}

/** `times` is 1.1 for a price that is 10% higher. */
export async function movePrice(request: APIRequestContext, symbol: string, times: string) {
  await outside(request, "price", { symbol, times });
}

export async function buyInDemoTrading(request: APIRequestContext) {
  await outside(request, "demo-trade");
}

export async function resetDemoTrading(request: APIRequestContext) {
  await outside(request, "demo-reset");
}

export async function signIn(page: Page, typedCode: string) {
  await page.getByLabel("Username").fill(account.username);
  await page.getByLabel("Password").fill(account.password);
  await page.getByLabel("Code from your authenticator app").fill(typedCode);
  await page.getByRole("button", { name: "Sign in" }).click();
}

export async function openMenuOnPhone(page: Page) {
  const button = page.getByRole("button", { name: "Menu", exact: true });
  if (await button.isVisible()) await button.click();
}

export function sidewaysOverflow(page: Page): Promise<number> {
  return page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
}
