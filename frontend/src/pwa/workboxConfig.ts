import type { VitePWAOptions } from "vite-plugin-pwa";

export const PWA_MANIFEST: VitePWAOptions["manifest"] = {
  id: "/",
  name: "SkillBridge Field Assessment",
  short_name: "SkillBridge",
  description: "Vocational assessment shell with encrypted local offline packages.",
  start_url: "/",
  scope: "/",
  display: "standalone",
  background_color: "#f8fafc",
  theme_color: "#0284c7",
  icons: [
    {
      src: "/icons/icon-192.png",
      sizes: "192x192",
      type: "image/png",
      purpose: "any",
    },
    {
      src: "/icons/icon-512.png",
      sizes: "512x512",
      type: "image/png",
      purpose: "any maskable",
    },
  ],
};

/**
 * Strict Workbox configuration enforcing P21 security boundaries:
 * - Precaches built static shell assets only.
 * - NEVER caches `/api/*` endpoints or presigned storage URLs.
 * - Never matches `/api/*` in navigation fallback.
 */
export function buildWorkboxConfig(): NonNullable<VitePWAOptions["workbox"]> {
  return {
    globPatterns: ["**/*.{js,css,html,svg,png,woff2,json}"],
    navigateFallback: "/index.html",
    navigateFallbackDenylist: [/^\/api\//, /^\/minio\//, /X-Amz-Signature=/i],
    cleanupOutdatedCaches: true,
    clientsClaim: false,
    skipWaiting: false,
    runtimeCaching: [
      {
        // Strictly NetworkOnly for all backend API routes (no tokens/worker data ever cached).
        urlPattern: ({ url }) => url.pathname.startsWith("/api"),
        handler: "NetworkOnly",
      },
      {
        // Strictly NetworkOnly for presigned MinIO/S3 URLs & media buckets.
        urlPattern: ({ url }) =>
          url.searchParams.has("X-Amz-Signature") ||
          url.searchParams.has("X-Amz-Credential") ||
          url.port === "9000" ||
          url.pathname.startsWith("/minio/"),
        handler: "NetworkOnly",
      },
      {
        // CacheFirst ONLY for content-hashed static frontend bundle assets.
        urlPattern: ({ url, sameOrigin }) =>
          sameOrigin && url.pathname.startsWith("/assets/"),
        handler: "CacheFirst",
        options: {
          cacheName: "sb-static-assets-v1",
          expiration: {
            maxEntries: 60,
            maxAgeSeconds: 30 * 24 * 60 * 60,
          },
        },
      },
    ],
  };
}
