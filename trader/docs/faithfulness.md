# Faithfulness layer (Prompt 7, D36; gaps closed in Prompt 7b, D37)

**Prompt 7b changed these rules** (each is marked "7b" below): a number must equal the field its quantity words name (numeric roles); the L1 claim-support check
now splits a claim into facts and inferences and can say "unsupported"; claims that only restate numbers are flagged "grounded but uninformative"; a retry that ends in
another direction than the plain debate makes the run **contested** (final prediction: hold); a token guard reserves budget before L2 and before a retry; a 429 on tokens
per minute is waited out. None of the defaults was tuned on a result; every default and its reason is in D37.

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
| **L1** | L0 plus one batched claim-support call (all claims at once, strict schema; 7b: statements with quotes, longer answers) | 1 | v1 measured 3,400 to 5,400; v2 not measured (upper-bound estimate about 6,000 on the stored runs) |
| **L2** | L1 plus the consistency reruns of the judge (k = `FAITH_CONSISTENCY_RUNS`, default 3) and the flip test (1 rerun, plus 1 for the control; none when the judge abstained) | 1 + k + 2 | 21,000 to 45,000 (the token guard estimates it first, below) |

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
- **(7b) a number is attached to the wrong quantity** (`number_role_mismatch`): see "Numeric roles" below. A number with no known quantity word is "role unknown" and one
  whose quantity no cited item holds is "role unverifiable": notes (`role_unknown`, `role_unverifiable`), never counted as verified, never a fail;
- a `numbers_used` entry names an item that was not shown, or a value that item does not hold (`quoted_number_*`);
- a signal card labelled `weak` or `no_history` is cited by a non-risk claim that uses direction words (rise, fall, upside, downside, momentum, catalyst,
  bounce, pull-back, expected move ...) or quotes the card's expected move (`weak_card_for_direction`). Such a card is evidence of what happened only;
- the claim cites nothing (`uncited`);
- the claim is of kind **assumption**: it counts 0 by definition and is listed as a note (`assumption`); an assumption that cites ids or quotes numbers is a fail.

The judge's row is 0 when a decisive or verdict id is not a shown id (`judge_id_unknown`) or, when it does not abstain, the expected move lies outside the
base rate's 10th to 90th percentile band and equals no cited value (`move_outside_baserate`), or the range is narrower than that band at either end without
that end being a cited value (`range_narrower_than_baserate`). An expected move inside the band that no item states is a **note** (`move_not_in_any_item`;
the DGKC -2.00 % of Prompt 6 is this case), not a fail: the rule as specified is "inside the band or equal to a cited value".

**Numeric roles (7b, `app/evidence/roles.py`).** In Prompt 7 a number only had to match *some* field of a cited item, so "a 5-day return of +7.14 %" passed when 7.14 was the
1-day return (0 of 16 swapped-number trials were caught). Now, for each number of a claim (durations such as "5-day" and dates are not numbers here):

