import { PageHeader } from "@/components/app-shell";
import { DebatesList } from "@/components/debate-view";

export const metadata = { title: "Debates · FaithfulTrader" };

export default function DebatesPage() {
  return (
    <>
      <PageHeader title="Debates">
        <p>Stored bull, bear and judge debates, each with its faithfulness scores.</p>
      </PageHeader>
      <DebatesList />
    </>
  );
}
