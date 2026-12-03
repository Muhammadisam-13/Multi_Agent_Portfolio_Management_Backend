"use client";

import { useState } from "react";

import { Explain } from "@/components/experience";
import { AsyncView, ErrorState } from "@/components/state-views";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { getQuestionnaire, readError, scoreQuestionnaire } from "@/lib/api";
import { LEVEL_CUTOFFS, QUESTIONNAIRE_RULES } from "@/lib/profile";
import type { Question, QuestionnaireScore } from "@/lib/types";
import { useAsync } from "@/lib/use-async";

export type QuestionnaireResult = { answers: Record<string, number>; score: QuestionnaireScore };

function PointsTable({ questions, score }: { questions: Question[]; score: QuestionnaireScore }) {
  return (
    <table className="w-full text-sm">
      <caption className="sr-only">Points per question</caption>
      <thead>
        <tr className="border-b text-left text-xs text-muted-foreground">
          <th scope="col" className="py-1.5 pr-3 font-medium">Question</th>
          <th scope="col" className="py-1.5 text-right font-medium">Points (0 to 3)</th>
        </tr>
      </thead>
      <tbody className="divide-y">
        {questions.map((q) => (
          <tr key={q.id}>
            <td className="py-1.5 pr-3">{q.text}</td>
            <td className="py-1.5 text-right tabular-nums">{score.points[q.id]}</td>
          </tr>
        ))}
        <tr className="font-medium">
          <td className="py-1.5 pr-3">Total</td>
          <td className="py-1.5 text-right tabular-nums">
            {score.total} of {score.max_total}
          </td>
        </tr>
      </tbody>
    </table>
  );
}

/** How the total becomes a level: the cut-offs, the two override rules and the result for these answers. */
export function ScoreExplanation({ questions, score }: { questions: Question[]; score: QuestionnaireScore }) {
  return (
    <div className="space-y-4" data-testid="score-explanation">
      <PointsTable questions={questions} score={score} />
      <div className="space-y-1.5">
        <p className="text-sm font-medium">From points to level</p>
        <ul className="space-y-1 text-sm">
          {LEVEL_CUTOFFS.map((c) => (
            <li key={c.level} className="flex items-center gap-2">
              <Badge variant={c.level === score.level_by_total ? "default" : "outline"}>{c.level}</Badge>
              <span className="text-muted-foreground">
                {c.from} to {c.to} points
              </span>
            </li>
          ))}
        </ul>
        <p className="text-sm">
          Your total of {score.total} gives <strong>{score.level_by_total}</strong>
          {score.level !== score.level_by_total ? (
            <>
              , lowered to <strong>{score.level}</strong> by a rule below.
            </>
          ) : (
            <>. No rule changed it.</>
          )}
        </p>
      </div>
      <div className="space-y-1.5">
        <p className="text-sm font-medium">Rules that can only lower the level</p>
        <ul className="list-disc space-y-1 pl-5 text-sm text-muted-foreground">
          {QUESTIONNAIRE_RULES.map((r) => (
            <li key={r}>{r}</li>
          ))}
        </ul>
        {score.rules_applied.map((r) => (
          <p key={r} className="text-sm">
            <Badge variant="secondary">applied</Badge> {r}
          </p>
        ))}
      </div>
      {score.warnings.map((w) => (
        <p key={w} role="note" className="rounded-lg bg-muted px-3 py-2 text-sm">
          {w}
        </p>
      ))}
      <p className="text-sm">
        Experience reading: <strong>{score.experience_level}</strong> (the screens explain more to beginners).
      </p>
      <p className="text-xs text-muted-foreground">{score.note}</p>
    </div>
  );
}

export function Questionnaire({
  initialAnswers,
  onResult,
}: {
  initialAnswers: Record<string, number> | null;
  onResult: (result: QuestionnaireResult) => void;
}) {
  const [state, reload] = useAsync(getQuestionnaire, []);
  const [answers, setAnswers] = useState<Record<string, number>>(initialAnswers ?? {});
  const [score, setScore] = useState<QuestionnaireScore | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      const { score: s } = await scoreQuestionnaire(answers);
      setScore(s);
      onResult({ answers, score: s });
    } catch (err) {
      setError(readError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Risk questionnaire</CardTitle>
        <CardDescription>
          Eight questions. Each answer is worth 0 to 3 points; the total sets your risk level. The questions, points and cut-offs are our own assumptions, not a standard.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-6">
        <Explain>
          The risk level decides how much of your money one stock can take, how far the stop-loss sits from the price, and how much stays in cash. A cautious
          level means smaller positions and tighter stops.
        </Explain>
        <AsyncView state={state} onRetry={reload} loadingLabel="Loading the questions…" errorTitle="The questions could not be loaded">
          {(q) => {
            const allAnswered = q.questions.every((x) => answers[x.id] !== undefined);
            return (
              <>
                <ol className="space-y-5">
                  {q.questions.map((question, i) => (
                    <li key={question.id}>
                      <fieldset className="space-y-2">
                        <legend className="text-sm font-medium">
                          {i + 1}. {question.text}
                        </legend>
                        <div className="grid gap-1.5 sm:grid-cols-2">
                          {question.options.map((o) => (
                            <label
                              key={o.index}
                              className="flex cursor-pointer items-center gap-2 rounded-lg border px-3 py-2 text-sm has-checked:border-primary has-checked:bg-primary/5"
                            >
                              <input
                                type="radio"
                                name={question.id}
                                value={o.index}
                                checked={answers[question.id] === o.index}
                                onChange={() => setAnswers((a) => ({ ...a, [question.id]: o.index }))}
                                className="accent-[var(--primary)]"
                              />
                              {o.text}
                            </label>
                          ))}
                        </div>
                      </fieldset>
                    </li>
                  ))}
                </ol>
                <div className="flex flex-wrap items-center gap-3">
                  <Button onClick={submit} disabled={!allAnswered || busy}>
                    {busy ? "Scoring…" : "Score my answers"}
                  </Button>
                  {!allAnswered && <span className="text-sm text-muted-foreground">Answer all eight questions to score them.</span>}
                </div>
                {error && <ErrorState message={error} title="The answers could not be scored" />}
                {score && <ScoreExplanation questions={q.questions} score={score} />}
              </>
            );
          }}
        </AsyncView>
      </CardContent>
    </Card>
  );
}
