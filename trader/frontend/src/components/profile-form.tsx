"use client";

import { useState } from "react";
import { Lock } from "lucide-react";

import { Explain, PROFILE_SAVED_EVENT } from "@/components/experience";
import { Questionnaire, type QuestionnaireResult } from "@/components/questionnaire";
import { AsyncView, ErrorState } from "@/components/state-views";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Field, Input, Label, Select } from "@/components/ui/field";
import { getProfile, putProfile, readError } from "@/lib/api";
import { pct, pkr } from "@/lib/format";
import { applyDraft, draftFromProfile, SHARIAH_REASON, validateDraft, type ProfileDraft } from "@/lib/profile";
import type { Profile, ProfileOut, RiskParams } from "@/lib/types";
import { useAsync } from "@/lib/use-async";

function LevelSettings({ p }: { p: RiskParams }) {
  const rows: [string, string][] = [
    ["Largest share of your money in one stock", pct(p.max_weight * 100, 0)],
    ["Most stocks at once", String(p.max_stocks)],
    ["Stop-loss distance", `${p.stop_atr_mult} × the stock's usual daily range (ATR 14)`],
    ["Smallest daily trading value accepted", pkr(p.min_liquidity_pkr)],
    ["Cash kept back", pct(p.cash_reserve * 100, 0)],
    ["Largest share in one sector", pct(p.sector_max_weight * 100, 0)],
  ];
  return (
    <dl className="divide-y text-sm">
      {rows.map(([k, v]) => (
        <div key={k} className="flex items-baseline justify-between gap-4 py-1.5">
          <dt className="text-muted-foreground">{k}</dt>
          <dd className="text-right font-medium">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

function Form({ data }: { data: ProfileOut }) {
  const [draft, setDraft] = useState<ProfileDraft>(() => draftFromProfile(data.profile));
  const [answers, setAnswers] = useState<Record<string, number> | null>(data.profile.questionnaire_answers);
  const [errors, setErrors] = useState<ReturnType<typeof validateDraft>>({});
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const [params, setParams] = useState<RiskParams>(data.risk_params);

  const set = <K extends keyof ProfileDraft>(k: K, v: ProfileDraft[K]) => {
    setDraft((d) => ({ ...d, [k]: v }));
    setSaved(null);
  };

  function onQuestionnaire(r: QuestionnaireResult) {
    setAnswers(r.answers);
    setDraft((d) => ({ ...d, risk_level: r.score.level, experience_level: r.score.experience_level }));
    setParams(r.score.params);
    setSaved(null);
  }

  async function save(e: React.FormEvent) {
    e.preventDefault();
    const errs = validateDraft(draft);
    setErrors(errs);
    if (Object.keys(errs).length) return;
    setSaving(true);
    setSaveError(null);
    try {
      const body: Profile = { ...applyDraft(data.profile, draft), questionnaire_answers: answers };
      const out = await putProfile(body);
      setSaved(`Saved. Your risk level is ${out.profile.risk_level}.`);
      setParams(out.risk_params);
      window.dispatchEvent(new Event(PROFILE_SAVED_EVENT));
    } catch (err) {
      setSaveError(readError(err));
    } finally {
      setSaving(false);
    }
  }

  const fromQuestionnaire = answers !== null;

  return (
    <div className="space-y-8">
      <form onSubmit={save} noValidate className="space-y-6" aria-label="Profile">
        <Card>
          <CardHeader>
            <CardTitle>Your money and limits</CardTitle>
            <CardDescription>Amounts are in Pakistani rupees (PKR). The loss limits are shares of your capital.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-5">
            <Explain>
              Capital is the cash you could put into shares. The horizon is how many trading days you plan to hold. The target is what you hope to make after fees over
              that horizon: it is a goal, not a promise, and some picks will lose.
            </Explain>
            <div className="grid gap-5 sm:grid-cols-2">
              <Field label="Capital (PKR)" htmlFor="capital" error={errors.capital_pkr}>
                <Input id="capital" inputMode="decimal" value={draft.capital_pkr} onChange={(e) => set("capital_pkr", e.target.value)} aria-invalid={!!errors.capital_pkr} />
              </Field>
              <Field label="Horizon" htmlFor="horizon" hint="Trading days to hold. Daily data only: intraday is not supported.">
                <Select id="horizon" value={draft.horizon_days} onChange={(e) => set("horizon_days", e.target.value as ProfileDraft["horizon_days"])}>
                  <option value="1">1 trading day</option>
                  <option value="2">2 trading days</option>
                  <option value="5">5 trading days</option>
                </Select>
              </Field>
              <Field label="Target return after fees (%)" htmlFor="target" error={errors.target_return_pct} hint="What you aim for over the horizon. Not a promise.">
                <Input id="target" inputMode="decimal" value={draft.target_return_pct} onChange={(e) => set("target_return_pct", e.target.value)} aria-invalid={!!errors.target_return_pct} />
              </Field>
              <Field label="Most stocks at once" htmlFor="maxstocks" error={errors.max_stocks}>
                <Input id="maxstocks" inputMode="numeric" value={draft.max_stocks} onChange={(e) => set("max_stocks", e.target.value)} aria-invalid={!!errors.max_stocks} />
              </Field>
              <Field label="Most you accept to lose on one trade (% of capital)" htmlFor="losstrade" error={errors.max_loss_per_trade_pct} hint="Planned loss if the stop is hit.">
                <Input id="losstrade" inputMode="decimal" value={draft.max_loss_per_trade_pct} onChange={(e) => set("max_loss_per_trade_pct", e.target.value)} aria-invalid={!!errors.max_loss_per_trade_pct} />
              </Field>
              <Field label="Most you accept to lose in one day (% of capital)" htmlFor="lossday" error={errors.max_loss_per_day_pct} hint="All planned stop losses together.">
                <Input id="lossday" inputMode="decimal" value={draft.max_loss_per_day_pct} onChange={(e) => set("max_loss_per_day_pct", e.target.value)} aria-invalid={!!errors.max_loss_per_day_pct} />
              </Field>
              <Field
                label="Risk level"
                htmlFor="risk"
                hint={fromQuestionnaire ? "Set by your questionnaire answers. Clear them below to choose by hand." : "Choose by hand, or answer the questionnaire below."}
              >
                <Select id="risk" value={draft.risk_level} disabled={fromQuestionnaire} onChange={(e) => set("risk_level", e.target.value as ProfileDraft["risk_level"])}>
                  <option value="conservative">Conservative</option>
                  <option value="moderate">Moderate</option>
                  <option value="aggressive">Aggressive</option>
                </Select>
              </Field>
              <Field label="Experience" htmlFor="experience" hint="Changes how much the screens explain, never the numbers.">
                <Select id="experience" value={draft.experience_level} disabled={fromQuestionnaire} onChange={(e) => set("experience_level", e.target.value as ProfileDraft["experience_level"])}>
                  <option value="beginner">Beginner</option>
                  <option value="intermediate">Intermediate</option>
                  <option value="expert">Expert</option>
                </Select>
              </Field>
            </div>
            {fromQuestionnaire && (
              <Button type="button" variant="outline" size="sm" onClick={() => { setAnswers(null); setSaved(null); }}>
                Clear questionnaire answers
              </Button>
            )}

            <fieldset className="space-y-2">
              <legend className="text-sm font-medium">Sectors to avoid</legend>
              <div className="grid gap-2 sm:grid-cols-2">
                {data.sectors.map((s, i) => (
                  <label key={s} className="flex cursor-pointer items-center gap-2 text-sm" htmlFor={`sector-${i}`}>
                    <Checkbox
                      id={`sector-${i}`}
                      checked={draft.sectors_to_avoid.includes(s)}
                      onCheckedChange={(c) => set("sectors_to_avoid", c ? [...draft.sectors_to_avoid, s] : draft.sectors_to_avoid.filter((x) => x !== s))}
                    />
                    {s}
                  </label>
                ))}
              </div>
            </fieldset>

            <div className="space-y-1.5">
              <div className="flex items-center gap-2">
                <Checkbox id="shariah" checked={data.profile.shariah_only} disabled aria-describedby="shariah-reason" />
                <Label htmlFor="shariah" className="flex items-center gap-1.5 text-muted-foreground">
                  Shariah-compliant stocks only <Lock className="size-3.5" aria-hidden />
                  <Badge variant="outline">unavailable</Badge>
                </Label>
              </div>
              <p id="shariah-reason" className="text-xs text-muted-foreground">
                {SHARIAH_REASON}
              </p>
            </div>
          </CardContent>
        </Card>

        <div className="flex flex-wrap items-center gap-3">
          <Button type="submit" disabled={saving}>
            {saving ? "Saving…" : "Save profile"}
          </Button>
          {saved && (
            <span role="status" className="text-sm text-muted-foreground">
              {saved}
            </span>
          )}
        </div>
        {saveError && <ErrorState message={saveError} title="The profile was not saved" />}
      </form>

      <Questionnaire initialAnswers={data.profile.questionnaire_answers} onResult={onQuestionnaire} />

      <Card>
        <CardHeader>
          <CardTitle>What the {draft.risk_level} level sets</CardTitle>
          <CardDescription>Our own assumptions (docs/portfolio.md), used to size every suggestion.</CardDescription>
        </CardHeader>
        <CardContent>
          <LevelSettings p={params} />
        </CardContent>
      </Card>
    </div>
  );
}

export function ProfileScreen() {
  const [state, reload] = useAsync(getProfile, []);
  return (
    <AsyncView state={state} onRetry={reload} loadingLabel="Loading your profile…" errorTitle="Your profile could not be loaded">
      {(data) => <Form data={data} />}
    </AsyncView>
  );
}
