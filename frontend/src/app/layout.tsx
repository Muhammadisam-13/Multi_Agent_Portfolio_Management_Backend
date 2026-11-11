import type { Metadata } from "next";
import { Inter } from "next/font/google";

import { AiWarningGate } from "@/components/ai-warning";
import { ThemeProvider } from "@/components/theme";
import "./globals.css";

const inter = Inter({ variable: "--font-inter", subsets: ["latin"] });

export const metadata: Metadata = {
  title: "FaithfulTrader",
  description: "PSX portfolio suggestions with checked reasoning. Decision support and paper trading, not financial advice.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    // suppressHydrationWarning: next-themes sets the theme class on <html> before React hydrates
    <html lang="en" className={`${inter.variable} h-full antialiased`} suppressHydrationWarning>
      <body className="flex min-h-full flex-col">
        <ThemeProvider>
          {children}
          <AiWarningGate />
        </ThemeProvider>
      </body>
    </html>
  );
}
