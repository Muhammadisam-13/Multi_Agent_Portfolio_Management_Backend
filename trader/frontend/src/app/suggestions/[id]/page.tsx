import { Suspense } from "react";

import { PageHeader } from "@/components/app-shell";
import { SuggestionRoute } from "@/components/route-params";
import { LoadingState } from "@/components/state-views";

export const metadata = { title: "Suggestion · FaithfulTrader" };

export default function SuggestionPage() {
  return (
    <>
      <PageHeader title="Suggestion" />
      <Suspense fallback={<LoadingState label="Loading the suggestion…" />}>
        <SuggestionRoute />
      </Suspense>
    </>
  );
}
