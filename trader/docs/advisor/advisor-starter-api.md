# Advisor starter route: `POST /advise/starter` (advisor build plan B3b, 2026-12-09)

The route turns the starter rules (`advisor-starter.md`) into a job. The answer from code comes at once. Then the picks are debated, the plan is built
again with the debate views, and one checked explanation is written. Decision: **D49** in `../decisions.md`. Code: `backend/app/api/advisor.py`
(routes, data, warm-up), `backend/app/advisor/starter_service.py` (debates, the advice), `backend/app/advisor/explain.py` (fact sheet, check,
template). Trader API, port 8001. **Tested with fakes only** (FakeLLM, a stubbed debate pipeline, synthetic prices); not run on real prices or
a real model.

## 1. Routes

| Method and path | Returns | Errors |
|---|---|---|
| `POST /advise/starter` | `{job, advice, reused, warning}`: the plan from code (`advice.stage = "code"`) and the job that continues it | 422 bad input; 503 prices or evidence not usable |
| `GET /advise/jobs/{job_id}` | `{job, advice, reused: null, warning}`: the code answer while the job runs, the final answer when it is done (also when it failed) | 404 unknown job (jobs are kept in memory until a restart) |
| `GET /advise/status` | `{warm_up: {status: off / running / done / failed, as_of, stocks, seconds, price_source, error}, warning}` | none |

Errors carry `detail`, a sentence the app can show. Every reply carries `warning`, the AI warning. Every plan carries `ai_warning` and
`some_picks_will_lose`. No request fetches anything from outside.

**Body of `POST /advise/starter`** (unknown fields are refused):

| Field | Type | Notes |
|---|---|---|
| `amount_pkr` | number > 0 | cash to invest |
| `risk_level` | string | the app's Conservative / Balanced / Growth, or conservative / moderate / aggressive |
| `goal` | string | preserve / income / growth / stability / balanced |
| `horizon` | `under_1y` / `1_3y` / `3y_plus` | |
| `experience` | `beginner` / `intermediate` / `expert` | |
| `as_of` | date, optional | a trading day in the data; default the newest. After the data, or not a trading day: 422 |
| `monthly_topup` | number >= 0, optional | |
| `avoid` | list of tickers, optional | at most 100 |
| `backend` | `local` / `claude` / `codex`, optional | model backend for new debates and the explanation |

The same request (all fields, the price source and the backend) sent while its job is running gets that job back with `reused: "running"`.

## 2. The job

`job`: `job_id`, `kind` = `starter`, `status` (queued / running / done / failed), `stage` (queued / debates / rebuild / explanation / done /
failed), `progress` (a sentence, for example "round 1: debate of FFC (2 of 8); new debates so far 1 of at most 3"), `step`, `total`, `error`,
`error_kind`, `resets_at`, `suggestion_id` (= the advice id = the job id). The advisor has its own worker, one job at a time, so a starter
never waits behind a `/suggest`.

What the job does (`run_debates_and_explain`):
1. **Debates, in rounds.** For each pick in `plan.to_debate` not yet looked at:
   - First, a stored run with `/suggest`'s reuse rule: the same as_of, `ADVISOR_STARTER_DEBATE_HORIZON_DAYS` (5) and
     `ADVISOR_STARTER_DEBATE_LEVEL` (L1); the same `bundle_hash` as the current evidence; no question; current templates.
   - Otherwise a new debate, while fewer than `ADVISOR_STARTER_MAX_NEW_DEBATES` (3) have been started and a model is set up.
   - Otherwise the pick stays "not yet debated", with the reason: the cap was reached, no model is set up, or the model stopped.
2. **Rebuild.** `build_starter` runs again with every view known. Rule 6 swaps a pick whose debate goes down, is contested, abstains or has a
   composite under 0.4. A replacement goes into the next round, so it is debated under the same cap. This repeats until nothing is left to
   look at.
3. **Explanation** (section 4).

If the model stops (quota, for example), the job ends `failed`, with `error`, `error_kind` and `resets_at`. The advice built so far is kept
and is in the reply.

## 3. The advice (`StarterAdvice`)

| Field | What |
|---|---|
| `advice_id`, `stage` | the job id; `code` (the first answer) or `final` |
| `request` | the request as understood (risk level mapped to the backend name, `as_of` resolved) |
| `plan` | the `StarterPlan` (`advisor-starter.md` section 2): `preliminary` while some pick has no passing debate, `final` when all have one |
| `code_plan_id` | the plan id of the first answer, built with no debate views |
| `debates` | one entry per stock looked at: `ticker`, `in_plan`, `source` (stored / new / none), `run_id`, `reason`, `level`, `horizon_days`, `direction`, `confidence`, `contested`, `abstained`, `composite`, `passed` (rule 6; null without a debate), `problem`, `link` (`/debate/{run_id}`) |
| `debated_picks` | picks of the final plan with a passing debate |
| `not_debated_picks` | `{ticker, reason}` for the other picks |
| `swaps` | every rule-6 swap: `ticker`, `rank`, `reason`, `run_id`, `replaced_by` (null: no candidate was left) |
| `left_plan` | `{ticker, rank, reason}`: every pick of the code plan that left the final plan **without** a swap (after a swap the weights change, so the minimum-position rule can choose other stocks) |
| `new_debates`, `stored_debates`, `max_new_debates` | counts and the cap |
| `debate_level`, `debate_horizon_days`, `debate_note` | the debate settings, and a note that a debate checks the evidence now, not the user's horizon |
| `model_note` | why no new debate was run, or that model calls were stopped |
| `explanation`, `explanation_source`, `explanation_detail` | section 4 |
| `timings_s` | `code`, `debates`, `explanation` |
| `some_picks_will_lose`, `ai_warning` | always present |

