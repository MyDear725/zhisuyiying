import { defineConfig } from "@playwright/test";

// 被测服务地址（run_e2e.sh 会启动一个使用临时数据库的后端）
const baseURL = process.env.E2E_BASE_URL ?? "http://127.0.0.1:8010";

export default defineConfig({
  testDir: "./tests",
  timeout: 180_000,
  workers: 1,
  fullyParallel: false,
  reporter: [["list"], ["json", { outputFile: "results/e2e-results.json" }]],
  outputDir: "results/artifacts",
  use: { baseURL, trace: "retain-on-failure", screenshot: "only-on-failure" },
  projects: [
    { name: "desktop", testMatch: /desktop\.spec\.ts/, use: { viewport: { width: 1366, height: 860 } } },
    {
      name: "mobile-390",
      testMatch: /mobile\.spec\.ts/,
      use: { viewport: { width: 390, height: 844 }, deviceScaleFactor: 3, isMobile: true, hasTouch: true },
    },
  ],
});
