import { PageHeader } from "@/components/app-shell";
import { HoldingsScreen } from "@/components/holdings-manager";

export const metadata = { title: "Holdings · FaithfulTrader" };

export default function HoldingsPage() {
  return (
    <>
      <PageHeader title="Your holdings">
        <p>The shares you already own, with the price you paid. Suggestions count them toward every limit.</p>
      </PageHeader>
      <HoldingsScreen />
    </>
  );
}
