// 📡 Signals → https://194-242-56-10.sslip.io/m/gh
import type { NextConfig } from "next";

// The browser only ever talks to this Next.js server. Requests to /api/* are
// proxied server-side to the FastAPI backend, so the auth cookie stays
// first-party (SameSite=Strict) and the backend URL is never exposed.
// Note: rewrites are resolved at build time, so BACKEND_INTERNAL_URL must be
// set when running `next build` (the Dockerfile passes it as a build arg).
const backend = process.env.BACKEND_INTERNAL_URL ?? "http://localhost:8000";

const nextConfig: NextConfig = {
  output: "standalone",
  poweredByHeader: false,
  reactStrictMode: true,
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${backend}/api/:path*` }];
  },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Frame-Options", value: "DENY" },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "no-referrer" },
        ],
      },
    ];
  },
};

export default nextConfig;
