import type { NextConfig } from "next";

// Baked into .next/routes-manifest.json at build time (the Dockerfile takes it as a build argument).
const API_INTERNAL_URL = process.env.API_INTERNAL_URL ?? "http://localhost:8000";
const isProd = process.env.NODE_ENV === "production";

// The Content-Security-Policy is set per request with a fresh script nonce in src/proxy.ts.
const securityHeaders = [
  { key: "X-Frame-Options", value: "DENY" },
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
  // Browsers honour HSTS only over HTTPS, so sending it from a production build served on http://localhost is inert.
  ...(isProd ? [{ key: "Strict-Transport-Security", value: "max-age=63072000; includeSubDomains" }] : []),
];

const nextConfig: NextConfig = {
  // Keeps `next dev` from writing its notes for AI tools (AGENTS.md) into this folder.
  agentRules: false,
  experimental: { agentUpgrade: false },
  output: "standalone",
  reactStrictMode: true,
  poweredByHeader: false,
  async rewrites() {
    // Same-origin API access: the browser only ever talks to this Next.js origin.
    return [{ source: "/api/v1/:path*", destination: `${API_INTERNAL_URL}/api/v1/:path*` }];
  },
  async headers() {
    return [{ source: "/:path*", headers: securityHeaders }];
  },
};

export default nextConfig;
