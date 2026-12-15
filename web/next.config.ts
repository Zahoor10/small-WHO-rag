import type { NextConfig } from "next";

/**
 * In development the page and the API are two processes, so /api/* is proxied to
 * the FastAPI service. In production vercel.json routes /api/* to the api
 * service instead; this rewrite only exists for `npm run dev`.
 */
const nextConfig: NextConfig = {
  async rewrites() {
    if (process.env.NODE_ENV === "production") return [];
    const target = process.env.API_ORIGIN ?? "http://127.0.0.1:8000";
    return [{ source: "/api/:path*", destination: `${target}/api/:path*` }];
  },
};

export default nextConfig;
