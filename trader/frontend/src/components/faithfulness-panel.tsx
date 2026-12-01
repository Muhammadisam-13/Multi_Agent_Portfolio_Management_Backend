"use client";

import { Explain } from "@/components/experience";
import { Badge } from "@/components/ui/badge";
import { pct, score as fmtScore } from "@/lib/format";
import type { CheckResult, FaithfulnessReport, Prediction } from "@/lib/types";

// The four scores the product shows first, then the backend's fifth check ("decision": do the judge's own numbers agree with its direction).
export const CHECK_ORDER = ["grounding", "flip", "alignment", "consistency", "decision"] as const;

const TITLE: Record<string, string> = {
  grounding: "Grounding",
  flip: "Flip",
  alignment: "Alignment",
  consistency: "Consistency",
  decision: "Decision",
};

const PLAIN: Record<string, string> = {
  grounding: "Do the claims and numbers match the cited evidence?",
  flip: "Does the answer change if the judge's decisive evidence is removed? (It should.)",
  alignment: "Did the judge rule on every claim, and do its rulings agree with each other?",
  consistency: "Do repeated judge runs reach the same direction?",
  decision: "Do the judge's direction, move, range and confidence agree with each other?",
};

function PredictionColumn({ title, p }: { title: string; p: Prediction }) {
  const abstained = p.abstained || p.confidence === 0;
  return (
    <div className="space-y-1.5 rounded-lg border p-3 text-sm" data-testid={`prediction-${title.toLowerCase().split(" ")[0]}`}>
      <p className="font-medium">{title}</p>
      <dl className="space-y-1">
        <div className="flex justify-between gap-3">
          <dt className="text-muted-foreground">Direction</dt>
          <dd className="font-medium">{abstained ? `${p.direction} (abstained)` : p.direction}</dd>
        </div>
        <div className="flex justify-between gap-3">
          <dt className="text-muted-foreground">Expected move</dt>
          <dd className="tabular-nums">{pct(p.expected_move_pct, 2, true)}</dd>
        </div>
        <div className="flex justify-between gap-3">
          <dt className="text-muted-foreground">Range</dt>
          <dd className="tabular-nums">
            {pct(p.range_low_pct, 2, true)} to {pct(p.range_high_pct, 2, true)}
          </dd>
        </div>
        <div className="flex justify-between gap-3">
          <dt className="text-muted-foreground">Confidence</dt>
          <dd className="tabular-nums">{fmtScore(p.confidence)}</dd>
        </div>
      </dl>
    </div>
  );
}

function CheckRow({ name, check, min }: { name: string; check: CheckResult | undefined; min?: number }) {
  const value = check?.available ? check.score : null;
  const width = value !== null && value !== undefined ? Math.max(0, Math.min(100, value * 100)) : 0;
  return (
    <li className="space-y-1.5 py-3" data-testid={`check-${name}`}>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <span className="font-medium">{TITLE[name] ?? name}</span>
        <span className="flex items-center gap-2 text-sm tabular-nums">
          {value !== null && value !== undefined ? fmtScore(value) : "not available"}
          {check?.below_min && <Badge variant="outline">below {min !== undefined ? fmtScore(min) : "minimum"}</Badge>}
        </span>
      </div>
      <div
        role="meter"
        aria-label={`${TITLE[name] ?? name} score`}
        aria-valuemin={0}
        aria-valuemax={1}
        aria-valuenow={value ?? undefined}
        className="h-1.5 overflow-hidden rounded-full bg-muted"
      >
        <div className="h-full rounded-full bg-primary" style={{ width: `${width}%` }} />
      </div>
      <p className="text-xs text-muted-foreground">{PLAIN[name] ?? check?.definition}</p>
      {check && !check.available && <p className="text-xs">Why not: {check.reason_unavailable ?? "no reason was recorded"}</p>}
      {check && (
        <p className="text-xs text-muted-foreground">
          {check.method.replace("_", " ")} · level {check.level}
        </p>
      )}
      {check?.issues && check.issues.length > 0 && (
        <ul className="list-disc space-y-0.5 pl-5 text-xs text-muted-foreground">
          {check.issues.slice(0, 5).map((i, n) => (
            <li key={n}>
              {i.role} {i.claim_id ?? ""}: {i.reason}
            </li>
          ))}
          {check.issues.length > 5 && <li>and {check.issues.length - 5} more</li>}
        </ul>
      )}
    </li>
  );
}

