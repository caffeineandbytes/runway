import path from "node:path";

import { defineConfig, devices } from "@playwright/test";

const ORIGIN = "http://localhost:8001";

// Run through make e2e, which builds the UI, sets up runway_test, and points DATABASE_URL at it.
export default defineConfig({
  testDir: "e2e",
  forbidOnly: Boolean(process.env.CI),
  retries: 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: { baseURL: ORIGIN, trace: "off" },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  // The API serves the built UI, so the tests see the headers a real browser would.
  webServer: {
    command: "uv run --locked uvicorn finance.api.app:create_app --factory --port 8001",
    cwd: path.resolve(import.meta.dirname, "../backend"),
    env: { APP_ORIGIN: ORIGIN, UI_DIR: path.resolve(import.meta.dirname, "dist") },
    url: `${ORIGIN}/api/health`,
    // Another server might be using the development database.
    reuseExistingServer: false,
  },
});
