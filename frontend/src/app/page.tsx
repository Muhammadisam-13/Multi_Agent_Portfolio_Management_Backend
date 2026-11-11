import { AiWarningBanner } from "@/components/ai-warning";
import { HealthCard } from "@/components/health-card";
import { ThemeToggle } from "@/components/theme";
import { Badge } from "@/components/ui/badge";

export default function Home() {
  return (
    <>
      <header className="border-b">
        <div className="mx-auto flex h-16 max-w-5xl items-center justify-between px-6">
          <div className="flex items-center gap-3">
            <span className="text-lg font-semibold tracking-tight">FaithfulTrader</span>
            <Badge variant="secondary">PSX · paper trading</Badge>
          </div>
          <ThemeToggle />
        </div>
      </header>

      <main className="mx-auto flex w-full max-w-5xl flex-1 flex-col gap-10 px-6 py-10">
        <AiWarningBanner />

        <section className="space-y-3">
          <h1 className="text-3xl font-semibold tracking-tight">Stock suggestions you can check</h1>
          <p className="max-w-2xl text-muted-foreground">
            FaithfulTrader suggests Pakistan Stock Exchange portfolios sized to your money. Every pick comes with a
            bull, bear and judge debate over dated, sourced evidence, and scores for how faithful that reasoning is.
            Returns are shown as averages with a range: some picks will lose.
          </p>
        </section>

        <HealthCard />
      </main>

      <footer className="border-t">
        <div className="mx-auto max-w-5xl px-6 py-6 text-xs text-muted-foreground">
          Decision support and paper trading, not financial advice. No profit is guaranteed.
        </div>
      </footer>
    </>
  );
}
