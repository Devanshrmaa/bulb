import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Bulb — Movie Mode",
  description: "Fire Havells DigiTap + Wipro Next scenes via IFTTT Webhooks.",
};

export default function RootLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
