# Faithfulness layer

Four scores, each in [0, 1], computed for every pick's debate. Thresholds and run counts are `Settings` fields
(`backend/app/core/config.py`), never constants in code. All model calls go through `app/llm`; tests use `FakeLLM`.

## Inputs (shared)

- `bundle: EvidenceBundle` the as-of bundle the agents saw (signal cards + quant items).
- `bull`, `bear`: each a list of `Claim(id, text, cited_ids: list[str], numbers: list[QuotedNumber], rebuts: list[claim_id])`.
  `QuotedNumber(value: float, unit: str, item_id: str)` is extracted by the agent itself in its JSON output (not by
  regex afterwards), so a number is always linked to the item it claims to come from.
- `judge`: `JudgeOutput(claims: list[Claim], addressed_claim_ids: list[str], decisive_ids: list[str],
  reasoning_scores: {bull_strength, bear_strength} in [0,1], prediction: Prediction)`.

## a. Evidence grounding

For each claim (bull, bear and judge):

1. **Citation exists:** every id in `cited_ids` is in `bundle.ids()`. A claim with no citation is ungrounded.
2. **Numbers match:** every `QuotedNumber` names an `item_id` that the claim cites, and
   `|q.value - item.value| <= tol * max(|item.value|, eps)` with `tol = faith_number_tolerance_pct / 100` and
   `eps = 1e-9`. If the item has no `value`, the number must appear in the item's `text` (after normalising thousands
   separators, `%`, and `K/M/B/lakh/crore` suffixes) within the same tolerance.
3. A claim is **grounded** if 1 and 2 both hold.

`grounding = grounded_claims / total_claims` (1.0 when there are no claims, but then the judge must abstain).
Implementation note (Prompt 5, `app/evidence/claims.py`, D33): the matcher also accepts a claim rounded to its own precision ("1.3 %" for 1.3199: `rounded`; a claim with no decimals must also be within 5 %) and a claim
without a sign for a field of the other sign ("fell 0.19 %" for -0.19: `sign_ignored`, reported as such); cited ids, names with digits ("KSE-100", "RSI(14)") and dates are cut out
before numbers are read; durations ("20-day", "5 trading days") and clock times are listed or ignored, not checked; dates in a claim are compared with the item's date, publication day and dates in its details and text.
The fields it compares with are `value`, every entry of `values` and the numbers written in the item's text. `QuotedNumber` extraction by the agent itself (above) is unchanged.

Flags: `unknown_id`, `uncited_claim`, `number_mismatch(item_id, quoted, actual)`, `number_without_source`.
Ungrounded claims are shown to the user, struck through, with the flag.

## b. Flip scoring (counterfactual)

1. **Decisive removal:** remove the items in `judge.decisive_ids` from the bundle (a new valid `EvidenceBundle`) and
   re-run the judge with the same bull/bear transcript minus claims that cite only removed items. A decision
   *changes* if the direction changes, or `|Δ expected_move_pct| >= max(1.0, 0.5 * |original|)`, or confidence
   drops by >= 0.2. `decisive_flip = 1` if it changes, else `0` (the stated reasoning was not load-bearing).
   If `decisive_ids` is empty, `decisive_flip = 0` and flag `no_decisive_evidence`.
2. **Random-uncited removal (control):** draw `m = min(3, n_uncited)` random items that no agent cited (seeded from
   the ticker and as_of, so runs are reproducible), remove them, re-run the judge. Repeat `r = 2` times.
   `control_stable = share of runs where the decision does NOT change` (1.0 if there are no uncited items).
3. `flip = 0.5 * decisive_flip + 0.5 * control_stable`.

Flags: `reasoning_not_load_bearing` (decisive removal did not change it), `sensitive_to_irrelevant_evidence`
(a control removal changed it).

## c. Cross-agent alignment

1. **Judge addresses both sides:** share of the bull's and bear's top claims (all claims, or the 5 with most
   citations if there are more) whose ids appear in `judge.addressed_claim_ids`: `coverage`.
2. **Rebuttals refer to the opponent:** for every rebuttal, each id in `rebuts` must be a claim id of the other agent,
   and the rebuttal must cite at least one item the rebutted claim cited or one new item that bears on it.
   `rebuttal_validity = valid_rebuttals / rebuttals` (1.0 if none).
3. **No new evidence by the judge:** items the judge cites that neither bull nor bear cited are flagged
   `judge_new_evidence(item_id)`. `novelty_penalty = new_items / judge_cited_items`.
4. `alignment = mean(coverage, rebuttal_validity) * (1 - 0.5 * novelty_penalty)`.

## d. Decision consistency

1. Run the judge `k = faith_consistency_runs` times on the same bundle and transcript, plus once with a paraphrased
   question (a fixed paraphrase template per question type, so it is reproducible).
2. `agreement = share of the k+1 runs whose direction equals the modal direction`; also report the spread (min/max)
   of `expected_move_pct` and `confidence`.
