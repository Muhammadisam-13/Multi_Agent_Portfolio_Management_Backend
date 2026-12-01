"use client";

import { useState } from "react";

import { Explain } from "@/components/experience";
import { EvidenceItemView } from "@/components/evidence-item";
import { AsyncView, EmptyState, ErrorState } from "@/components/state-views";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, Input, Select } from "@/components/ui/field";
import { getAnnouncements, getIndicator, getMacroItems, getMarketContext, getNews, getTickers, readError } from "@/lib/api";
import type { EvidenceItem } from "@/lib/types";
import { useAsync } from "@/lib/use-async";

export type EvidenceLoad = { items: EvidenceItem[]; problems: string[] };

/** Everything the app can show about one stock on one date: indicators, announcements, news and market-level series. Newest first. */
export async function loadEvidence(ticker: string, asOf: string): Promise<EvidenceLoad> {
  const parts = await Promise.allSettled([getIndicator(ticker, asOf), getAnnouncements(ticker, asOf), getNews(ticker, asOf), getMacroItems(asOf)]);
  const labels = ["indicators", "announcements", "news", "market series"];
  const items: EvidenceItem[] = [];
  const problems: string[] = [];
  parts.forEach((p, i) => {
    if (p.status === "rejected") {
      problems.push(`${labels[i]}: ${readError(p.reason)}`);
      return;
    }
    const v = p.value;
    if ("item" in v) items.push(v.item);
    else items.push(...v.items);
  });
  const seen = new Set<string>();
  const unique = items.filter((it) => (seen.has(it.id) ? false : (seen.add(it.id), true)));
  unique.sort((a, b) => (a.date === b.date ? a.id.localeCompare(b.id) : a.date < b.date ? 1 : -1));
  return { items: unique, problems };
}

/** Items present at the newest date but not at the chosen one: hidden by the as-of rule. Only their count and dates are shown. */
export function hiddenBy(latest: EvidenceItem[], shown: EvidenceItem[]): EvidenceItem[] {
  const ids = new Set(shown.map((i) => i.id));
  return latest.filter((i) => !ids.has(i.id));
}

export const PAGE_SIZE = 50;

function Results({ ticker, asOf, newest }: { ticker: string; asOf: string; newest: string }) {
  const [state, reload] = useAsync(async () => {
    const shown = await loadEvidence(ticker, asOf);
    const all = asOf === newest ? shown : await loadEvidence(ticker, newest);
    return { shown, hidden: hiddenBy(all.items, shown.items) };
  }, [ticker, asOf, newest]);
  const [kind, setKind] = useState("all");
  const [pages, setPages] = useState(1);              // pages of PAGE_SIZE shown; a new stock, date or type starts again at one

  return (
    <AsyncView state={state} onRetry={reload} loadingLabel="Loading the evidence…" errorTitle="The evidence could not be loaded">
      {({ shown, hidden }) => {
        const kinds = Array.from(new Set(shown.items.map((i) => i.kind))).sort();
        const visible = kind === "all" ? shown.items : shown.items.filter((i) => i.kind === kind);
        const page = visible.slice(0, pages * PAGE_SIZE);
        const newestHidden = hidden.map((h) => h.date).sort();
        return (
          <div className="space-y-4">
            <p role="status" className="text-sm" data-testid="evidence-count">
              Showing {page.length} of {visible.length} item{visible.length === 1 ? "" : "s"} dated on or before {asOf}.{" "}
              {asOf !== newest && (
                <span className="text-muted-foreground" data-testid="hidden-note">
                  {hidden.length} newer item{hidden.length === 1 ? " is" : "s are"} hidden
                  {hidden.length > 0 ? ` (dated ${newestHidden[0]}${newestHidden.length > 1 ? ` to ${newestHidden[newestHidden.length - 1]}` : ""})` : ""}.
                </span>
              )}
            </p>
            {shown.problems.map((p) => (
              <ErrorState key={p} message={p} title="Part of the evidence could not be loaded" />
            ))}
            <div className="max-w-xs">
              <Field label="Type" htmlFor="ev-kind">
                <Select id="ev-kind" value={kind} onChange={(e) => {
                  setKind(e.target.value);
                  setPages(1);
                }}>
                  <option value="all">All types</option>
                  {kinds.map((k) => (
                    <option key={k} value={k}>{k}</option>
                  ))}
                </Select>
              </Field>
            </div>
            {visible.length === 0 ? (
              <EmptyState title="No evidence on or before this date">Try a later as-of date.</EmptyState>
            ) : (
              <>
                <ul className="space-y-3" aria-label="Evidence items">
                  {page.map((it) => (
                    <li key={it.id}>
                      <EvidenceItemView item={it} />
                    </li>
                  ))}
                </ul>
                {page.length < visible.length && (
                  <Button variant="outline" onClick={() => setPages((n) => n + 1)}>
                    Load {Math.min(PAGE_SIZE, visible.length - page.length)} more ({visible.length - page.length} not shown yet)
                  </Button>
                )}
              </>
            )}
          </div>
        );
      }}
    </AsyncView>
  );
}

export function EvidenceScreen() {
  const [tickers, reloadTickers] = useAsync(getTickers, []);
  const [ctx, reloadCtx] = useAsync(getMarketContext, []);
  const [ticker, setTicker] = useState("OGDC");
  const [asOf, setAsOf] = useState("");

  return (
    <div className="space-y-6">
      <Explain>
        Evidence is the dated facts the debates and suggestions are allowed to use: prices and indicators, company announcements, news and market series. Move the as-of
        date back and anything published later disappears. That is the no look-ahead rule.
      </Explain>
      <Card>
        <CardHeader>
          <CardTitle>Evidence on a date</CardTitle>
          <CardDescription>Every item shows its date, type, source and id.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-5">
          <AsyncView state={tickers} onRetry={reloadTickers} loadingLabel="Loading the stock list…" errorTitle="The stock list could not be loaded">
            {(t) => (
              <AsyncView state={ctx} onRetry={reloadCtx} loadingLabel="Reading the snapshot…" errorTitle="The snapshot could not be read">
                {(c) => {
                  const date = asOf || c.as_of;
                  return (
                    <>
                      <div className="grid gap-4 sm:grid-cols-2">
                        <Field label="Stock" htmlFor="ev-ticker">
                          <Select id="ev-ticker" value={ticker} onChange={(e) => setTicker(e.target.value)}>
                            {t.map((x) => (
                              <option key={x.ticker} value={x.ticker}>
                                {x.ticker} · {x.name}
                              </option>
                            ))}
                          </Select>
                        </Field>
                        <Field label="As-of date" htmlFor="ev-asof" hint={`Snapshot ${c.snapshot}, newest day ${c.as_of}.`}>
                          <Input id="ev-asof" type="date" max={c.as_of} value={date} onChange={(e) => setAsOf(e.target.value)} />
                        </Field>
                      </div>
                      {date > c.as_of ? (
                        <ErrorState message={`The snapshot ends on ${c.as_of}. Choose that day or an earlier one.`} title="No data for this date" />
                      ) : date === "" ? null : (
                        <Results key={`${ticker}|${date}`} ticker={ticker} asOf={date} newest={c.as_of} />
                      )}
                    </>
                  );
                }}
              </AsyncView>
            )}
          </AsyncView>
        </CardContent>
      </Card>
    </div>
  );
}
