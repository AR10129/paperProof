import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Dev server proxies the API so the browser stays same-origin, as in production (Caddy).
// `--mode demo` builds the page without a server (src/demo.ts); it can be served from any folder.
export default defineConfig(({ mode }) => ({
  plugins: [react()],
  base: mode === "demo" ? "./" : "/",
  publicDir: mode === "demo" ? "demo" : false,
  build: { outDir: mode === "demo" ? "dist-demo" : "dist" },
  server: { proxy: { "/v1": "http://localhost:8000", "/healthz": "http://localhost:8000" } },
}));
