import { PageHeader } from "@/components/app-shell";
import { SuggestionsScreen } from "@/components/suggestions-screen";

export const metadata = { title: "Suggestions · FaithfulTrader" };

export default function SuggestionsPage() {
  return (
    <>
      <PageHeader title="Suggestions">
        <p>Buy, sell, hold or no action for each stock, sized in PKR and shares, with a stop, a target and the range of what happened in similar past windows.</p>
      </PageHeader>
      <SuggestionsScreen />
    </>
  );
}
