"use client";

import Link from "next/link";

import { CARD_NOTICE } from "@/components/ai-warning";
import { Explain } from "@/components/experience";
import { EvidenceChips } from "@/components/evidence-item";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { gainLossClass, int, pct, pkr, price, score, share } from "@/lib/format";
import type { Action, ActionName, HistoryStats } from "@/lib/types";

const BADGE: Record<ActionName, "default" | "secondary" | "outline"> = {
  BUY: "default",
  SELL: "secondary",
  TRIM: "secondary",
  HOLD: "outline",
  "NO ACTION": "outline",
};

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-0.5 py-2 sm:flex-row sm:items-baseline sm:justify-between sm:gap-6">
      <dt className="shrink-0 text-muted-foreground">{label}</dt>
      <dd className="min-w-0 sm:text-right">{children}</dd>
    </div>
  );
}

/** What to do and how many shares. Sizes are in PKR and in shares. */
function sizeText(a: Action): string {
  const held = a.held_quantity ?? 0;
  const qty = a.quantity ?? 0;
  switch (a.action) {
    case "BUY":
      return `Buy ${int(qty)} shares, about ${pkr(a.order_value_pkr)}`;
    case "SELL":
      return `Sell all ${int(qty)} shares you hold, about ${pkr(a.order_value_pkr)}`;
    case "TRIM":
      return `Sell ${int(qty)} of your ${int(held)} shares, about ${pkr(a.order_value_pkr)}`;
    case "HOLD":
      return `Keep your ${int(held)} shares. No order.`;
    default:
      return "No order.";
  }
}

/** The historical range and the average after fees, with the dates they come from. Frequencies of the past, not forecasts. */
function History({ h, target }: { h: HistoryStats; target?: number | null }) {
  const hitsOftenButLoses = (h.share_target_first ?? 0) >= 0.5 && (h.mean_net_return_pct ?? 0) < 0;
  return (
    <div className="space-y-2" data-testid="history">
      <p>
        <span className="font-medium">Past range ({h.horizon_days}-day windows):</span>{" "}
        <span className="tabular-nums">
          {pct(h.p10_pct, 2, true)} to {pct(h.p90_pct, 2, true)}
        </span>{" "}
        <span className="text-muted-foreground">(10th to 90th percentile, before fees; median {pct(h.median_pct, 2, true)})</span>
      </p>
      <p className="text-muted-foreground">
        {h.n_windows} past windows from {h.window_first ?? "n/a"} to {h.window_last ?? "n/a"}. They overlap, so they are fewer independent samples than they look.
        {h.baserate_id ? ` Source: base rate ${h.baserate_id}.` : " Computed from the stored daily prices; no stored base-rate item to cite."}
      </p>
      {target !== null && target !== undefined && (
        <p>
          <span className="font-medium">Average after fees: </span>
          <span className={`tabular-nums ${gainLossClass(h.mean_net_return_pct)}`}>{pct(h.mean_net_return_pct, 2, true)}</span> for a buy at the next open, in the same
          past windows (range {pct(h.p10_net_return_pct, 2, true)} to {pct(h.p90_net_return_pct, 2, true)}). The price target was reached before the stop in{" "}
          {share(h.share_target_first)} of them; the stop came first in {share(h.share_stop_first)}. Some picks will lose.
        </p>
      )}
      {hitsOftenButLoses && (
        <p role="note" className="rounded-lg bg-muted px-3 py-2">
          The target was reached often, but the average after fees was negative: when it was not reached, the losses were larger than the gains.
        </p>
      )}
    </div>
  );
}

function DebateBlock({ a }: { a: Action }) {
  const d = a.debate;
  if (!d || d.source === "none" || !d.run_id) {
    return (
      <div data-testid="no-debate">
        <p className="font-medium">No debate for this stock</p>
        <p className="text-muted-foreground">{d?.reason ?? "No debate was available."}</p>
      </div>
    );
  }
  return (
    <div className="space-y-1.5" data-testid="debate-summary">
      <p className="font-medium">
        Debate {d.source === "new" ? "(run now)" : "(stored)"}
        {d.level ? ` · faithfulness level ${d.level}` : ""}
      </p>
      <p className="text-muted-foreground">
        Plain: {d.plain_direction ?? "n/a"} · after the faithfulness retry: {d.retried_direction ?? "no retry"} · final: <strong className="text-foreground">{d.final_direction ?? "n/a"}</strong>
        {d.composite !== null && d.composite !== undefined ? ` · composite ${score(d.composite)}` : ""}
        {d.weakest ? ` · weakest check: ${d.weakest}` : ""}
      </p>
      {d.contested && (
        <p role="note" className="rounded-lg bg-muted px-3 py-2">
          <strong>Contested.</strong> The plain debate said {d.plain_direction} and the retry said {d.retried_direction}: two directions, so the debate did not decide this action.
        </p>
      )}
      {d.template_note && <p className="text-xs text-muted-foreground">{d.template_note}</p>}
      <Link href={`/debates/${d.run_id}`} className="inline-block text-primary hover:underline">
        Read the debate and its faithfulness scores
      </Link>
    </div>
  );
}

