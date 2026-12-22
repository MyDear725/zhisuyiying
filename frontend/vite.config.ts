import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The normal application uses one authenticated origin. Fixtures are explicitly isolated.
function collabProxy(mode:string) {
  const target=mode==="collab-mock" ? process.env.VITE_COLLAB_TARGET ?? "http://127.0.0.1:8091"
    : mode==="collab-fixture" ? "http://127.0.0.1:8092" : process.env.COLLAB_API_TARGET;
  return target ? {"/api/collab/v1":target} : {};
}
export default defineConfig(({ mode }) => ({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: 5173,
    proxy: {
      ...collabProxy(mode),
      "/api": process.env.VITE_API_TARGET ?? "http://127.0.0.1:8078",
    },
  },
  build: { outDir: "dist", sourcemap: false },
}));