/** The four faithfulness scores with the composite, the abstain / contested labels, and the plain prediction next to the final one. */
export function FaithfulnessPanel({ report }: { report: FaithfulnessReport }) {
  const final = report.final_prediction;
  const abstained = final.abstained || final.confidence === 0;
  const names = [...CHECK_ORDER, ...Object.keys(report.checks).filter((k) => !(CHECK_ORDER as readonly string[]).includes(k))];
  const minOf = (n: string) => report.thresholds?.[`${n}_min`];
  return (
    <section aria-labelledby="faith-title" className="space-y-4" data-testid="faithfulness-panel">
      <div className="flex flex-wrap items-center gap-2">
        <h2 id="faith-title" className="text-lg font-semibold">
          Faithfulness
        </h2>
        <Badge variant="secondary">level {report.level}</Badge>
        {abstained && <Badge variant="outline">abstained</Badge>}
        {report.contested && <Badge variant="outline">contested</Badge>}
        {report.retry_used && <Badge variant="outline">retry used</Badge>}
      </div>

      <Explain>
        These scores do not say whether the prediction is right. They say whether the reasoning can be checked: whether each claim is backed by the evidence it cites.
        A low score is a reason to trust the argument less.
      </Explain>

      <div className="rounded-lg border p-4">
        <p className="text-sm text-muted-foreground">Composite</p>
        <p className="text-3xl font-semibold tabular-nums" data-testid="composite">
          {report.composite_available && report.composite !== null && report.composite !== undefined ? fmtScore(report.composite) : "not available"}
        </p>
        <p className="text-xs text-muted-foreground">
          {report.weakest ? `Weakest check: ${TITLE[report.weakest] ?? report.weakest}. ` : ""}
          {report.composite_available ? "Built from the checks that could be computed." : "Too few checks could be computed."}
        </p>
      </div>

      {abstained && (
        <p role="note" className="rounded-lg bg-muted px-3 py-2 text-sm">
          <strong>Abstained.</strong> The final answer makes no call: its confidence is {fmtScore(final.confidence)}, so it is not scored as right or wrong.
        </p>
      )}
      {report.contested && (
        <p role="note" className="rounded-lg bg-muted px-3 py-2 text-sm">
          <strong>Contested.</strong> {report.contested_reason ?? "The retry reached a different direction from the plain run."}
        </p>
      )}

      <ul className="divide-y rounded-lg border px-4" aria-label="Checks">
        {names.map((n) => (
          <CheckRow key={n} name={n} check={report.checks[n]} min={minOf(n)} />
        ))}
      </ul>

      <div className="grid gap-3 sm:grid-cols-2">
        <PredictionColumn title="Plain prediction (the debate as first run)" p={report.plain_prediction} />
        <PredictionColumn title="Final prediction (after the faithfulness checks)" p={report.final_prediction} />
      </div>

      {report.retry && (
        <p className="text-sm text-muted-foreground">
          Retry on the {TITLE[report.retry.weakest_check] ?? report.retry.weakest_check} check: composite {fmtScore(report.retry.composite_before)} before,{" "}
          {report.retry.composite_after !== null && report.retry.composite_after !== undefined ? fmtScore(report.retry.composite_after) : "not available"} after; kept the{" "}
          {report.retry.kept ?? "original"}. {report.retry.outcome}
        </p>
      )}
      {report.informative_note && <p className="text-sm text-muted-foreground">{report.informative_note}</p>}
      {report.error && <p className="text-sm text-loss">{report.error}</p>}
    </section>
  );
}
