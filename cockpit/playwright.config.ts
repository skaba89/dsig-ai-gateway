import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "e2e",
  timeout: 30_000,
  retries: 0,
  reporter: [["list"]],
  use: { baseURL: process.env.COCKPIT_URL ?? "http://127.0.0.1:18090", screenshot: "off" },
});
