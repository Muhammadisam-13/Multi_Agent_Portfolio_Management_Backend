"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { Explain } from "@/components/experience";
import { AsyncView, EmptyState, ErrorState } from "@/components/state-views";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, Select } from "@/components/ui/field";
import { getDebates, getJob, getPrices, getProfile, getSuggestion, getSuggestions, readError, startSuggest } from "@/lib/api";
import { utcDateTime } from "@/lib/format";
import type { Job } from "@/lib/types";
import { useAsync } from "@/lib/use-async";
import { SuggestionView } from "@/components/suggestion-view";

/** Where a running (or failed) job stands. The stage and progress text come from the backend ("debating OGDC 2 of 3"). */
export function JobProgress({ job }: { job: Job }) {
  const total = job.total ?? 0;
  const step = job.step ?? 0;
  const pctDone = total > 0 ? Math.min(100, Math.round((step / total) * 100)) : job.status === "done" ? 100 : 0;
  return (
    <div className="space-y-2" data-testid="job-progress">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <Badge variant={job.status === "failed" ? "outline" : "secondary"}>{job.status ?? "queued"}</Badge>
        <span>{job.progress || job.stage || "Waiting to start"}</span>
      </div>
      <div
        role="progressbar"
        aria-label="Suggestion progress"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={pctDone}
        className="h-2 overflow-hidden rounded-full bg-muted"
      >
        <div className="h-full rounded-full bg-primary transition-all" style={{ width: `${pctDone}%` }} />
      </div>
    </div>
  );
}

type Run = { phase: "idle" } | { phase: "running"; job: Job } | { phase: "error"; message: string; job?: Job };

