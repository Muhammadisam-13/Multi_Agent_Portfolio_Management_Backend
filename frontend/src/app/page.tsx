import Link from "next/link";

import { PageHeader } from "@/components/app-shell";
import { AiWarningBanner } from "@/components/ai-warning";
import { HealthCard } from "@/components/health-card";
import { SnapshotCard } from "@/components/snapshot-card";
import { buttonVariants } from "@/components/ui/button";
import { cn } from "cn";

export default function Home() {
  return (
    <>
      <AiWarningBanner />

      <PageHeader title="Stock suggestions you can check">
        <p>
          FaithfulTrader suggests Pakistan Stock Exchange portfolios sized to your money. Every pick comes with a bull, bear and judge debate over dated,
          sourced evidence, and scores for how faithful that reasoning is. Returns are shown as averages with a range: some picks will lose.
        </p>
      </PageHeader>

      <div className="flex flex-wrap gap-2">
        <Link href="/profile" className={cn(buttonVariants({ variant: "outline" }))}>
          1. Set up your profile
        </Link>
        <Link href="/holdings" className={cn(buttonVariants({ variant: "outline" }))}>
          2. Add what you hold
        </Link>
        <Link href="/suggestions" className={cn(buttonVariants())}>
          3. Get suggestions
        </Link>
      </div>

      <div className="grid gap-6 md:grid-cols-2">
        <HealthCard />
        <SnapshotCard />
      </div>
    </>
  );
}
