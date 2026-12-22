import { defineConfig } from "vitest/config";

// These cover calculations and formatting. The pages are tested in a real browser, in e2e/.
export default defineConfig({
  test: { environment: "node", include: ["src/**/*.test.{ts,tsx}"] },
});
