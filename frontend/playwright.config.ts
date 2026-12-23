import { defineConfig, devices } from "@playwright/test";
import { account } from "./e2e/account";

// Uses the Chrome that is already installed, so nothing large has to be downloaded.
const chrome = { channel: "chrome" };

export default defineConfig({
  testDir: "e2e",
  outputDir: "test-results",
  // The tests share one account, and each sign-in needs a code that was not used before.
  workers: 1,
  reporter: "list",
  use: {
    baseURL: "http://localhost:4173",
    screenshot: "only-on-failure",
    // Otherwise a test that cannot go on waits until its whole time is over.
    actionTimeout: 15_000,
  },
  projects: [
    { name: "desktop", use: { ...chrome, viewport: { width: 1440, height: 900 } } },
    { name: "phone", use: { ...devices["Pixel 7"], ...chrome } },
  ],
  webServer: [
    {
      command: "uv run python e2e/server.py",
      url: "http://localhost:8100/api/health",
      env: {
        E2E_USERNAME: account.username,
        E2E_PASSWORD: account.password,
        E2E_TOTP_SECRET: account.totpSecret,
      },
    },
    {
      command: "pnpm exec vite build --mode e2e && pnpm exec vite preview --mode e2e",
      url: "http://localhost:4173",
      env: { API_ADDRESS: "http://127.0.0.1:8100" },
    },
  ],
});
