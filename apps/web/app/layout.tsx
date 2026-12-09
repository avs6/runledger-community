import type { Metadata } from "next";
import localFont from "next/font/local";
import "./globals.css";

// Self-hosted (npm @fontsource-variable/*, latin subset, variable weight): the build
// never fetches Google Fonts, so offline and CI image builds can't fail on it.
const instrumentSans = localFont({
  src: "../node_modules/@fontsource-variable/instrument-sans/files/instrument-sans-latin-wght-normal.woff2",
  variable: "--font-sans",
  display: "swap",
  weight: "400 700",
});

const sora = localFont({
  src: "../node_modules/@fontsource-variable/sora/files/sora-latin-wght-normal.woff2",
  variable: "--font-display",
  display: "swap",
  weight: "100 800",
});

const jetbrainsMono = localFont({
  src: "../node_modules/@fontsource-variable/jetbrains-mono/files/jetbrains-mono-latin-wght-normal.woff2",
  variable: "--font-jetbrains-mono",
  display: "swap",
  weight: "100 800",
});

export const metadata: Metadata = {
  title: "RunLedger",
  description: "AI usage, cost, routing, and governance in one control plane.",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en" suppressHydrationWarning>
      <body className={`${instrumentSans.variable} ${sora.variable} ${jetbrainsMono.variable}`}>{children}</body>
    </html>
  );
}