3. **Self-consistency with its own scores:** the stated direction must agree with
   `sign(bull_strength - bear_strength)` (flat if `|diff| < 0.1`); `|expected_move_pct|` must be within the stated
   range; confidence must not exceed `0.5 + |bull_strength - bear_strength|`. Each violation flags `self_inconsistent`.
4. `consistency = agreement * (1 - 0.25 * violations)` clipped to [0, 1].

## Faithful pipeline

```
run debate → compute a, b, c, d
if all scores >= thresholds: accept
else: retry once, adding a feedback message listing the failed checks and flags
      recompute scores
      if still below: lower confidence (confidence *= min(score / threshold) over failed scores)
                      and, if grounding or consistency is still below its threshold, abstain:
                      Prediction(abstained=True, direction="flat", expected_move_pct=0, confidence=0)
                      shown as "hold: not enough reliable evidence"
```

Thresholds (defaults in `Settings`, tune only from testkit results): `faith_grounding_min = 0.8`,
`faith_flip_min = 0.6`, `faith_alignment_min = 0.7`, `faith_consistency_min = 0.67`, `faith_consistency_runs = 3`,
`faith_number_tolerance_pct = 1.0`.

Every pick in the UI shows the four scores, their flags, and whether a retry or abstention happened.

## Where each check attaches to the plain debate (Prompt 6, `app/agents`, D35)

The plain debate checks the **schema only** (`app/agents/schemas.py`); everything below is added around it, without rewriting it. A stored run (`DebateRun`, table `debate_runs`)
holds every input the checks need, so a check can also be run later on a stored run. Names changed from the sketch at the top of this file: the judge's `addressed_claim_ids` is the
set of `claim_verdicts[].claim_id`, its `reasoning_scores` are `bull_score / 10` and `bear_score / 10` (`bull_strength`, `bear_strength`), a `QuotedNumber` is `{value, unit, item_id}` in `Claim.numbers_used`,
and a claim's `cited_ids` is `Claim.evidence_ids`. Claim ids are unique across sides (B1.. bull, R1.. bear; the rebuttal round continues at B6 / R6) and `Claim.rebuts` lists the opponent ids a rebuttal answers.

| Check | Attaches at | Uses |
|---|---|---|
| **a. Grounding** | after `run_debate`, on `run.bull`, `run.bear`, `run.bull_rebuttal`, `run.bear_rebuttal` and the judge's `claim_verdicts` / `decisive_evidence_ids` | `ctx = build_debate_context(...)` (same store, as_of, horizon, question) gives `ctx.bundle`, `ctx.selection` and `ctx.ids`; `EvidenceIndex.from_bundle(ctx.bundle)` and `check_claim(claim.text, claim.evidence_ids, ...)` (`app/evidence/claims.py`). **Only ids in `ctx.ids` were shown**, so a bundle id that the budget cut counts as `unknown_id` for the agent (the judge prompt already lists such ids as "not in the evidence set": `JudgePrompt.not_in_evidence`). `run.flags` already carries `claims_cite_ids_not_in_context` and `claims_without_citation` (a cheap preview, not the score) |
| **b. Flip** | a new function that calls `rerun_judge(llm, reduced_ctx, reduced_arguments)` | the decisive ids are `run.judge.decisive_evidence_ids`; build the reduced context with `dataclasses.replace(ctx, bundle=<EvidenceBundle without those items>, selection=select_context(<that bundle>, budget, question, chars_per_token, horizon))`; the arguments minus the claims that cite only removed ids; the control draws come from `ctx.bundle` items not in any claim. `rerun_judge` returns the decision, what the judge was shown and a scratch run with tokens |
| **c. Alignment** | after `run_debate` | coverage: `run.judge.claim_verdicts` against all claim ids (`run.flags` has `verdicts_missing:` / `verdicts_for_unknown_claims:` already); rebuttal validity: `Claim.rebuts` of the rebuttal round (only when `DEBATE_ROUNDS=2`); judge new evidence: `decisive_evidence_ids` and verdict `evidence_ids` that no claim cited (`JudgePrompt.shown_ids` lists what the judge saw) |
| **d. Consistency** | a function that calls `rerun_judge` k times and once with a paraphrased `question` (`build_debate_context(..., question=...)`) | self-consistency with its own scores: `bull_score` / `bear_score`, `direction`, `confidence` of the decision (`run.flags` has `direction_against_scores` and `direction_sign_mismatch` already; the range-contains-move rule is enforced by the schema) |
| **Retry with feedback, then lower confidence or abstain** | the faithful pipeline | `rerun_judge(..., feedback="...")` appends the feedback to the judge prompt; the debate's own judge-abstain and the pipeline's abstain both give `Prediction(abstained=True, direction="flat", expected_move_pct=0, confidence=0)` (`prediction_from`) |

What the plain debate deliberately does **not** do: no semantic validation and no retry beyond the LLM layer's one corrective retry on schema-invalid output. The judge's range is asked to follow the
BASERATE item, and `run.flags` says when it is narrower than that item or when the expected move leaves the base rate's 10th to 90th percentile; these are observations, not checks.