## 4. The explanation

- **Fact sheet** (`facts(plan)`): one line per part of the plan. The lines cover the plan, the not-recommended reason, the band swap and the
  cash held for volatility. Each pick gets its lots, weight, cost, fees, price and its date, fit score, scorecard id, evidence depth, and the
  debate run, direction and composite (or "not yet debated"). Then the swaps, cash, risk against the band, the 80 % outcome range and the share
  of losses. Last, what must always be said.
- **One model call** (`ExplanationReply {text, cited_ids}`, at most `ADVISOR_EXPLAIN_MAX_WORDS` = 120 words). The model is told to use only
  the sheet's numbers, dates and ids, to say first if the plan is not recommended or was swapped, and to say that some picks will lose money.
- **Code check** (`check`). Every id written or cited must be on the sheet; so must every date; and so must every number, rounded to the
  reply's own precision (15.85 may be written 15.8, 15.9 or 16). The text has no banned wording, is not empty and has at most 1.25 x the word
  limit.
- **Fallback.** If the call fails, the check fails, or no model is set up (`LLM_PROVIDER=fake`), the **template** built from the plan is used. It
  passes the same check (tested for plain, swapped, debated, not recommended, empty and small plans).
  - `explanation_source` is `model` or `template`.
  - `explanation_detail` has `check` (of the text shown), `model_check` (of a rejected reply), `model_error`, `provider`, `model`,
    `latency_ms` and `note`.

## 5. Warm-up and data

At startup the trader API computes, in a background thread, the newest as_of's scorebook and the indicators of every scored stock
(`ADVISOR_WARM_ON_START`). A failure is logged and shown in `/advise/status`; the API starts anyway. A request waits for a running warm-up for
at most `ADVISOR_WARM_WAIT_S` (120 s). The data the advisor reads (`advisor_data_for`) depends on the settings:
- With the database settings: `evidence.prices` (the MarketData of `/suggest`) and the Mizan store.
- With `EVIDENCE_SOURCE=mizan` on files: the price items of the same Mizan snapshot the debates read.
- Otherwise: the trader's own snapshot.

Measured on synthetic prices of the real shape (100 stocks x 2,479 days, dev laptop): first plan 2.86 s cold; warm-up 3.11 s, then the first
plan 0.15 s. Not measured on real data.

## 6. Settings (starting values, team to confirm)

| Setting | Default |
|---|---|
| `ADVISOR_STARTER_WEIGHTS` | min_variance / min_variance / inverse_vol (D49) |
| `ADVISOR_STARTER_VOL_RETRY`, `ADVISOR_STARTER_VOL_RETRY_SHARE` | true, 0.95 |
| `ADVISOR_WARM_ON_START`, `ADVISOR_WARM_WAIT_S` | true, 120 |
| `ADVISOR_STARTER_MAX_NEW_DEBATES` | 3 (0 to 10) |
| `ADVISOR_STARTER_DEBATE_LEVEL` | L1 |
| `ADVISOR_STARTER_DEBATE_HORIZON_DAYS` | 5 (1, 2 or 5) |
| `ADVISOR_EXPLAIN_MAX_WORDS` | 120 (30 to 400) |

## 7. Flutter fixtures

`python -m tests.record_flutter_samples --advisor <folder>` (from `backend/`) records the route's replies from the real service, using the real
data path, the real debate pipeline and store, and the real reuse check. It runs on a synthetic Mizan snapshot of 14 stocks
(`tests/advisor_fixtures.py`: 12 debatable, 2 not, one future-dated item that must never appear) with a scripted fake model. Bodies are uncut.
Each file is `{case, method, path, request, status, body}`.

Cases:
- `advise_status`, `advise_status_warm`;
- `starter_started`, `starter_running`;
- `starter_finished`: one stored run reused, new debates, a swap, a model explanation, and MCB in `left_plan`;
- `starter_template_fallback`: the model's explanation adds a number, so the template is used;
- `starter_failed`: quota, job failed, advice kept;
- `starter_bad_input`, `starter_as_of_after_data`, `starter_unknown_job`.

Written on 2026-12-09 to the Flutter repo's `test/fixtures/advisor/` (not committed there). `tests/test_advisor_starter_api.py` records them
into a temporary folder and checks them.

## 8. Tests

- `backend/tests/test_advisor_starter_api.py` covers:
  - the route: the code answer and the finished job; a running job and the reuse of a running job; 422 for 8 bad inputs; 404; 503;
  - debates: stored runs reused with no model call; the cap of 3, with stored runs not counted; the cap as a setting; a swap on down, contested,
    abstain and low composite, with its reason; the replacement debated in the next round; a run made with a question or on other evidence not
    reused; another date, horizon or level not used; a stopped model;
  - the explanation passing and failing on a made-up number, id or date or banned wording, and on a failed call;
  - no look-ahead: prices after as_of changed, and a debate dated after as_of;
  - the warm-up: no indicator is computed after it; the API warms in the background; a failed warm-up does not stop startup; the switch;
  - `left_plan`;
  - the fixtures.
- `backend/tests/test_advisor_explain.py` covers rounding, ids and dates, and the template passing for every kind of plan.

## 9. Not done / known

- Not run on real prices, the database, or a real model; the explanation's wording on a real model is unknown.
- Jobs and advice live in memory: a restart forgets them. New debate runs are stored like any other.
- The debates look 5 trading days ahead; the user's horizon is longer (the note says so).
- Q2 analysis and Q3 portfolio advice are B4 and later.
