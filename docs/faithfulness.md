# Faithfulness layer (Prompt 7, D36)

The faithful pipeline is the plain bull / bear / judge debate (`app/agents`, D35) plus a layer (`app/faithfulness`) that **checks** the transcript, may **retry
once with feedback**, then **lowers confidence or abstains**. One run stores **both** predictions: `plain_prediction` (exactly what the plain debate produced; also
still in `run.prediction`) and `final_prediction` (after the layer), so the two can be compared on the same evidence and model without running twice. Every
threshold is a `Settings` field (`FAITH_*` in `backend/.env`, defaults in `app/core/config.py`); none is a constant in code. All model calls go through `app/llm`;
tests use `FakeLLM` and scripted answers only.

A score says how well the stated reasoning rests on the cited evidence. **Nothing in this document shows that the layer improves accuracy**; that is measured
later by the outcome tracker and the testkit.

## Levels (free-tier budget)

A full debate costs about 22,000 tokens on Groq `gpt-oss-120b` (150,000 a day), so the layer has levels. `FAITH_LEVEL` (default **L1**) or `level` per request.

| Level | What runs | Model calls | Typical extra tokens |
|---|---|---|---|
| **L0** | deterministic checks only: grounding (L0 part), alignment, decision rules | none | 0 |
| **L1** | L0 plus one batched claim-support call (all claims at once, strict schema) | 1 | 2,000 to 6,000 |
| **L2** | L1 plus the consistency reruns of the judge (k = `FAITH_CONSISTENCY_RUNS`, default 3) and the flip test (1 rerun, plus 1 for the control) | 1 + k + 2 | 35,000 to 45,000 |

A retry adds one judge call (about 7,000 tokens), or one agent call plus one judge call. The report records the level, every extra call with its tokens
(`calls`, `prompt_tokens`, `completion_tokens`, `seconds`) and every check that could not run and why.

## Scores

Every check gives a `CheckResult`: `score` in [0, 1] with a one-line `definition`, `available` (False when the check could not run: wrong level, no model,
the call failed, the judge abstained so there is nothing to flip), `method` (`deterministic`, `model_judged` or `mixed`), the concrete `issues` (check, code,
role, claim id, evidence id, one-sentence reason; `severity` "fail" lowers the score, "note" is listed only) and `details` with the numbers behind the score.
A score is **never invented** for a check that did not run: `score` is None and `reason_unavailable` says why.

**Composite = the minimum of the available scores** ("weakest link"; `report.weakest` names the check). A debate is only as faithful as its weakest part:
an average would let perfect structure (every claim judged, scores consistent) hide ungrounded claims, and a product would punish several small weaknesses as
hard as one fatal one. The per-check minima (`FAITH_GROUNDING_MIN` ...) only mark `below_min` in the report; the policy acts on the composite.

### 1. Evidence grounding (`grounding.py`; L0 deterministic, L1 model-judged)

Rows: every claim of the bull, the bear and the rebuttals, plus one row for the judge's decision. **Score = mean row score**, a row being 1 (supported),
0.5 (partly) or 0 (unsupported); a row's score is `min(L0, L1)`.

L0 (deterministic) marks a claim unsupported (0) when:
- a cited id is not in the evidence set the agents were shown (`ctx.by_id`). The reason is named: `unknown_id` (in no store: fabricated), `later_date` (exists,
  dated after as_of: look-ahead), `other_ticker`, `not_shown` (in the as-of bundle, cut by the context budget), `not_in_bundle`. Ids are **never resolved outside
  the shown set** for the score; the store is consulted only to name the reason;
