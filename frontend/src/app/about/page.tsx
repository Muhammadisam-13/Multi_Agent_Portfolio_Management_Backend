import { ExternalLink } from "lucide-react";

import { PageHeader } from "@/components/app-shell";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

export const metadata = { title: "About · FaithfulTrader" };

const ISAM_REPO_URL = "https://github.com/Muhammadisam-13/Multi_Agent_Portfolio_Management_Backend";

export default function AboutPage() {
  return (
    <>
      <PageHeader title="About FaithfulTrader">
        <p>
          FaithfulTrader suggests Pakistan Stock Exchange portfolios (stocks only) from bull, bear and judge debates whose reasoning is checked for faithfulness. It is
          decision support and paper trading, not financial advice.
        </p>
      </PageHeader>

      <Card>
        <CardHeader>
          <CardTitle>Credit</CardTitle>
          <CardDescription>Code we built on</CardDescription>
        </CardHeader>
        <CardContent className="space-y-3 text-sm">
          <p>
            Part of the backend is adapted from Isam&apos;s repository,{" "}
            <a href={ISAM_REPO_URL} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 font-medium text-primary hover:underline">
              Multi_Agent_Portfolio_Management_Backend <ExternalLink className="size-3" aria-hidden />
            </a>
            . Thank you, Isam. The adapted pieces are the polite page fetcher and its cache, the price and ticker loaders, the snapshot writer, the retrieval and
            evidence-bundle code, the PSX announcement and results readers, and the Ollama client with its self-test. Each copied file keeps a header naming its source
            file, and its tests were copied with it.
          </p>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>How to read the numbers</CardTitle>
        </CardHeader>
        <CardContent className="space-y-2 text-sm">
          <ul className="list-disc space-y-1.5 pl-5 text-muted-foreground">
            <li>Every number is dated and has a source. A suggestion for an as-of date only uses data dated on or before it.</li>
            <li>Past ranges (10th to 90th percentile of close-to-close moves) are before fees. Averages that follow a target or a path walk are after fees and come with their own range. Some picks will lose. Past ranges are not promises.</li>
            <li>The faithfulness scores say whether an argument can be checked against its evidence. They do not say it is right.</li>
            <li>Fees, lot size and tick size are defaults that have not been confirmed with a broker. Capital-gains tax is not modelled.</li>
            <li>Also our own defaults, not yet confirmed: the risk questionnaire, its cut-offs and the settings of each risk level; the confidence a debate needs before a buy or a sell; the cap on a position as a share of a stock&apos;s daily traded value; the faithfulness thresholds that trigger a retry or a hold; and the daily price-limit schedule.</li>
            <li>Dawn items show the headline, a link and a short extract, and name Dawn as the source.</li>
            <li>Prices come from PSX data pages; market series from public sources. Nothing private or inside information is used.</li>
          </ul>
        </CardContent>
      </Card>
    </>
  );
}
