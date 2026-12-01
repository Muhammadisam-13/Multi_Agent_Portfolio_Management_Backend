import { PageHeader } from "@/components/app-shell";
import { EvidenceScreen } from "@/components/evidence-view";

export const metadata = { title: "Evidence · FaithfulTrader" };

export default function EvidencePage() {
  return (
    <>
      <PageHeader title="Evidence">
        <p>What the app may know about a stock on a given day. Nothing dated later is ever used.</p>
      </PageHeader>
      <EvidenceScreen />
    </>
  );
}
