import type { NextConfig } from "next";

import { assertPublicEnvIsSafe } from "./lib/env-guard";

// Refuse to build or serve if a secret key was put in a NEXT_PUBLIC_* variable: those are
// inlined into the browser bundle.
assertPublicEnvIsSafe(process.env);

// Docker on Windows: the bind mount delivers no file-change events, so the dev server polls.
// Set only in compose (NEXT_WATCH_POLL_MS); a host `npm run dev` uses native events.
const pollMs = Number(process.env.NEXT_WATCH_POLL_MS || 0);

const config: NextConfig = {
  reactStrictMode: true,
  agentRules: false,
  experimental: { agentUpgrade: false },
  ...(pollMs > 0 ? { watchOptions: { pollIntervalMs: pollMs } } : {}),
  poweredByHeader: false,
  images: { unoptimized: true },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
          // framing only; a full CSP would need nonces for Next's inline scripts
          { key: "Content-Security-Policy", value: "frame-ancestors 'none'" },
          { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
        ],
      },
    ];
  },
};

export default config;
