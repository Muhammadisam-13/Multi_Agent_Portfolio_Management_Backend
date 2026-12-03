import Link from "next/link";
import { Suspense } from "react";

import { PageHeader } from "@/components/app-shell";
import { DebateRoute } from "@/components/route-params";
import { LoadingState } from "@/components/state-views";

export const metadata = { title: "Debate · FaithfulTrader" };

export default function DebatePage() {
  return (
    <>
      <PageHeader title="Debate">
        <Link href="/debates" className="text-sm text-primary hover:underline">
          All debates
        </Link>
      </PageHeader>
      <Suspense fallback={<LoadingState label="Loading the debate…" />}>
        <DebateRoute />
      </Suspense>
    </>
  );
}
