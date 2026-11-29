/// <reference types="vitest" />
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Built into ../tmi/web/dist and served by FastAPI; relative base so it works under any mount path.
export default defineConfig({
  base: "./",
  plugins: [react()],
  build: {
    outDir: "../tmi/web/dist",
    emptyOutDir: true,
    assetsInlineLimit: 0,
    sourcemap: false,
    chunkSizeWarningLimit: 900,
  },
  server: {
    // Dev: proxy API calls to a running TMI Studio (cookie must already be set on 127.0.0.1).
    proxy: { "/api": "http://127.0.0.1:8765", "/media": "http://127.0.0.1:8765", "/ws": { target: "ws://127.0.0.1:8765", ws: true } },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    css: false,
  },
});