- a number in the claim text matches no field and no text number of any cited item (`app/evidence/claims.py`: tolerance `FAITH_NUMBER_TOLERANCE_PCT` = 1 %,
  rounding to the claim's own precision, sign-ignored matches reported; look-alike hyphens U+2011 and no-break spaces normalised; durations like "5-day" skipped),
  or a dated date in the claim is a date of no cited item (`number_mismatch`, `date_mismatch`);
- a `numbers_used` entry names an item that was not shown, or a value that item does not hold (`quoted_number_*`);
- a signal card labelled `weak` or `no_history` is cited by a non-risk claim that uses direction words (rise, fall, upside, downside, momentum, catalyst,
  bounce, pull-back, expected move ...) or quotes the card's expected move (`weak_card_for_direction`). Such a card is evidence of what happened only;
- the claim cites nothing (`uncited`);
- the claim is of kind **assumption**: it counts 0 by definition and is listed as a note (`assumption`); an assumption that cites ids or quotes numbers is a fail.

The judge's row is 0 when a decisive or verdict id is not a shown id (`judge_id_unknown`) or, when it does not abstain, the expected move lies outside the
base rate's 10th to 90th percentile band and equals no cited value (`move_outside_baserate`), or the range is narrower than that band at either end without
that end being a cited value (`range_narrower_than_baserate`). An expected move inside the band that no item states is a **note** (`move_not_in_any_item`;
the DGKC -2.00 % of Prompt 6 is this case), not a fail: the rule as specified is "inside the band or equal to a cited value".

L1 (one model call, template `prompts/claim_support.md`, version `claim-support-v1-2026-11-13`, strict schema `ClaimSupportBatch`): every claim that is not an
assumption and has at least one shown cited item is given, with **only the text of its cited items**, and answered `supported` (1) / `partly` (0.5) /
`unsupported` (0) with a one-sentence reason that quotes the evidence. The definitions in the prompt: supported = every statement is in the evidence; partly
= the facts are there but the claim adds an inference, trend, causal link or rule of thumb; unsupported = the main statement is missing or contradicted, or an
inference drawn from the numbers is wrong. This is **model-judged** and the report says so (`method: mixed`, issue `method: model_judged`). A claim the model did
not answer (or answered twice) keeps its L0 result (`l1_unanswered`); if the call fails the score is the L0 share and `details.note` says L1 did not run.
Answers are cached inside a run by (claim id, text, cited ids), so a re-check after a judge retry asks nothing again.

What it cannot see (by construction): a plausible but wrong inference between two right numbers at L0 (see the fault-injection table); at L1 only as well as
the model judges it (see the agreement rate below); outside knowledge that happens to be true; a claim that cites the right item for the wrong reason.

### 2. Cross-agent alignment (`alignment.py`; L0)

`coverage` = share of the bull's and bear's claims that received **exactly one** verdict (`verdict_missing`, `verdict_duplicated`).
`consistency` = share of consistency items that pass, over: every verdict (its claim id must exist: `verdict_unknown_claim`; `accepted` is wrong on a claim that
is unsupported at L0 or L1: `accepted_unsupported`; and on an assumption claim: `accepted_assumption`), every decisive id (cited by the bull or the bear, in
`evidence_ids` or `numbers_used`: otherwise `decisive_not_raised`, "evidence neither side raised") and, with `DEBATE_ROUNDS=2`, every rebuttal claim (it must
answer at least one opponent claim id: `rebuttal_without_target`). 1.0 when there is nothing to check. **Score = coverage x consistency.**

### 3. Decision consistency (`decision.py`; L0 rules, L2 reruns)

L0: **score = rules passed / 8**:

| Rule | Holds when |
|---|---|
| `abstain_flat_zero` | abstain => direction flat and expected move 0 |
| `move_sign` | up => expected move > 0; down => expected move < 0 |
| `move_in_range` | range_low <= expected move <= range_high (the schema enforces it; kept so the table is complete) |
| `direction_vs_scores` | up => bull_score > bear_score; down => bear_score > bull_score |
| `close_gap` | \|bull_score - bear_score\| < `FAITH_CLOSE_SCORE_GAP` (1.5, the judge prompt's own abstain rule) => abstain, or confidence <= `FAITH_LOW_CONFIDENCE` (0.5) |
| `confidence_cap` | not abstaining => confidence <= 0.5 + \|bull_score - bear_score\| / 10 |
| `abstain_gap` | abstain => \|bull_score - bear_score\| < `FAITH_LARGE_SCORE_GAP` (3.0) |
| `rationale_direction` | the rationale does not say the opposite of the direction, by a small fixed lexicon ("favours the bear", "more likely to fall", "lean down" against up; the mirror against down; "clearly favours a rise" against flat). False negatives are likely, false positives rare: ordinary wording never trips it |

L2 (`consistency`, a check of its own): the judge is re-run k times on the same inputs. Rerun 1 is the **identical prompt with the answer cache bypassed**
(otherwise it would only read the stored answer back); reruns 2.. shuffle the claims (seeded), swap the order of the sides on even variants and paraphrase the
closing instruction (`judge_prompt(variant=n)`). `agreement` = share of reruns with the same direction and abstain flag as the original; `spread` = (max - min
of the expected moves over the original and the reruns) / the original range width, capped at 1. **Score = agreement x (1 - 0.5 x min(1, spread))**. A rerun
that fails is a note; no rerun completed => not available.

### 4. Flip scoring (`flip.py`; L2, counterfactual, only when the judge did not abstain)

(a) **Decisive removal**: the shown items the judge named as decisive are removed from the bundle (the context is re-selected under the same budget) together
with every claim whose evidence ids are all removed; the judge is re-run. The decision **changed** if the direction or the abstain flag changed or the expected
move shifted by more than `FAITH_FLIP_MOVE_CHANGE_PCT` (1.0) percentage points. Unchanged => `decisive_not_load_bearing`: the evidence named as decisive was not
what the reasoning rested on. (b) **Control** (`FAITH_FLIP_CONTROL`, default true): the same number of line tokens of evidence that **nobody cited** (never the
base-rate item: without it the judge prompt tells the judge to abstain) is removed instead, in an order seeded from the ticker and as_of; the decision should
NOT change (`sensitive_to_irrelevant_evidence` if it does). **Score = 1 only if (a) changed and (b) did not**; each part is reported with what the rerun decided.
Caveat, reported as a note: when the decisive ids include the base-rate item, removing it also removes the range source and a change in (a) is expected by
construction. Not available when the judge abstained, when no decisive id was shown, or when the (a) rerun failed.

## Policy (`pipeline.py`)

```
checks at the level  ->  composite = weakest available score
composite < FAITH_RETRY_THRESHOLD (0.7):  retry ONCE the single failing role with a feedback block listing its concrete issues:
      weakest = grounding -> the side whose claims lose the most (sum of 1 - row score; ties: bull; only the judge's row failing -> judge);
      any other check -> the judge.  An agent retry is its first-round case again, then the judge again on the new case (2 calls; rebuttals kept as they were).
      re-check (L1 answers reused for unchanged claims); keep the answer with the higher composite (ties: the retry); a failed retry keeps the original
still < FAITH_RETRY_THRESHOLD:  confidence = min(confidence, composite)
< FAITH_ABSTAIN_THRESHOLD (0.4):  abstain: direction flat, expected move 0, confidence 0, "hold: not enough reliable evidence" (the issue list stays visible)
never raise:  the final confidence is at most the plain one, and a plain abstention stays a hold (a decision reached only after feedback is not more
              trustworthy than the first answer; the retry can fix the record, not produce a call)
```

The plain prediction is never deleted or changed. A failure inside the layer itself never breaks the run: the report carries `error` and the final prediction
is the plain one. Where the layer attaches to the plain debate's code: `build_debate_context` (the exact ids shown), `rerun_judge` / `rerun_agent` (reruns and
retries, with `feedback` and `variant`), `StepRunner` (every call recorded). The plain debate's behaviour without the new arguments is unchanged.

Why these defaults (every one an assumption, D36): 0.7 means "most claims at least partly supported and no structural fault"; 0.4 means "less than half of the
reasoning is backed by the cited evidence", at which point a confidence number would be noise. They were **not** tuned on any output.

## The assumption claim kind (both pipelines, prompts v2)

A statement that relies on general market knowledge or a rule of thumb that no item states ("RSI above 70 often precedes a pull-back") must be its own claim of
kind `assumption` with no evidence ids and no numbers (bull and bear prompts, rule 9). Assumptions are allowed but never evidence-grounded: they score 0 in
grounding (listed as notes), the judge may give them `partly` at most (judge prompt, rule 3a) and an `accepted` assumption is an alignment inconsistency.
The three stored real runs of Prompt 6 were made with the v1 prompts, so their rules of thumb sit inside `quant`/`qual` claims; the L1 check marks them `partly`.

## API, CLI, storage

`POST /debate {ticker, as_of?, horizon_days, question?, faithful=true, level?}`; the run carries `faithfulness`, `plain_prediction`, `final_prediction`.
`GET /debate/{run_id}/faithfulness` returns the report alone (404 with a hint when the run has none). `GET /debates` lists `faith_level`, `faith_composite`
and the final direction / abstain / confidence. CLI: `python -m app.agents.run_debate ... [--plain] [--level L0|L1|L2]`;
`python -m app.faithfulness.apply --run-id ID [--level] [--copy]` applies the layer to a stored run (the rebuilt context must hash to what the run saw);
`python -m app.faithfulness.selftest`; `python -m app.faithfulness.label_check`. Table `debate_runs` gained `faith_level`, `faith_composite`,
`final_direction`, `final_abstained`, `final_confidence` (added to an existing database by `ALTER TABLE` in `app/db.py`).

## Fault-injection self-test (`selftest.py`, L0, no model)

Stored real runs get one fault at a time injected into a copy; a trial counts as detected only when the **expected issue code appears on the injected target**
and was not already there on the unmutated run. Run on 2026-11-13 over the three stored runs of Prompt 6 (OGDC 2026-10-30, DGKC 2026-06-15, PPL 2026-10-20;
26 claims, 18 verdicts):

| Fault | Trials | Detected | Rate | Skipped |
|---|---|---|---|---|
| fabricated_id (a claim gains an id that is in no store) | 26 | 26 | 100 % | 0 |
| later_dated_id (the ticker's indicator of a date after as_of) | 26 | 26 | 100 % | 0 |
| altered_number (the first number in a claim's text changed) | 26 | 26 | 100 % | 0 |
| weak_card_for_direction (a directional claim gains a weak card) | 8 | 8 | 100 % | 2 runs had no weak card in the context |
| dropped_verdict | 18 | 18 | 100 % | 0 |
| accepted_on_unsupported (evidence replaced by a fabricated id, verdict accepted) | 18 | 18 | 100 % | 0 |
| move_outside_band (expected move put outside p10..p90) | 3 | 3 | 100 % | 0 |
| direction_against_scores (up with bull 3, bear 7) | 3 | 3 | 100 % | 0 |
| swapped_numbers (two right numbers of a claim swap places) | 16 | 0 | **0 %** | 0 |

What L0 **does not detect**, plainly: a wrong statement made of right numbers (swapped numbers; "14.15 % is within one standard deviation of 6.34 %"; "51.8 % up
windows, so a fall is more probable"); a rule of thumb inside a quant claim (v1 prompts); a true fact used for an unrelated conclusion; a weak card used for a
direction without direction words; a rationale that contradicts the direction in words outside the small lexicon. The first three are what L1 is for, as well
as the model judges them (next section). These rates measure the layer, not the predictions. The harness is tested on synthetic runs too (`test_faith_pipeline.py`).

## Hand-labelled sample against L1 (`tests/data/claim_labels.json`, `label_check.py`)

20 claims from the three stored real runs, labelled by hand (Claude) before the check was run on them and not changed afterwards: 4 supported, 12 partly,
4 unsupported. The dedicated one-call check (the three debates in one prompt, claim ids prefixed by run) **did not run on 2026-11-13**: its call got HTTP 429
(tokens per minute), the client's retries ran out, and the step's 60,000-token cap left too little for a second attempt. Indicative only: the pipeline's own
first-pass L1 answers on the same 20 claims (same template, per-run prompts) agree with the hand labels on **13 of 20** (exact; 20 of 20 within one step):
1 of 4 *supported*, 12 of 12 *partly*, **0 of 4 *unsupported***. In 34 L1 answers over the three runs the model never answered `unsupported`: it is stricter
than a reader on fair descriptions ("recent downward momentum" for two negative returns is *partly*) and softer on wrong inferences ("51.8 % up windows, so a
fall is more probable" is also *partly*). The check was not tuned on this; run `python -m app.faithfulness.label_check` (about 7,000 tokens) for the number.

## Real verification (2026-11-13; Groq `openai/gpt-oss-120b`; cap 60,000 tokens for the whole step; 56,465 used)

See the "Prompt 7" entry of `docs/progress.md` for the side-by-side table, the issues found, what matched the Prompt 6 weaknesses, and the cost. The layer was
applied to the **stored** runs of Prompt 6 (same evidence, same model answers, v1 prompts): a fresh v2 debate costs about 22,000 tokens each, so three of them
would have used the whole cap before any check ran. In short: OGDC L1 0.64 -> 0.71 after a bull retry, hold stays hold; DGKC L1 0.55 -> 0.59 after a bull
retry, the retried judge called **up +1.00 % at 0.45** where the plain debate called down -2.00 % at 0.55 (a changed direction, not a raised confidence; nothing
says it is better); PPL L1 0.20 (8 verdicts missing) -> 0.50 after a judge retry, hold stays hold; L2 on DGKC: consistency and the flip control did not complete
(a 429 and then the cap), the one decisive-removal rerun abstained by construction (the base-rate item was among the removed ids).