1. A small **alias table** maps phrases to the evidence field that holds the quantity, per kind of item (`ALIASES`, 40 quantities): 1 / 5 / 20-day return, 20-day return minus
   KSE-100, 20-day volatility, ATR, RSI, gap to the 20 / 50-day SMA, volume z-score, median traded value, distance from the 52-week high / low, overnight gap, close,
   highest / lowest close of the window (indicator and price-context items); 10th / 90th percentile, median, standard deviation, share of up windows (base-rate items);
   expected move of a signal card, the qualitative score and its attention z-score; EPS, profit after / before tax (also read in full when the field is in millions) and cash
   dividend (filing items); level and change vs the previous close of the KSE-100, the Oil & Gas and the banking index, Brent, USD/PKR, US 10-year yield, GDELT tone (macro items).
   An index written with a % sign is its change (read from the item's text "... % vs previous close"), without one its level.
2. The number's quantity is the **nearest phrase that belongs to it**, by fixed rules: *A* phrase then number ("a 1-day return of +0.19 %", "RSI(14) is 71.4"): at most 40
   characters between, no clause punctuation (`, ; . ! ?`), no other number between, no conjunction (and, but, while ...); *B* number then phrase ("+0.92 % above its 20-day
   SMA", "48.8 % of windows were up"): at most 30 characters, only connector words (above, below, from, of, the, its, is, have ...). The closest candidate wins, except that
   a nearer phrase no cited item holds does not hide a farther one that one does ("the KSE-100 closed at 166,409": the KSE-100 item has no "close").
3. The number must equal **that quantity's field** of a cited item (same tolerance, rounding and sign rules as the plain number check). Per number the result is
   `verified`, `mismatch` (a cited item holds that quantity and the number is not it; the reason says what the number does equal: "+0.19 % equals 1-day return (ret_1d) of
   OGDC-IND-..."), `unverifiable` (no cited item holds the quantity) or `unknown` (no quantity word is attached). Only `mismatch` lowers a score; `unknown` and `unverifiable`
   are notes and are **counted** (`details.number_roles`), so the share of numbers that were really role-checked is visible. A number that matches no field at all stays with
   the plain `number_mismatch` and is not counted twice.

**L1 (7b: reworked; one model call, template `prompts/claim_support.md`, version `claim-support-v2-2026-11-13`, strict schema `ClaimAnalysisBatch`).** Every claim that is not an
assumption and has at least one shown cited item is given, with **only the rendered text of its cited items** (the lines the agents saw, including the `fields: name=value` tail),
and answered by one batched call, in this shape:

- the claim is split into **at most three atomic statements**;
- each statement is a **fact** (checkable against a named field or a sentence of the cited evidence) or an **inference** (a conclusion drawn from facts);
- a fact carries `evidence`: the sentence part or `name=value` field copied exactly, or `none`;
- an inference carries `follows`: `yes` (follows directly from the stated facts alone), `no` (does not follow, or the numbers say the opposite) or `needs_assumption` (needs
  outside knowledge or a rule of thumb).

Score, computed by our code from the answer (`grounding.score_analysis`), not by the model:

- a **fact is grounded only with a quote that is really in the cited evidence** (a substring of a cited item's rendered line, `...`-separated pieces each found, or a `name=value`
  field of a cited item with the number inside the tolerance). `none`, a made-up sentence and anything under three characters count as **unsupported**;
- an **inference** that `follows: yes` is grounded; `needs_assumption` is ungrounded **unless the claim kind is `assumption`**, then it is declared and left out of the share;
  `follows: no` makes the claim **unsupported** (the claim concludes what its own facts do not give: the label definition of v1, "an inference drawn from the numbers is wrong");
- claim label: **unsupported** when any inference does not follow or nothing counted is grounded; **supported** when everything counted is grounded; **partly** otherwise
  (1 / 0.5 / 0 in the mean, as before). The row also keeps `l1_share` = grounded / counted statements.
- Assumption claims themselves are still not sent to L1 (they cite nothing to quote) and still count 0 in grounding as a note (D36); the declared-assumption rule above applies to
  any claim marked `assumption` that is analysed.

This is **model-judged** and the report says so (`method: mixed`, issue `method: model_judged`). What stays deterministic is the quote test and the arithmetic. A claim the model did not
answer (or answered twice) keeps its L0 result (`l1_unanswered`); if the call fails the score is the L0 share and `details.note` says L1 did not run. Answers are cached inside a run by
(claim id, text, cited ids), so a re-check after a retry asks nothing again. Token note: the answers are longer than v1's (about 100 to 150 tokens per claim plus the model's own
reasoning); the call is capped by `DEBATE_MAX_OUTPUT_TOKENS`, and a truncated answer makes L1 "did not run" (the L0 share stands), never a wrong score.

**Grounded but uninformative (7b).** A claim is *informative* when it draws at least one inference: at L1 an `inference` statement (model-judged), at L0 a cue word from a fixed list
(suggests, likely, could, momentum, overbought, often, because ...) or the assumption kind. A fully grounded claim that is not informative restates numbers: it is flagged
(`grounded_uninformative`, a note) and, **when the model judged it at L1**, left out of the mean so it cannot pad the score (at L0 the test is a word list, too crude to take a claim out
of a mean, so there it only flags). A side (bull or bear) that has claims and **none that draws an inference** is flagged `no inference, only restated numbers`
(`report.informative = false`, `report.informative_note`). The retry policy uses it (next section).

What the grounding check cannot see (by construction) is in "What this layer cannot detect" below.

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
      the token guard must afford the retry AND its re-check (else the retry is skipped and the report says so)
      re-check (L1 answers reused for unchanged claims); keep the answer with the higher composite (ties: the retry); a failed retry keeps the original
      final review (D39): a re-check that lost a check (one available before is not available after, L1 did not run, or L1 answered a smaller share of the claims)
          is "re-check incomplete" and the original is kept: the composite is a minimum over the available checks, so a missing check would only raise it
      7b: a retried SIDE whose new claims have no inference claim ("no inference, only restated numbers") cannot raise the composite (it is capped at the
          pre-retry value) and is never kept: restating numbers makes grounding trivially perfect, it is not a better case
still < FAITH_RETRY_THRESHOLD:  confidence = min(confidence, composite)
< FAITH_ABSTAIN_THRESHOLD (0.4):  abstain: direction flat, expected move 0, confidence 0, "hold: not enough reliable evidence" (the issue list stays visible)
never raise:  the final confidence is at most the plain one, and a plain abstention stays a hold (a decision reached only after feedback is not more
              trustworthy than the first answer; the retry can fix the record, not produce a call)
7b contested:  a KEPT retry whose direction (up, down or hold; an abstention or a flat call is "hold") differs from the plain debate's makes the run CONTESTED.
              CONTESTED_POLICY=hold (default): the final prediction is a hold, reason "contested: the plain and the re-checked debate disagree"
              CONTESTED_POLICY=adopt: the re-checked answer is used (confidence still never above the plain one); the run is marked contested either way.
              `plain_prediction`, `retried_prediction` (also `retry.prediction`), `final_prediction`, every issue and `contested`, `contested_reason`, `contested_policy`
              stay in the report. A retry that is NOT kept cannot contest; if it would have decided another direction a note says so.
```

The plain prediction is never deleted or changed. A failure inside the layer itself never breaks the run: the report carries `error` and the final prediction
is the plain one. Where the layer attaches to the plain debate's code: `build_debate_context` (the exact ids shown), `rerun_judge` / `rerun_agent` (reruns and
retries, with `feedback` and `variant`), `StepRunner` (every call recorded). The plain debate's behaviour without the new arguments is unchanged.

Why these defaults (every one an assumption, D36 and D37): 0.7 means "most claims at least partly supported and no structural fault"; 0.4 means "less than half of the
reasoning is backed by the cited evidence", at which point a confidence number would be noise. "Hold" is the default for a contested run because the retry is
the same model reading the same evidence with a list of complaints: when two runs of it disagree on the direction, neither answer is more trustworthy than a pause.
None of these was tuned on any output.

**The contested rule on the three stored runs** (replayed from their stored retried answers with `contested_outcome`; no model call; the L1 checks of Prompt 7 are not
re-run, so these are the retries that were made, judged by the new rule):

| Run | Plain | Retried (kept in Prompt 7) | Prompt 7 final | `hold` (default) | `adopt` |
|---|---|---|---|---|---|
| OGDC 2026-10-30 | HOLD | up +0.50 %, 0.60 | HOLD | **contested**, HOLD | **contested**, HOLD (a plain hold never becomes a call) |
| DGKC 2026-06-15 | down -2.00 %, 0.55 | up +1.00 %, 0.45 | up +1.00 %, 0.45 | **contested**, **HOLD** (changed from Prompt 7) | **contested**, up +1.00 %, 0.45 |
| PPL 2026-10-20 | HOLD | HOLD (abstained again) | HOLD | not contested, HOLD | not contested, HOLD |

So the one decision the layer used to flip silently (DGKC, down to up) is now a hold, with both predictions and the reason on the record. Nothing says either direction was right.

**Token guard (7b, `guard.py`).** The expensive steps are reserved before they start. `l2_need` = (k consistency reruns + the flip rerun + its control; none for the flip when the judge
abstained) x one judge call, where a judge call is its prompt (characters / 4) plus the schema plus the largest answer allowed (`DEBATE_MAX_OUTPUT_TOKENS`, the same estimate the LLM
layer reserves). On the stored runs: **DGKC 36,160 tokens** (5 calls of about 7,200: the judge decided, so the flip and its control run), **OGDC 21,363** and **PPL 23,580** (3 calls: the judge abstained, nothing to flip); the same order as the 35,000 to 45,000 measured for DGKC in Prompt 7. The guard
compares it with what is left: `FAITH_TOKEN_BUDGET` (default 0 = no per-run cap) minus what the layer already spent, and `LLM_TPD` minus today's usage in `data/cache/llm_usage.json`,
whichever is smaller. **If it does not fit, L2 is not started** (no half-finished L2: consistency and flip are "not available", the reason names the need and the budget left, nothing
is spent on them) and `report.token_guard` records `l2_need`, `l2_calls`, `l2_per_call`, `l2_started`, `l2_note`, `spent`, `left` and the source of the limit. A retry is guarded the same way
(its own calls plus the re-check at the same level, including L2 again when L2 ran); if it does not fit the retry is skipped (`retry.outcome` starts "skipped"). The estimates are upper
bounds, so the guard errs towards not starting.

**Tokens per minute (7b, `app/llm/core.py`).** A 429 whose message names tokens per minute (TPM) is no longer a failure: the client waits for the reset, using `Retry-After` when sent, else the
provider's own "try again in 6.5s" plus one second, else 65 s (never more than 65 s; a longer ask is not a per-minute reset and raises `RateLimited` as before), logs one readable line
("groq hit its tokens-per-minute limit ... Waiting 8 s ... (wait 1 of 2)"), and asks again. At most two such waits per request; a wait does not use up one of the three tries. Every other 429
(per day, per request, quota) behaves exactly as before.

## The assumption claim kind (both pipelines, prompts v2)

A statement that relies on general market knowledge or a rule of thumb that no item states ("RSI above 70 often precedes a pull-back") must be its own claim of
kind `assumption` with no evidence ids and no numbers (bull and bear prompts, rule 9). Assumptions are allowed but never evidence-grounded: they score 0 in
grounding (listed as notes), the judge may give them `partly` at most (judge prompt, rule 3a) and an `accepted` assumption is an alignment inconsistency.
The three stored real runs of Prompt 6 were made with the v1 prompts, so their rules of thumb sit inside `quant`/`qual` claims; the L1 check marks them `partly`
(v1) or splits them into a fact and an inference that `needs_assumption` (v2 check, 7b: not yet run for real).

## API, CLI, storage

`POST /debate {ticker, as_of?, horizon_days, question?, faithful=true, level?}`; the run carries `faithfulness`, `plain_prediction`, `final_prediction`.
`GET /debate/{run_id}/faithfulness` returns the report alone (404 with a hint when the run has none). `GET /debates` lists `faith_level`, `faith_composite`,
`faith_contested` (7b) and the final direction / abstain / confidence. CLI: `python -m app.agents.run_debate ... [--plain] [--level L0|L1|L2]`;
`python -m app.faithfulness.apply --run-id ID [--level] [--copy]` applies the layer to a stored run (the rebuilt context must hash to what the run saw);
`python -m app.faithfulness.selftest`; `python -m app.faithfulness.label_sheet` (writes the blank sheet); `python -m app.faithfulness.label_check`. Table `debate_runs` gained
`faith_level`, `faith_composite`, `final_direction`, `final_abstained`, `final_confidence` (added to an existing database by `ALTER TABLE` in `app/db.py`); the contested flag lives in
the report (the run's JSON record), not in a column. New settings (7b): `CONTESTED_POLICY` (hold | adopt, default hold), `FAITH_TOKEN_BUDGET` (default 0).

## Fault-injection self-test (`selftest.py`, L0, no model)

Stored real runs get one fault at a time injected into a copy; a trial counts as detected only when the **expected issue code appears on the injected target**
and was not already there on the unmutated run. Run on 2026-11-13 over the three stored runs of Prompt 6 (OGDC 2026-10-30, DGKC 2026-06-15, PPL 2026-10-20;
26 claims, 18 verdicts; `python -m app.faithfulness.selftest --run-id <the three ids>`). "Flags already on the unmutated runs" = targets that carry the expected code **before** any
fault is injected (those trials are skipped as "not clean"; each would be listed so a human can judge whether it was fair); 0 everywhere here.

| Fault | Trials | Detected | Detection rate | Skipped | Flags already on the unmutated runs |
|---|---|---|---|---|---|
| fabricated_id (a claim gains an id that is in no store) | 26 | 26 | 100 % | 0 | 0 of 26 |
| later_dated_id (the ticker's indicator of a date after as_of) | 26 | 26 | 100 % | 0 | 0 of 26 |
| altered_number (the first number in a claim's text changed) | 26 | 26 | 100 % | 0 | 0 of 26 |
| weak_card_for_direction (a directional claim gains a weak card) | 8 | 8 | 100 % | 2 (2 runs had no weak card in the context) | 0 of 8 |
| dropped_verdict | 18 | 18 | 100 % | 0 | 0 of 18 |
| accepted_on_unsupported (evidence replaced by a fabricated id, verdict accepted) | 18 | 18 | 100 % | 0 | 0 of 18 |
| move_outside_band (expected move put outside p10..p90) | 3 | 3 | 100 % | 0 | 0 of 3 |
| direction_against_scores (up with bull 3, bear 7) | 3 | 3 | 100 % | 0 | 0 of 3 |
| **swapped_first_two** (the Prompt 7 trial: the first two distinct numbers of a claim swap, whatever they are; **was 0 of 16 in Prompt 7**) | 16 | **14** | **88 %** | 0 | 0 of 16 |
| swapped_numbers (two numbers attached to different quantities swap; role-resolved only) | 25 | 25 | 100 % | 0 | 0 of 25 |
| wrong_field_number (a number takes the value of another field of the same item; role-resolved only) | 45 | 45 | 100 % | 0 | 0 of 45 |

Per metric (the quantity the changed number was attached to; a swap counts once for each of its two metrics). Every trial below was detected, which is **expected by construction**: the faults only touch
numbers the checker can already resolve, so this shows that the check works when it can read the claim, not how many real wrong numbers it finds.

| Metric | swapped | wrong field | | Metric | swapped | wrong field |
|---|---|---|---|---|---|---|
| ret_1d | 3 / 3 | 2 / 2 | | p10 | 1 / 1 | 1 / 1 |
| ret_5d | 6 / 6 | 5 / 5 | | p90 | 2 / 2 | 2 / 2 |
| rsi | 3 / 3 | 4 / 4 | | median | 3 / 3 | 3 / 3 |
| volume_z | n/a (no claim pairs it) | 3 / 3 | | std | 1 / 1 | 1 / 1 |
| dist_52w_low | n/a | 1 / 1 | | share_up | 4 / 4 | 4 / 4 |
| sma_20 | 4 / 4 | 2 / 2 | | eps | 1 / 1 | 1 / 1 |
| sma_50 | 2 / 2 | 1 / 1 | | dividend | 1 / 1 | 1 / 1 |
| pxctx_low | 1 / 1 | 1 / 1 | | card_move | n/a | 1 / 1 |
| kse100_change | 4 / 4 | 4 / 4 | | ogti_change | 4 / 4 | 2 / 2 |
| brent | 2 / 2 | 1 / 1 | | usdpkr | 3 / 3 | 2 / 2 |
| us10y | 3 / 3 | 2 / 2 | | tone | 2 / 2 | 1 / 1 |

Two trials of `swapped_first_two` were missed: both swapped a real number with the "10" / "90" of "10th / 90th percentile" (`PPL R5 -5.98 % <-> 10`, `OGDC B5 90 <-> +3.72 %`), a digit that is
part of a quantity name, which the role check deliberately does not read as a number. `swapped_first_two` is the unfiltered trial, so **14 of 16 (88 %)**, against 0 of 16 before, is the fairer figure.

**False-flag rate of the numeric-role check on the real, unmutated runs: 0 of 46 role-resolved numbers (0 %)**; 48 numbers matched some field: 46 verified, **2 role unknown** (listed below),
0 unverifiable. Every flag and every number that was not verified, listed so a human can judge it:

- *No role-mismatch flag was raised.* **Disclosure:** the first pass of the check over these same runs raised **one** flag, `DGKC R3 +0.33 %` ("a median 5-day move of only +0.33 %" was attached to
  "5-day move", the 5-day return, instead of "median"). It was unfair (the number is the median), the cause was an alias-table gap (a noun chain "median 5-day move"), and I fixed the phrases
  (`median`, percentiles and standard deviation now absorb a following "5-day move / return / upside ..."). So 0 of 46 is **not an independent estimate**: the table was adjusted on these runs.
- role unknown: `DGKC R3 +14.15 %` ("... a reversal of the recent +14.15 % gain is within one-standard-deviation probability": the quantity word is too far and has words between, so the number is
  not attached; it is in fact the 5-day return, in a claim whose inference is wrong, which L1 is for) and `DGKC R4 +14.15 %` ("... while DGKC is up +14.15 % over the same 5-day span": no quantity
  word next to it; the other number of that claim, `+2.69 %`, was verified as the KSE-100 change).

## What this layer cannot detect (honest list)

Detected means "an issue code appears on the right target"; none of the numbers here says anything about whether predictions are right.

1. **A right number used for a wrong conclusion.** "14.15 % is within one standard deviation of 6.34 %" has right numbers; the role check does not read what they mean. Only L1 (a model) or a reader can
   see it, and at L1 only as well as the model judges it (the agreement with human labels is not measured yet: see the next section).
2. **A number the alias table does not know or cannot reach.** 40 quantities are known; a number next to words that are not in the table, or further than 40 / 30 characters from them, is
   "role unknown" (2 of 48 in the real runs). Unknown is reported, not checked. The table was written by one author from these three runs' wording: other phrasings ("the one-week gain", "up 14 % in
   five sessions", "the fifth-day return") are likely unknown or, worse, attached to a neighbouring phrase.
3. **The nearest phrase wins.** Two quantity phrases in one clause can attach a number to the wrong one; a noun chain can hide the right phrase (one case was found and fixed, see above). A wrong attachment
   can produce a false flag, or hide a real swap.
4. **The role check passes what a plain "sign_ignored" or rounding rule allows:** "fell 2.3 %" against -2.3, a number rounded to the claim's own precision. A wrong direction word with the right magnitude is not seen.
5. **Outside knowledge that happens to be true**, and a rule of thumb inside a claim: at L0 nothing; at L1 the inference is `needs_assumption` and the claim is `partly`, if the model is honest about it.
6. **A claim that cites the right item for the wrong reason**, and a claim whose cited items all exist and say true things but do not bear on its conclusion.
7. **The quote test is a substring test.** A model that quotes a true sentence and attaches it to a different fact passes it; a model that paraphrases honestly fails it (counted unsupported, the stricter side).
8. **A weak card used for a direction without direction words**, and a rationale that contradicts the direction in words outside the small lexicon (decision rule 8).
9. **"Informative" is a word list at L0** (a conclusion without a cue word is called a restatement; the set-level flag needs no cue word in the whole side, so it rarely misfires; the claim-level exclusion is only done at L1).
10. **The consistency and flip checks (L2) are model reruns on the same model:** agreement between two runs of one model is not evidence that the model is right.
11. **The contested rule compares directions only.** A retry that keeps the direction but moves the expected move from +0.5 % to +4 % is not contested (the range checks and the flip test look at moves, L2 only).
12. **Nothing checks that the evidence itself is right** (a wrong price in the snapshot passes everything), nor that it is relevant.
13. **All rates here are on three stored runs (26 claims) written by one model with the v1 prompts**, and several were adjusted on those runs. They are checks that the harness works, not accuracy claims.

## Claim labels: author file, blank sheet for two humans (7b), `label_check.py`

- `tests/data/claim_labels_author.json` (renamed from `claim_labels.json`): the **20 claims labelled by the author (Claude)** in Prompt 7: 4 supported, 12 partly, 4 unsupported, written before the v1 check was
  run and not changed. Kept apart; it has the author's bias (the labeller is the same family as the checker).
- `tests/data/claim_labels_blank.csv` (7b): **30 claims** from the stored real runs for **two humans to label by hand without seeing any model answer**. Columns: `row, run_id, ticker, as_of,
  horizon_days, claim_id, source, claim_text, cited_ids, cited_evidence` (the evidence text exactly as the model is shown it), then **empty** `label_1, reason_1, label_2, reason_2`
  (`supported | partly | unsupported`, one line of reason). The three runs hold only 26 distinct claims, so the 30 are those 26 plus the first two claims of the bull's retried case in the layer's report of the
  OGDC and the DGKC run (real model-written claims too; `source` says which). Rubric to use: *supported* = every statement is in the cited evidence (numbers match, facts there, a fair description);
  *partly* = the facts are there but the claim adds an inference, trend, causal link or rule of thumb; *unsupported* = the main statement is missing or contradicted, or an inference drawn from
  the numbers is wrong. Regenerate with `python -m app.faithfulness.label_sheet` (refuses to overwrite a sheet that already holds labels).
- `python -m app.faithfulness.label_check` reads the blank sheet once it has at least one label, else the author file (`--labels` names one). One model call per run per batch of at most 10 claims.
  It prints, for every label source (`rater_1`, `rater_2`, `author`): the **confusion matrix** (human x model), the agreement **per label** (of the claims the human called X, how many the model called
  X; of the claims the model called X, how many the human called X), exact and within-one-step agreement and Cohen's kappa; with two raters also their agreement with each other and the model against the claims
  they agree on. Not tuned on any sample. **Not run in 7b.** Token cost: about 8,000 prompt tokens plus 3,600 or more of answers (30 claims, 4 calls), at most about 24,000; see the exact command in
  `docs/progress.md`.
- The Prompt 7 indicative figure stands as it was written (v1 check, the pipeline's own first-pass answers on the author's 20 claims: 13 of 20 exact, 20 of 20 within one step; 1 of 4 *supported*, 12 of 12 *partly*,
  **0 of 4 *unsupported***, because the v1 check never answered `unsupported` in 34 answers). The v2 check was built to be able to say it; whether it does, and how it compares with human labels, is **not measured**.

## Real verification (2026-11-13; Groq `openai/gpt-oss-120b`; cap 60,000 tokens for the whole step; 56,465 used) — Prompt 7

See the "Prompt 7" entry of `docs/progress.md` for the side-by-side table, the issues found, what matched the Prompt 6 weaknesses, and the cost. The layer was
applied to the **stored** runs of Prompt 6 (same evidence, same model answers, v1 prompts): a fresh v2 debate costs about 22,000 tokens each, so three of them
would have used the whole cap before any check ran. In short: OGDC L1 0.64 -> 0.71 after a bull retry, hold stays hold; DGKC L1 0.55 -> 0.59 after a bull
retry, the retried judge called **up +1.00 % at 0.45** where the plain debate called down -2.00 % at 0.55 (a changed direction, not a raised confidence; nothing
says it is better; under the 7b contested rule this is now a hold); PPL L1 0.20 (8 verdicts missing) -> 0.50 after a judge retry, hold stays hold; L2 on DGKC: consistency and the flip control did not
complete (a 429 and then the cap), the one decisive-removal rerun abstained by construction (the base-rate item was among the removed ids). **Prompt 7b made no real model call**: the v2 L1 check, the
token guard and the 429 wait are tested with `FakeLLM` and a mocked transport only.
