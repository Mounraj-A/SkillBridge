import react from "@vitejs/plugin-react";
import { VitePWA } from "vite-plugin-pwa";
import { defineConfig } from "vitest/config";

import { buildWorkboxConfig, PWA_MANIFEST } from "./src/pwa/workboxConfig";

export default defineConfig({
  plugins: [
    react(),
    VitePWA({
      registerType: "prompt",
      injectRegister: null,
      manifest: PWA_MANIFEST,
      workbox: buildWorkboxConfig(),
      devOptions: {
        enabled: false,
      },
    }),
  ],
  server: {
    port: 5188,
    host: "0.0.0.0",
  },
  preview: {
    port: 4173,
    host: "0.0.0.0",
  },
  test: {
    globals: true,
    environment: "jsdom",
    setupFiles: "./src/test/setup.ts",
    css: true,
    exclude: ["node_modules", "dist", "tests/e2e/**"],
  },
});
