import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  output: "standalone",
  // Las llamadas /api/* se reenvían al backend FastAPI (evita CORS y oculta la URL interna).
  async rewrites() {
    const backend = process.env.BACKEND_URL || "http://localhost:8000";
    return [{ source: "/api/:path*", destination: `${backend}/api/:path*` }];
  },
};

export default nextConfig;
