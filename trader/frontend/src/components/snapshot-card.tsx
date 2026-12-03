"use client";

import { RefreshCw } from "lucide-react";

import { AsyncView } from "@/components/state-views";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { API_BASE_URL, getHealth, getMarketContext } from "@/lib/api";
import { useAsync } from "@/lib/use-async";

/** The stored data the whole app reads: its name, the newest date in it, and how old each market series is. */
export function SnapshotCard() {
  const [health, reloadHealth] = useAsync(() => getHealth(), []);
  const [series, reloadSeries] = useAsync(getMarketContext, []);
  const reload = () => {
    reloadHealth();
    reloadSeries();
  };
  return (
    <Card className="w-full">
      <CardHeader>
        <CardTitle>Data snapshot</CardTitle>
        <CardDescription>Source: {API_BASE_URL}/health (name, newest date) and {API_BASE_URL}/market/context (series ages). Suggestions only use data on or before their as-of date.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4 text-sm">
        <AsyncView state={health} onRetry={reload} loadingLabel="Reading the snapshot…" errorTitle="The snapshot could not be read">
          {(h) => (
            <>
              <dl className="divide-y">
                <div className="flex items-baseline justify-between gap-4 py-1.5">
                  <dt className="text-muted-foreground">Snapshot</dt>
                  <dd className="text-right font-medium">{h.snapshot_name ?? "none found"}</dd>
                </div>
                <div className="flex items-baseline justify-between gap-4 py-1.5">
                  <dt className="text-muted-foreground">Newest as-of date</dt>
                  <dd className="text-right font-medium">{h.as_of ?? "n/a"}</dd>
                </div>
              </dl>
              <AsyncView state={series} onRetry={reloadSeries} loadingLabel="Reading the market series…" errorTitle="The market series could not be read">
                {(ctx) => (
                  <div className="space-y-1.5">
                    <p className="text-xs font-medium text-muted-foreground">Market series, as of {ctx.as_of}</p>
                    <ul className="space-y-1.5">
                      {ctx.series.map((s) => (
                        <li key={s.series} className="flex items-start justify-between gap-3">
                          <span className="font-medium">{s.series}</span>
                          <span className="flex items-center gap-2 text-right text-xs text-muted-foreground">
                            {s.age_text}
                            {s.stale && <Badge variant="outline">stale</Badge>}
                          </span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </AsyncView>
              <Button variant="outline" size="sm" onClick={reload}>
                <RefreshCw aria-hidden /> Read again
              </Button>
            </>
          )}
        </AsyncView>
      </CardContent>
    </Card>
  );
}
