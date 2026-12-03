"use client";

import Link from "next/link";

import { Explain } from "@/components/experience";
import { EvidenceChips } from "@/components/evidence-item";
import { FaithfulnessPanel } from "@/components/faithfulness-panel";
import { AsyncView, EmptyState } from "@/components/state-views";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { getDebate, getDebates } from "@/lib/api";
import { pct, score } from "@/lib/format";
import type { AgentArgument, ClaimVerdict, DebateRun } from "@/lib/types";
import { useAsync } from "@/lib/use-async";

function Argument({ arg, asOf, title }: { arg: AgentArgument; asOf: string; title: string }) {
  return (
    <Card data-testid={`arg-${arg.role}`}>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
        <CardDescription>Confidence {score(arg.confidence)}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4 text-sm">
        <p className="font-medium">{arg.stance}</p>
        <ul className="space-y-3">
          {arg.claims.map((c) => (
            <li key={c.id} className="space-y-1">
              <p>
                <span className="font-mono text-xs text-muted-foreground">{c.id}</span> {c.text}{" "}
                <Badge variant="secondary">{c.kind}</Badge>
              </p>
              <EvidenceChips ids={c.evidence_ids} asOf={asOf} />
              {c.numbers_used && c.numbers_used.length > 0 && (
                <p className="text-xs text-muted-foreground">
                  Numbers used: {c.numbers_used.map((n) => `${n.value}${n.unit ? ` ${n.unit}` : ""} (${n.item_id})`).join("; ")}
                </p>
              )}
              {c.rebuts && c.rebuts.length > 0 && <p className="text-xs text-muted-foreground">Answers: {c.rebuts.join(", ")}</p>}
            </li>
          ))}
        </ul>
        {arg.key_risks && arg.key_risks.length > 0 && (
          <div>
            <p className="font-medium">Risks this side admits</p>
            <ul className="list-disc space-y-0.5 pl-5 text-muted-foreground">
              {arg.key_risks.map((r) => (
                <li key={r}>{r}</li>
              ))}
            </ul>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

const VERDICT_VARIANT: Record<ClaimVerdict["verdict"], "default" | "secondary" | "outline"> = { accepted: "default", partly: "secondary", rejected: "outline" };

export function DebateView({ run }: { run: DebateRun }) {
  const j = run.judge;
  return (
    <div className="space-y-6" data-testid="debate-view">
      <Card>
        <CardHeader>
          <CardTitle>
            {run.ticker} as of {run.as_of}, {run.horizon_days} trading day{run.horizon_days === 1 ? "" : "s"}
          </CardTitle>
          <CardDescription>
            Run {run.run_id} · {run.provider}/{run.model} · snapshot {run.snapshot ?? "n/a"} · {run.created_at.slice(0, 16).replace("T", " ")} UTC · status {run.status ?? "ok"}
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-2 text-sm">
          <Explain>
            Two AI roles argue: the bull for a rise, the bear for a fall. A judge reads both, rules on each claim, and gives a direction with a range. Every claim must cite
            evidence that was dated on or before {run.as_of}.
          </Explain>
          <p className="text-muted-foreground">
            The debate&apos;s own expected move and range are shown here for inspection. No suggestion uses them for a size or a return figure.
          </p>
          {run.flags && run.flags.length > 0 && <p className="text-xs text-muted-foreground">Flags: {run.flags.join(", ")}</p>}
        </CardContent>
      </Card>

      {run.status === "failed" && <p role="alert" className="rounded-lg border border-loss/40 p-4 text-sm">This debate failed: {run.error ?? "no reason was recorded"}</p>}

      <div className="grid gap-6 lg:grid-cols-2">
        {run.bull && <Argument arg={run.bull} asOf={run.as_of} title="Bull case" />}
        {run.bear && <Argument arg={run.bear} asOf={run.as_of} title="Bear case" />}
        {run.bull_rebuttal && <Argument arg={run.bull_rebuttal} asOf={run.as_of} title="Bull rebuttal" />}
        {run.bear_rebuttal && <Argument arg={run.bear_rebuttal} asOf={run.as_of} title="Bear rebuttal" />}
      </div>

      {j && (
        <Card data-testid="judge">
          <CardHeader>
            <CardTitle>Judge</CardTitle>
            <CardDescription>
              {j.abstain ? "Abstained: no call" : `Direction ${j.direction}`} · confidence {score(j.confidence)} · bull score {j.bull_score} · bear score {j.bear_score}
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-sm">
            <p>
              Expected move {pct(j.expected_move_pct, 2, true)}, range {pct(j.range_low_pct, 2, true)} to {pct(j.range_high_pct, 2, true)}.
            </p>
            <p>{j.rationale}</p>
            <p>
              <span className="font-medium">What would change the judge&apos;s mind: </span>
              {j.what_would_change_my_mind}
            </p>
            {j.decisive_evidence_ids && j.decisive_evidence_ids.length > 0 && (
              <p className="space-y-1">
                <span className="font-medium">Decisive evidence: </span>
                <EvidenceChips ids={j.decisive_evidence_ids} asOf={run.as_of} />
              </p>
            )}
            {j.claim_verdicts && j.claim_verdicts.length > 0 && (
              <div className="space-y-2">
                <p className="font-medium">Rulings on the claims</p>
                <ul className="space-y-2">
                  {j.claim_verdicts.map((v) => (
                    <li key={v.claim_id} className="space-y-1">
                      <span className="font-mono text-xs text-muted-foreground">{v.claim_id}</span> <Badge variant={VERDICT_VARIANT[v.verdict]}>{v.verdict}</Badge> {v.reason}{" "}
                      <EvidenceChips ids={v.evidence_ids} asOf={run.as_of} />
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </CardContent>
        </Card>
      )}

      {run.faithfulness ? (
        <FaithfulnessPanel report={run.faithfulness} />
      ) : (
        <EmptyState title="No faithfulness report">This run was stored without one, so no scores can be shown.</EmptyState>
      )}

      {run.outcome && (
        <details className="rounded-lg border p-4 text-sm">
          <summary className="cursor-pointer font-medium">What happened afterwards (recorded)</summary>
          <pre className="mt-3 overflow-x-auto text-xs">{JSON.stringify(run.outcome, null, 2)}</pre>
        </details>
      )}
    </div>
  );
}

export function StoredDebate({ runId }: { runId: string }) {
  const [state, reload] = useAsync(() => getDebate(runId), [runId]);
  return (
    <AsyncView state={state} onRetry={reload} loadingLabel="Loading the debate…" errorTitle="This debate could not be loaded">
      {(d) => <DebateView run={d.run} />}
    </AsyncView>
  );
}

export function DebatesList() {
  const [state, reload] = useAsync(() => getDebates(50), []);
  return (
    <AsyncView
      state={state}
      onRetry={reload}
      loadingLabel="Loading the stored debates…"
      errorTitle="The stored debates could not be loaded"
      isEmpty={(d) => d.runs.length === 0}
      empty={<EmptyState title="No debates stored yet">A debate is stored when a suggestion needs one and a model is configured.</EmptyState>}
    >
      {(d) => (
        <ul className="grid gap-3 md:grid-cols-2" aria-label="Stored debates">
          {d.runs.map((r) => (
            <li key={r.run_id}>
              <Link href={`/debates/${r.run_id}`} className="block rounded-lg border p-4 text-sm transition-colors hover:bg-muted/50">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-medium">
                    {r.ticker} · as of {r.as_of} · {r.horizon_days} d
                  </span>
                  <span className="flex gap-1.5">
                    {r.status !== "ok" && <Badge variant="outline">{r.status}</Badge>}
                    {r.faith_contested && <Badge variant="outline">contested</Badge>}
                    {r.final_abstained && <Badge variant="outline">abstained</Badge>}
                  </span>
                </div>
                <p className="mt-1 text-muted-foreground">
                  Final: {r.final_direction ?? r.status} · confidence {score(r.final_confidence)} · composite {score(r.faith_composite)} · level {r.faith_level ?? "none"}
                </p>
                <p className="text-xs text-muted-foreground">
                  {r.provider}/{r.model} · {r.created_at.slice(0, 10)}
                </p>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </AsyncView>
  );
}
