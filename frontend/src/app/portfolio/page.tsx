import { PageHeader } from "@/components/app-shell";
import { PortfolioScreen } from "@/components/portfolio-screen";

export const metadata = { title: "Portfolio · FaithfulTrader" };

export default function PortfolioPage() {
  return (
    <>
      <PageHeader title="Paper portfolio and outcomes">
        <p>Pretend orders from accepted suggestions, and a look back at what the prices did after past suggestions.</p>
      </PageHeader>
      <PortfolioScreen />
    </>
  );
}
