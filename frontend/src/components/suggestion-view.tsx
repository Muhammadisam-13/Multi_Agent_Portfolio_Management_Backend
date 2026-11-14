"use client";

import Link from "next/link";
import { useState } from "react";

import { AiWarningBanner } from "@/components/ai-warning";
import { ErrorState } from "@/components/state-views";
import { SuggestionCard } from "@/components/suggestion-card";
import { Button, buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { acceptSuggestion, readError } from "@/lib/api";
import { int, pct, pkr } from "@/lib/format";
import type { Action, PortfolioStats, Suggestion } from "@/lib/types";
import { cn } from "cn";

const ORDER: Action["action"][] = ["BUY", "SELL", "TRIM", "HOLD", "NO ACTION"];

function Simulation({ p, horizon }: { p: PortfolioStats; horizon: number }) {
  if (!p.available) {
    return <p className="text-sm text-muted-foreground">No simulation: {p.reason ?? "not available"}.</p>;
  }
  return (
    <div className="space-y-2 text-sm">
      <p>
        If the stocks after these actions are held for {horizon} trading days, the portfolio&apos;s past {horizon}-day results (after fees, on your equity) ranged from{" "}
        <strong className="tabular-nums">{pct(p.p10_pct, 2, true)}</strong> to <strong className="tabular-nums">{pct(p.p90_pct, 2, true)}</strong> (10th to 90th percentile).
        The average was {pct(p.mean_pct, 2, true)} and {p.share_loss !== null && p.share_loss !== undefined ? `${(p.share_loss * 100).toFixed(0)} %` : "n/a"} of the windows lost money.
        In the worst 5 % of windows the loss was at least {pkr(p.p5_pnl_pkr !== null && p.p5_pnl_pkr !== undefined ? Math.abs(p.p5_pnl_pkr) : null)}.
      </p>
      <p className="text-muted-foreground">
        Based on stored prices from {p.first_date ?? "n/a"} to {p.last_date ?? "n/a"}: {int(p.n_distinct_windows)} windows, of which only about {int(p.n_non_overlapping)} do not
        overlap. This is the past, not a forecast, and stops are not applied inside it.
      </p>
      {p.note && <p className="text-xs text-muted-foreground">{p.note}</p>}
    </div>
  );
}

function AcceptButton({ id }: { id: string }) {
  const [state, setState] = useState<"idle" | "busy" | "done">("idle");
  const [error, setError] = useState<string | null>(null);

  async function accept() {
    setState("busy");
    setError(null);
    try {
      await acceptSuggestion(id);
      setState("done");
    } catch (err) {
      setError(readError(err));
      setState("idle");
    }
  }

  return (
    <div className="space-y-2">
      {state === "done" ? (
        <p role="status" className="text-sm">
          Added to your paper portfolio. Orders fill at the next trading day&apos;s open in the stored data.{" "}
          <Link href="/portfolio" className="text-primary hover:underline">
            Open the paper portfolio
          </Link>
        </p>
      ) : (
        <Button onClick={accept} disabled={state === "busy"}>
          {state === "busy" ? "Adding…" : "Accept as paper orders"}
        </Button>
      )}
      {error && <ErrorState message={error} title="The suggestion was not accepted" />}
    </div>
  );
}

/** A whole stored suggestion: the notice, the summary, one card per stock, then what was left out and what is not modelled. */
export function SuggestionView({ s }: { s: Suggestion }) {
  const actions = [...s.actions].sort((a, b) => ORDER.indexOf(a.action) - ORDER.indexOf(b.action));
  const orders = s.actions.filter((a) => a.action === "BUY" || a.action === "SELL" || a.action === "TRIM").length;
  return (
    <div className="space-y-6" data-testid="suggestion-view">
      <AiWarningBanner />

      <Card>
        <CardHeader>
          <CardTitle>
            Suggestion as of {s.as_of} for {s.horizon_days} trading day{s.horizon_days === 1 ? "" : "s"}
          </CardTitle>
          <CardDescription>
            Snapshot {s.snapshot} · risk level {s.risk_level} · faithfulness level {s.level} · made {s.created_at.slice(0, 16).replace("T", " ")} UTC · {s.model_calls ?? 0} model calls
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4 text-sm">
          <dl className="grid gap-3 sm:grid-cols-3">
            <div>
              <dt className="text-muted-foreground">Your capital</dt>
              <dd className="font-medium">{pkr(s.capital_pkr)}</dd>
            </div>
            <div>
              <dt className="text-muted-foreground">Equity (capital + holdings at the {s.as_of} close)</dt>
              <dd className="font-medium">{pkr(s.equity_pkr)}</dd>
            </div>
            <div>
              <dt className="text-muted-foreground">Orders suggested</dt>
              <dd className="font-medium">{orders}</dd>
            </div>
          </dl>
          <p>{s.feasibility}</p>
          {s.averages_note && <p className="text-muted-foreground">{s.averages_note}</p>}
          <Simulation p={s.portfolio} horizon={s.horizon_days} />
          {s.warnings.length > 0 && (
            <ul className="list-disc space-y-1 pl-5 text-muted-foreground">
              {s.warnings.map((w) => (
                <li key={w}>{w}</li>
              ))}
            </ul>
          )}
          <AcceptButton id={s.suggestion_id} />
        </CardContent>
      </Card>

      {actions.length === 0 ? (
        <p className="text-sm text-muted-foreground">This suggestion has no stocks in it.</p>
      ) : (
        <div className="grid gap-6 lg:grid-cols-2">
          {actions.map((a) => (
            <SuggestionCard key={a.ticker} action={a} asOf={s.as_of} snapshot={s.snapshot} />
          ))}
        </div>
      )}

      {s.exclusions.length > 0 && (
        <details className="rounded-lg border p-4 text-sm">
          <summary className="cursor-pointer font-medium">Left out of the screening ({s.exclusions.length})</summary>
          <ul className="mt-3 space-y-1.5">
            {s.exclusions.map((e) => (
              <li key={`${e.ticker}-${e.code}`}>
                <strong>{e.ticker}</strong>: {e.reason}
              </li>
            ))}
          </ul>
        </details>
      )}

      {s.not_modelled && s.not_modelled.length > 0 && (
        <details className="rounded-lg border p-4 text-sm">
          <summary className="cursor-pointer font-medium">Not modelled</summary>
          <ul className="mt-3 list-disc space-y-1 pl-5 text-muted-foreground">
            {s.not_modelled.map((n) => (
              <li key={n}>{n}</li>
            ))}
          </ul>
        </details>
      )}

      <Link href="/suggestions" className={cn(buttonVariants({ variant: "outline" }))}>
        Back to suggestions
      </Link>
    </div>
  );
}