function StartForm() {
  const router = useRouter();
  const [dates] = useAsync(async () => (await getPrices("OGDC")).rows.map((r) => r.date).reverse(), []);
  const [stored] = useAsync(async () => (await getDebates(50)).runs.filter((r) => r.status === "ok"), []);
  const [profile] = useAsync(getProfile, []);
  const [asOf, setAsOf] = useState("");
  const [horizon, setHorizon] = useState("");
  const [maxDebates, setMaxDebates] = useState("");
  const [run, setRun] = useState<Run>({ phase: "idle" });
  const [sending, setSending] = useState(false);
  const inFlight = useRef(false);

  const jobId = run.phase === "running" ? run.job.job_id : null;

  useEffect(() => {
    if (!jobId) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    const tick = async () => {
      try {
        const { job } = await getJob(jobId);
        if (!active) return;
        if (job.status === "done" && job.suggestion_id) {
          router.push(`/suggestions/${job.suggestion_id}`);
          return;
        }
        if (job.status === "failed" || job.status === "done") {
          setRun({ phase: "error", message: job.error ?? "The job ended without a suggestion and without a reason.", job });
          return;
        }
        setRun({ phase: "running", job });
        timer = setTimeout(tick, 1200);
      } catch (err) {
        if (active) setRun({ phase: "error", message: readError(err) });
      }
    };
    timer = setTimeout(tick, 600);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [jobId, router]);

  async function start(e: React.FormEvent) {
    e.preventDefault();
    if (inFlight.current || run.phase === "running") return;        // a second click before the first answer arrives starts nothing
    inFlight.current = true;
    setSending(true);
    try {
      const { job } = await startSuggest({
        as_of: asOf || null,
        horizon_days: horizon ? (Number(horizon) as 1 | 2 | 5) : null,
        max_debates: maxDebates ? Number(maxDebates) : null,
      });
      setRun({ phase: "running", job });
    } catch (err) {
      setRun({ phase: "error", message: readError(err) });
    } finally {
      inFlight.current = false;
      setSending(false);
    }
  }

  const running = run.phase === "running" || sending;
  const profileHorizon = profile.status === "ok" ? profile.data.profile.horizon_days : null;

  return (
    <Card>
      <CardHeader>
        <CardTitle>Get a suggestion</CardTitle>
        <CardDescription>Uses your saved profile and holdings. Leave a field empty to use the default.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <Explain>
          The as-of date is the day you pretend to be on: only data up to that day is used, never anything later. Pick a day that has a stored debate to see the full
          result without a model call.
        </Explain>
        <form onSubmit={start} className="space-y-4" aria-label="Start a suggestion">
          <div className="grid gap-4 sm:grid-cols-3">
            <Field label="As-of date" htmlFor="s-asof" hint="Empty = the newest day in the snapshot.">
              <Select id="s-asof" value={asOf} onChange={(e) => setAsOf(e.target.value)} disabled={running}>
                <option value="">Newest day</option>
                {dates.status === "ok" && dates.data.map((d) => <option key={d} value={d}>{d}</option>)}
              </Select>
            </Field>
            <Field label="Horizon" htmlFor="s-horizon" hint={profileHorizon ? `Empty = your profile's ${profileHorizon} days.` : undefined}>
              <Select id="s-horizon" value={horizon} onChange={(e) => setHorizon(e.target.value)} disabled={running}>
                <option value="">From my profile</option>
                <option value="1">1 trading day</option>
                <option value="2">2 trading days</option>
                <option value="5">5 trading days</option>
              </Select>
            </Field>
            <Field label="Most debates" htmlFor="s-debates" hint="Each new debate is a model call.">
              <Select id="s-debates" value={maxDebates} onChange={(e) => setMaxDebates(e.target.value)} disabled={running}>
                <option value="">Default</option>
                {[0, 1, 2, 3, 5].map((n) => (
                  <option key={n} value={n}>{n}</option>
                ))}
              </Select>
            </Field>
          </div>
          {stored.status === "ok" && stored.data.length > 0 && (
            <div className="space-y-1.5">
              <p className="text-xs text-muted-foreground">Stored debates (pick one to fill the date and horizon):</p>
              <div className="flex flex-wrap gap-2">
                {Array.from(new Map(stored.data.map((r) => [`${r.ticker}|${r.as_of}|${r.horizon_days}`, r])).values()).map((r) => (
                  <Button
                    key={r.run_id}
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={running}
                    onClick={() => {
                      setAsOf(r.as_of);
                      setHorizon(String(r.horizon_days));
                    }}
                  >
                    {r.ticker} · {r.as_of} · {r.horizon_days} d
                  </Button>
                ))}
              </div>
            </div>
          )}
          <Button type="submit" disabled={running}>
            {running ? "Working…" : "Start"}
          </Button>
        </form>

        {run.phase === "running" && <JobProgress job={run.job} />}
        {run.phase === "error" && (
          <div className="space-y-2">
            <ErrorState message={run.message} title="The suggestion could not be made" />
            {run.job?.resets_at && <p className="text-sm text-muted-foreground">The model quota resets at {utcDateTime(run.job.resets_at)}.</p>}
            {run.job?.suggestion_id && (
              <Link href={`/suggestions/${run.job.suggestion_id}`} className="text-sm text-primary hover:underline">
                A suggestion was still built from the stored debates: open it
              </Link>
            )}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function PastSuggestions() {
  const [state, reload] = useAsync(() => getSuggestions(20), []);
  return (
    <Card>
      <CardHeader>
        <CardTitle>Earlier suggestions</CardTitle>
        <CardDescription>Stored in the backend database.</CardDescription>
      </CardHeader>
      <CardContent>
        <AsyncView
          state={state}
          onRetry={reload}
          loadingLabel="Loading earlier suggestions…"
          errorTitle="Earlier suggestions could not be loaded"
          isEmpty={(d) => d.suggestions.length === 0}
          empty={<EmptyState title="No suggestions yet">Start one above.</EmptyState>}
        >
          {(d) => (
            <ul className="divide-y">
              {d.suggestions.map((s) => (
                <li key={s.suggestion_id} className="flex flex-wrap items-center justify-between gap-2 py-3 text-sm">
                  <div>
                    <Link href={`/suggestions/${s.suggestion_id}`} className="font-medium text-primary hover:underline">
                      As of {s.as_of}, {s.horizon_days} day{s.horizon_days === 1 ? "" : "s"}
                    </Link>
                    <p className="text-muted-foreground">
                      {Object.entries(s.actions).map(([t, a]) => `${t} ${a}`).join(" · ") || "no stocks"}
                    </p>
                  </div>
                  <span className="text-xs text-muted-foreground">
                    {s.outcome_recorded ? "outcome recorded" : "outcome not yet recorded"} · made {s.created_at.slice(0, 10)}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </AsyncView>
      </CardContent>
    </Card>
  );
}

export function SuggestionsScreen() {
  return (
    <div className="space-y-6">
      <StartForm />
      <PastSuggestions />
    </div>
  );
}

export function StoredSuggestion({ id }: { id: string }) {
  const [state, reload] = useAsync(() => getSuggestion(id), [id]);
  return (
    <AsyncView state={state} onRetry={reload} loadingLabel="Loading the suggestion…" errorTitle="This suggestion could not be loaded">
      {(d) => <SuggestionView s={d.suggestion} />}
    </AsyncView>
  );
}