export function SuggestionCard({ action: a, asOf, snapshot }: { action: Action; asOf: string; snapshot?: string }) {
  const hasTrade = a.action === "BUY" || a.action === "SELL" || a.action === "TRIM";
  return (
    <Card data-testid={`card-${a.ticker}`} aria-label={`${a.ticker} ${a.action}`}>
      <CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle className="flex items-center gap-2 text-lg">
            {a.ticker}
            <Badge variant={BADGE[a.action]}>{a.action}</Badge>
          </CardTitle>
          <span className="text-xs text-muted-foreground">
            as of {asOf}
            {snapshot ? ` · snapshot ${snapshot}` : ""}
          </span>
        </div>
        <CardDescription>{a.sector}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4 text-sm">
        <p className="text-base font-medium">{sizeText(a)}</p>
        {a.action === "BUY" && (
          <Explain>
            The size comes from the loss you said you accept on one trade: the shares are chosen so that, if the stop is hit, you lose about that much. Then the
            limits on one stock, one sector, cash and trading volume cut it down if needed.
          </Explain>
        )}

        <dl className="divide-y border-y">
          <Row label="Reference price">
            <span className="font-medium tabular-nums">{a.reference_price !== null && a.reference_price !== undefined ? `${price(a.reference_price)} PKR` : "n/a"}</span>
            <span className="block text-xs text-muted-foreground">{a.reference_label}</span>
          </Row>
          {a.stop_price !== null && a.stop_price !== undefined && (
            <Row label="Stop (planned exit)">
              <span className="font-medium tabular-nums">{price(a.stop_price)} PKR</span>
              <span className="block text-xs text-muted-foreground">{a.stop_rule}</span>
              <span className="block text-xs text-muted-foreground">A stop is a planned exit, not a limit on the loss: a gap can fill below it.</span>
            </Row>
          )}
          {a.target_price !== null && a.target_price !== undefined && (
            <Row label="Price target">
              <span className="font-medium tabular-nums">{price(a.target_price)} PKR</span>
              <span className="block text-xs text-muted-foreground">{a.target_rule}</span>
              {a.history && (
                <span className="block text-xs">
                  Average after fees in the past windows:{" "}
                  <span className={`font-medium tabular-nums ${gainLossClass(a.history.mean_net_return_pct)}`}>{pct(a.history.mean_net_return_pct, 2, true)}</span> (range{" "}
                  {pct(a.history.p10_net_return_pct, 2, true)} to {pct(a.history.p90_net_return_pct, 2, true)})
                </span>
              )}
            </Row>
          )}
          {hasTrade && a.weight_after !== null && a.weight_after !== undefined && <Row label="Share of your equity after">{pct(a.weight_after * 100, 1)}</Row>}
          {hasTrade && a.planned_loss_at_stop_pkr !== null && a.planned_loss_at_stop_pkr !== undefined && (
            <Row label="Planned loss if the stop is hit">{pkr(a.planned_loss_at_stop_pkr)}</Row>
          )}
          {a.binding_cap && <Row label="Size limited by">{a.binding_cap}</Row>}
          {a.fees && (
            <Row label={`Fees (${a.fees.side})`}>
              {pkr(a.fees.total_pkr, 2)} on {pkr(a.fees.value_pkr)}
              <span className="block text-xs text-muted-foreground">Default fee rates, to confirm with your broker. Capital-gains tax is not included.</span>
            </Row>
          )}
        </dl>

        {a.history && <History h={a.history} target={a.target_price} />}

        <DebateBlock a={a} />

        {a.reasons && a.reasons.length > 0 && (
          <div className="space-y-1.5">
            <p className="font-medium">Reasons</p>
            <ul className="space-y-1.5">
              {a.reasons.map((r, i) => (
                <li key={i} className="space-y-1">
                  <span>{r.text}</span> <EvidenceChips ids={r.evidence_ids} asOf={asOf} />
                </li>
              ))}
            </ul>
          </div>
        )}

        {a.warnings && a.warnings.length > 0 && (
          <ul className="list-disc space-y-1 pl-5 text-muted-foreground">
            {a.warnings.map((w) => (
              <li key={w}>{w}</li>
            ))}
          </ul>
        )}

        <p className="border-t pt-3 text-xs font-medium text-muted-foreground">{CARD_NOTICE}</p>
      </CardContent>
    </Card>
  );
}
