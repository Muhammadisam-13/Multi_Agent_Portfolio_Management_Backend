"use client";

import Link from "next/link";
import { useState } from "react";

import { Explain } from "@/components/experience";
import { AsyncView, EmptyState, ErrorState } from "@/components/state-views";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, Input } from "@/components/ui/field";
import { getOutcomeSummary, getPaperPortfolio, getSuggestion, getSuggestions, readError, resolveOutcome } from "@/lib/api";
import { gainLossClass, int, pct, pkr, price } from "@/lib/format";
import type { Outcome, PaperPosition, PaperState, PaperTrade } from "@/lib/types";
import { useAsync } from "@/lib/use-async";

function Table({ caption, head, children }: { caption: string; head: string[]; children: React.ReactNode }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-max text-sm">
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr className="border-b text-left text-xs text-muted-foreground">
            {head.map((h) => (
              <th key={h} scope="col" className="px-2 py-1.5 font-medium first:pl-0">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y">{children}</tbody>
      </table>
    </div>
  );
}

const cell = "px-2 py-1.5 tabular-nums first:pl-0";

function Positions({ rows, open, caption }: { rows: PaperPosition[]; open: boolean; caption?: string }) {
  return (
    <Table
      caption={caption ?? (open ? "Open positions" : "Closed positions")}
      head={open ? ["Stock", "Shares", "Bought at", "Last close (date)", "Value", "Gain or loss", "Stop", "Target"] : ["Stock", "Shares", "Bought at", "Closed", "Sold at", "Why"]}
    >
      {rows.map((p) =>
        open ? (
          <tr key={p.id}>
            <th scope="row" className={`${cell} text-left font-medium`}>{p.ticker}</th>
            <td className={cell}>{int(p.quantity)}</td>
            <td className={cell}>{price(p.avg_price)}</td>
            <td className={cell}>
              {price(p.mark_price)} <span className="text-xs text-muted-foreground">({p.mark_date ?? "n/a"})</span>
            </td>
            <td className={cell}>{pkr(p.value_pkr)}</td>
            <td className={`${cell} ${gainLossClass(p.unrealised_pkr)}`}>{pkr(p.unrealised_pkr)}</td>
            <td className={cell}>{p.stop_price ? price(p.stop_price) : "none"}</td>
            <td className={cell}>
              {p.target_price ? price(p.target_price) : "none"}
              {p.target_price && (
                <span className="block text-xs text-muted-foreground">
                  A planned exit, not a forecast.{" "}
                  {p.suggestion_id ? (
                    <Link href={`/suggestions/${p.suggestion_id}`} className="text-primary hover:underline">
                      Past average after fees and range
                    </Link>
                  ) : (
                    "Past average after fees: see the suggestion."
                  )}
                </span>
              )}
            </td>
          </tr>
        ) : (
          <tr key={p.id}>
            <th scope="row" className={`${cell} text-left font-medium`}>{p.ticker}</th>
            <td className={cell}>{int(p.quantity)}</td>
            <td className={cell}>{price(p.avg_price)}</td>
            <td className={cell}>{p.closed_on ?? "n/a"}</td>
            <td className={cell}>{price(p.exit_price)}</td>
            <td className={cell}>{p.exit_reason ?? "n/a"}</td>
          </tr>
        ),
      )}
    </Table>
  );
}

function Fills({ trades }: { trades: PaperTrade[] }) {
  return (
    <Table caption="Orders and fills" head={["Ordered", "Stock", "Side", "Shares", "Status", "Filled", "Fill price", "Fees (PKR)", "Why"]}>
      {trades.map((t) => (
        <tr key={t.id}>
          <td className={cell}>{t.order_date}</td>
          <th scope="row" className={`${cell} text-left font-medium`}>{t.ticker}</th>
          <td className={cell}>{t.side}</td>
          <td className={cell}>{int(t.quantity)}</td>
          <td className={cell}>
            <Badge variant={t.status === "filled" ? "secondary" : "outline"}>{t.status}</Badge>
          </td>
          <td className={cell}>{t.fill_date ?? "pending"}</td>
          <td className={cell}>{t.fill_price !== null ? price(t.fill_price) : "n/a"}</td>
          <td className={cell}>{t.fees_pkr !== null ? price(t.fees_pkr) : "n/a"}</td>
          <td className={cell}>
            {t.reason}
            {t.note ? <span className="block text-xs text-muted-foreground">{t.note}</span> : null}
          </td>
        </tr>
      ))}
    </Table>
  );
}

export function PaperPortfolioView({ paper }: { paper: PaperState }) {
  if (!paper.exists) {
    return (
      <EmptyState title="No paper portfolio yet">
        {paper.note}. <Link href="/suggestions" className="text-primary hover:underline">Get a suggestion</Link> and press &quot;Accept as paper orders&quot;.
      </EmptyState>
    );
  }
  const gain = paper.paper_gain_pkr;
  return (
    <div className="space-y-6" data-testid="paper-portfolio">
      <dl className="grid gap-3 sm:grid-cols-4">
        {[
          ["Equity", pkr(paper.equity_pkr)],
          ["Cash", pkr(paper.cash_pkr)],
          ["Positions", pkr(paper.positions_value_pkr)],
          ["Started with", `${pkr(paper.portfolio.start_cash_pkr)} on ${paper.portfolio.start_date}`],
        ].map(([k, v]) => (
          <div key={k} className="rounded-lg border p-3">
            <dt className="text-xs text-muted-foreground">{k}</dt>
            <dd className="font-medium">{v}</dd>
          </div>
        ))}
      </dl>
      <p className="text-sm">
        Positions are marked at the last close in the data, {paper.data_through} (snapshot {paper.snapshot}). Paper cash plus paper positions against the starting cash:{" "}
        <span data-testid="paper-gain" className={`font-medium ${gainLossClass(gain)}`}>{pkr(gain)}</span>. Only orders filled in this paper portfolio count. Paper results are not predictions and not real profit.
      </p>
      {paper.real_holdings.length > 0 && (
        <section className="space-y-2" data-testid="real-holdings">
          <h3 className="font-medium">Your real holdings (from your profile)</h3>
          <p className="text-sm text-muted-foreground">
            Worth {pkr(paper.real_holdings_value_pkr)} at the last close. They are not part of the paper gain or the equity above.
          </p>
          <Positions rows={paper.real_holdings} open caption="Real holdings" />
        </section>
      )}

      <section className="space-y-2">
        <h3 className="font-medium">Open positions</h3>
        {paper.open_positions.length ? <Positions rows={paper.open_positions} open /> : <p className="text-sm text-muted-foreground">No open positions.</p>}
      </section>
      <section className="space-y-2">
        <h3 className="font-medium">Closed positions</h3>
        {paper.closed_positions.length ? <Positions rows={paper.closed_positions} open={false} /> : <p className="text-sm text-muted-foreground">Nothing closed yet.</p>}
      </section>
      <section className="space-y-2">
        <h3 className="font-medium">Orders and fills</h3>
        {paper.trades.length ? <Fills trades={paper.trades} /> : <p className="text-sm text-muted-foreground">No orders yet. Hold and no-action picks make none.</p>}
      </section>
      <p className="text-xs text-muted-foreground">{paper.rules}</p>
    </div>
  );
}

function ResultBadge({ v }: { v: string | null }) {
  return <Badge variant={v === "right" ? "secondary" : "outline"}>{v ?? "n/a"}</Badge>;
}

export function OutcomeView({ o }: { o: Outcome }) {
  const p = o.portfolio;
  return (
    <div className="space-y-3 text-sm" data-testid="outcome">
      <p>
        From {o.as_of} to {o.resolved_through} ({o.horizon_days} trading days) the portfolio after the actions returned{" "}
        <strong className={gainLossClass(p.return_pct)}>{pct(p.return_pct, 2, true)}</strong> ({pkr(p.pnl_pkr)}).
        {p.simulated_range ? ` The simulated 10th to 90th range was ${pct(p.simulated_range[0], 2, true)} to ${pct(p.simulated_range[1], 2, true)}; this result was ${p.in_simulated_range ? "inside" : "outside"} it.` : ""}
      </p>
      <Table caption="Outcome per stock" head={["Stock", "Action", "Return (close to close)", "Past range", "Inside it?", "First hit", "Plain call", "Final call"]}>
        {o.picks.map((k) => (
          <tr key={k.ticker}>
            <th scope="row" className={`${cell} text-left font-medium`}>{k.ticker}</th>
            <td className={cell}>{k.action}</td>
            <td className={`${cell} ${gainLossClass(k.return_pct)}`}>{pct(k.return_pct, 2, true)}</td>
            <td className={cell}>{k.history_range ? `${pct(k.history_range[0], 2, true)} to ${pct(k.history_range[1], 2, true)}` : "n/a"}</td>
            <td className={cell}>{k.in_history_range === null ? "n/a" : k.in_history_range ? "yes" : "no"}</td>
            <td className={cell}>{k.first_hit ?? "n/a"}</td>
            <td className={cell}><ResultBadge v={k.plain_result} /></td>
            <td className={cell}><ResultBadge v={k.final_result} /></td>
          </tr>
        ))}
      </Table>
      <p className="text-xs text-muted-foreground">
        &quot;no call&quot; means the debate abstained or there was no debate, so nothing was scored. {o.note}
      </p>
    </div>
  );
}

function SuggestionOutcome({ id, asOf, horizon }: { id: string; asOf: string; horizon: number }) {
  const [state, reload] = useAsync(async () => (await getSuggestion(id)).suggestion.outcome ?? null, [id]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function resolve() {
    setBusy(true);
    setError(null);
    try {
      await resolveOutcome({ suggestion_id: id });
      reload();
    } catch (err) {
      setError(readError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-3 pt-2">
      <AsyncView state={state} onRetry={reload} loadingLabel="Loading the outcome…" errorTitle="The outcome could not be loaded">
        {(o) =>
          o ? (
            <OutcomeView o={o} />
          ) : (
            <p className="text-sm text-muted-foreground">
              Not resolved yet. It can be once {horizon} trading days after {asOf} exist in the data.
            </p>
          )
        }
      </AsyncView>
      <Button variant="outline" size="sm" onClick={resolve} disabled={busy}>
        {busy ? "Checking…" : "Check what happened"}
      </Button>
      {error && <ErrorState message={error} title="The outcome could not be resolved" />}
    </div>
  );
}

export function OutcomeTracker() {
  const [summary, reloadSummary] = useAsync(getOutcomeSummary, []);
  const [list, reloadList] = useAsync(() => getSuggestions(30), []);
  const [asOf, setAsOf] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  async function resolveDate(e: React.FormEvent) {
    e.preventDefault();
    if (!asOf) {
      setMsg({ ok: false, text: "Choose a past as-of date first." });
      return;
    }
    setBusy(true);
    setMsg(null);
    try {
      const r = await resolveOutcome({ as_of: asOf });
      setMsg({ ok: true, text: `Resolved ${r.outcomes.length} suggestion${r.outcomes.length === 1 ? "" : "s"} of ${asOf}.${r.refused.length ? ` Not resolved: ${r.refused.map((x) => x.reason).join("; ")}` : ""}` });
      reloadSummary();
      reloadList();
    } catch (err) {
      setMsg({ ok: false, text: readError(err) });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-6">
      <Explain>
        The outcome tracker looks back. Once enough days after a suggestion&apos;s date exist in the data, it records what the prices actually did and whether that fell
        inside the historical range. It is a record, not proof that the method works.
      </Explain>

      <Card>
        <CardHeader>
          <CardTitle>Outcome summary</CardTitle>
          <CardDescription>Counts only. The sample is far too small to say how accurate anything is.</CardDescription>
        </CardHeader>
        <CardContent>
          <AsyncView state={summary} onRetry={reloadSummary} loadingLabel="Loading the summary…" errorTitle="The outcome summary could not be loaded">
            {({ summary: s }) => (
              <div className="space-y-3 text-sm" data-testid="outcome-summary">
                <dl className="grid gap-3 sm:grid-cols-4">
                  {[
                    ["Suggestions", `${s.resolved} resolved of ${s.suggestions}`],
                    ["Stocks scored", String(s.picks)],
                    ["Inside the past range", `${s.inside_history_range.yes} of ${s.inside_history_range.of}`],
                    ["Portfolio inside simulated range", `${s.portfolio_inside_simulated_range.yes} of ${s.portfolio_inside_simulated_range.of}`],
                  ].map(([k, v]) => (
                    <div key={k} className="rounded-lg border p-3">
                      <dt className="text-xs text-muted-foreground">{k}</dt>
                      <dd className="font-medium">{v}</dd>
                    </div>
                  ))}
                </dl>
                <p className="text-muted-foreground">
                  Plain calls: {Object.entries(s.plain_direction).map(([k, v]) => `${v} ${k}`).join(", ")}. Final calls: {Object.entries(s.final_direction).map(([k, v]) => `${v} ${k}`).join(", ")}.
                </p>
                <p className="text-muted-foreground">{s.note}</p>
              </div>
            )}
          </AsyncView>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Past suggestions and what happened</CardTitle>
          <CardDescription>Open one to see the recorded outcome, or check it now.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-5">
          <form onSubmit={resolveDate} className="flex flex-wrap items-end gap-3" aria-label="Check a past date">
            <Field label="Check every suggestion of this as-of date" htmlFor="o-asof" className="w-full sm:w-96">
              <Input id="o-asof" type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} />
            </Field>
            <Button type="submit" variant="outline" disabled={busy}>
              {busy ? "Checking…" : "Check that date"}
            </Button>
          </form>
          {msg && (msg.ok ? <p role="status" className="text-sm">{msg.text}</p> : <ErrorState message={msg.text} title="Nothing was resolved" />)}

          <AsyncView
            state={list}
            onRetry={reloadList}
            loadingLabel="Loading suggestions…"
            errorTitle="Suggestions could not be loaded"
            isEmpty={(d) => d.suggestions.length === 0}
            empty={<EmptyState title="No suggestions to look back on">Make a suggestion for a past date first.</EmptyState>}
          >
            {(d) => (
              <ul className="space-y-2">
                {d.suggestions.map((s) => (
                  <li key={s.suggestion_id}>
                    <details className="rounded-lg border p-3">
                      <summary className="cursor-pointer text-sm font-medium">
                        As of {s.as_of}, {s.horizon_days} day{s.horizon_days === 1 ? "" : "s"} ·{" "}
                        <span className="font-normal text-muted-foreground">
                          {Object.entries(s.actions).map(([t, a]) => `${t} ${a}`).join(" · ")} · {s.outcome_recorded ? "outcome recorded" : "not resolved"}
                        </span>
                      </summary>
                      <SuggestionOutcome id={s.suggestion_id} asOf={s.as_of} horizon={s.horizon_days} />
                    </details>
                  </li>
                ))}
              </ul>
            )}
          </AsyncView>
        </CardContent>
      </Card>
    </div>
  );
}

export function PortfolioScreen() {
  const [paper, reload] = useAsync(getPaperPortfolio, []);
  return (
    <div className="space-y-8">
      <Card>
        <CardHeader>
          <CardTitle>Paper portfolio</CardTitle>
          <CardDescription>Pretend money only. Orders fill at the next trading day&apos;s open in the stored data, with fees.</CardDescription>
        </CardHeader>
        <CardContent>
          <AsyncView state={paper} onRetry={reload} loadingLabel="Loading the paper portfolio…" errorTitle="The paper portfolio could not be loaded">
            {(d) => <PaperPortfolioView paper={d.paper} />}
          </AsyncView>
        </CardContent>
      </Card>
      <OutcomeTracker />
    </div>
  );
}
