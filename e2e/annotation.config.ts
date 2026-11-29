import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./tests", testMatch: /annotation\.spec\.ts/, timeout: 120_000, workers: 1,
  outputDir: "results/annotation", reporter: "list",
  use: { baseURL: process.env.E2E_BASE_URL ?? "http://127.0.0.1:8003", channel: "msedge", screenshot: "only-on-failure" },
});
