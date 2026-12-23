import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir:"./tests", testMatch:/collab-real\.spec\.ts/, workers:1, timeout:180_000,
  outputDir:"results/collab-real", reporter:"list",
  use:{baseURL:"http://127.0.0.1:15174",viewport:{width:1380,height:900},actionTimeout:6000},
  webServer:{
    cwd:"../frontend",command:"node node_modules/vite/bin/vite.js --port 15174 --strictPort",
    url:"http://127.0.0.1:15174",reuseExistingServer:false,
    env:{VITE_API_TARGET:"http://127.0.0.1:18092"},
  },
});
