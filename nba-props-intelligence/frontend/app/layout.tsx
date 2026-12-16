import type { Metadata, Viewport } from "next";
import "./globals.css";
import { Nav } from "@/components/Nav";
import { SW } from "@/components/SW";
import { Disclaimer } from "@/components/ui";

export const metadata: Metadata = {
  title: "NBA Props Intelligence",
  description: "Predicciones estadísticas individuales de la NBA basadas en datos reales, sin cuotas de apuestas.",
  manifest: "/manifest.webmanifest",
  appleWebApp: { capable: true, title: "NBA Props", statusBarStyle: "black-translucent" },
  icons: { icon: "/icon.svg", apple: "/icon-192.png" },
};

export const viewport: Viewport = { themeColor: "#0b0d12", width: "device-width", initialScale: 1 };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="es">
      <body className="min-h-screen antialiased">
        <Nav />
        <main className="mx-auto max-w-7xl px-4 py-6">
          {children}
          <Disclaimer />
        </main>
        <SW />
      </body>
    </html>
  );
}
