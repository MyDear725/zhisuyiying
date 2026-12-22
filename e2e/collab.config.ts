import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./tests", testMatch: /collab\.spec\.ts/, workers: 1, timeout: 45_000,
  outputDir: "results/collab", reporter: "list",
  use: { baseURL: "http://127.0.0.1:15173", viewport: { width: 1380, height: 900 }, screenshot: "only-on-failure", actionTimeout: 5000 },
  webServer: {
    cwd: "../frontend",
    command: "node node_modules/vite/bin/vite.js --mode collab-mock --port 15173 --strictPort",
    url: "http://127.0.0.1:15173",
    env: { VITE_COLLAB_TARGET: "http://127.0.0.1:18091" },
    reuseExistingServer: false,
  },
});
