import type { NextConfig } from "next";
import path from "node:path";

// Several agents run `next dev` / `next build` from this folder at once. Each one sets
// NEXT_DIST_DIR=.next-<name> so their build output and dev lockfiles never collide.
const distDir = process.env.NEXT_DIST_DIR || ".next";

// Scripts run from web/, so cwd is the app root. Pinning the root stops Next from
// guessing a workspace root from lockfiles higher up the disk.
const appRoot = path.resolve(process.cwd());

const nextConfig: NextConfig = {
  distDir,
  turbopack: { root: appRoot },
  outputFileTracingRoot: appRoot,
  poweredByHeader: false,
  async redirects() {
    return [{ source: "/", destination: "/desk", permanent: false }];
  },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Content-Security-Policy", value: "frame-ancestors 'none'; base-uri 'self'; object-src 'none'" },
          { key: "Strict-Transport-Security", value: "max-age=31536000" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
          { key: "Permissions-Policy", value: "geolocation=(), microphone=(), camera=()" },
        ],
      },
    ];
  },
};

export default nextConfig;
