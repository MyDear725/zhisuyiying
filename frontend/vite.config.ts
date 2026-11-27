import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// 开发模式下把 /api 代理到后端（默认 127.0.0.1:8000，可用 VITE_API_TARGET 覆盖）
export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: 5173,
    proxy: { "/api": process.env.VITE_API_TARGET ?? "http://127.0.0.1:8000" },
  },
  build: { outDir: "dist", sourcemap: false },
});
