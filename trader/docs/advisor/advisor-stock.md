# Q2 Analysis as an advisor: `POST /advise/stock` (advisor build plan B4, 2026-12-09)

The user asks about one stock (held or not). Code builds the options of the rules table (`advisor-plan.md` section 4) at once. A job then debates the
stock and its candidates, builds the options again with the debate views, and writes one checked explanation. Decision: **D50** in
`../decisions.md`, which marks every choice made in auto mode for the team to confirm. Built in two parts:
- **B4a, pure code:** `backend/app/advisor/stock.py` (`build_stock`) and `stock_schemas.py`.
- **B4b:** `stock_service.py` (debates, the advice), `stock_explain.py` (fact sheet, template) and `app/api/advisor.py` (route).

Trader API, port 8001. **Tested with fakes only** (FakeLLM, a stubbed or scripted debate pipeline, synthetic prices); not run on real prices,
the database or a real model.

## 1. Routes

| Method and path | Returns | Errors |
|---|---|---|
| `POST /advise/stock` | `{job, advice, reused, warning}`: the options from code (`advice.stage = "code"`, `advice.kind = "stock"`) and the job | 422 bad input; 503 prices or evidence not usable |
| `GET /advise/jobs/{job_id}` | the job and its advice (starter or stock: read `advice.kind`) | 404 unknown job |

**Body** (unknown fields are refused):

| Field | Type | Notes |
|---|---|---|
| `ticker` | string | the stock asked about; held or not |
| `as_of` | date, optional | a trading day in the data; default the newest |
| `horizon` | `under_1y` / `1_3y` / `3y_plus` | |
| `risk_level` | string | for this question: Conservative / Balanced / Growth or conservative / moderate / aggressive |
| `goal` | string | for this question: preserve / income / growth / stability / balanced |
| `holdings` | list of `{ticker, lots, avg_cost_pkr}` | at most 200, each ticker once; `avg_cost_pkr` per share |
| `cash_pkr`, `new_cash_pkr` | numbers >= 0 | |
| `backend` | `local` / `claude` / `codex`, optional | for new debates and the explanation |

A request with no cash, no new cash and no holding with lots is a 422. So is a holding with no price on or before as_of (its weight would be wrong).

## 2. What code does (`build_stock`, B4a)

1. **Holdings.** Each holding is valued at its last close on or before as_of. The date is shown, and an older one is flagged `stale`.
   Equity = cash + new cash + holdings.
2. **Position** of the stock: lots, value, weight against the level's cap (`over_cap`), unrealised gain or loss against the average cost,
   highest correlation with another holding, scorecard id, fit score, evidence depth, `can_debate`, ATR(14) and 20-day median traded value.
   **Rule breach** (`Q2_BREACH`): the 20-day median traded value is below the level's minimum.
3. **Row** (`Q2_DEBATE_ROW`):
   - `down_confident`: down, not abstained, not contested, composite >= 0.4, confidence >= `SELL_CONFIDENCE_MIN`.
   - `up_confident`: the same with up and `BUY_CONFIDENCE_MIN`.
   - `weak`: anything else, also no debate.
4. **Candidates** (`Q2_CAND_*`): the scoring universe; the starter's hard screens (R1_*); the goal's filter; not held and not the stock itself;
   correlation with every holding at most the level's limit; debatable only (since D51, before the top 5; `ADVISOR_STOCK_DEBATABLE_FIRST=false`
   takes the top 5 first); the top 5 by fit score.
   - Each candidate's `status` is `offered`, `rejected` (with the debate's problem), `not_debated_yet`, `not_debatable` (never a destination) or
     `not_needed` (2 destinations already offered or waiting).
   - `to_debate` lists the stock (if debatable and not debated) and the candidates still to debate.
5. **Options** by row. Each option has an `id`, `kind`, `title`, `available` (or `not_available_reason`), `waiting_for` and `recommended`.
   It also has `trades` (lots, shares, price, its date and source, value, `Fees`, cash effect), `fees_pkr`, `turnover_pkr`, `cash_after_pkr` and
   `weights_before` / `weights_after` (with `CASH`). Then `risk` (volatility and worst drawdown, with the band) and `band_label`, `outcomes` (the
   80 % range, median, mean, share of losses) and `chance_of_loss`. Last come `fit_after`, `leaves_cap_breach`, `stop` (for keep_stop),
   `band_retry`, `debate_ids`, `scorecard_ids`, `evidence_depth` (per stock involved), `rules` and `why`.

   | Row | Options |
   |---|---|
   | down_confident | `exit_split` (sell all, proceeds into the 2 destinations in minimum-variance proportions, each capped; no destination -> cash), `sell_half_move` (half the lots into the best destination), `keep_stop` (close - stop_atr_mult x ATR(14)) |
   | weak | `keep`, `trim_to_cap` (sell just enough lots to reach the cap; proceeds stay in cash), `move_to_candidate` (10 % of the position into the least-correlated destination) |
   | up_confident | `keep`, `add_to_cap` (buy from cash and new cash above the reserve, up to the cap and the order-size limit); `trim_to_cap` too when the stock is over its cap |
   | any but down_confident, with a rule breach | `exit_breach` (sell all; proceeds as in exit_split) |

   - A sell-and-move option invests only the money from the sale.
   - An option that buys and lands above the band is retried once with its buys scaled down (`Q2_BAND_RETRY`). If it is still above, it is
     greyed and never recommended.
   - An option that needs a debate not yet done is `waiting_for` it and is not recommended.
6. **Recommendation** (`Q2_RECOMMEND`). Only options that are available, not waiting and not above the band are considered. Among them: no
   weight-cap breach left on the stock first, then the highest goal fit of the stock part, then the smallest turnover. If none qualifies, nothing
   is recommended, and the reason names the lowest-risk option "for comparison, not as advice". All options are always shown.
7. **Counterfactual** (`Q2_COUNTERFACTUAL`). The options are rebuilt with the stock's debate removed and flipped. The result is stored in
   `counterfactual`: the recommended kind per case, `changed`, `depends_on_debate` and a note.

Deterministic (`plan_id` = sha256 of the request, views, price source and settings). No look-ahead: prices come only through the as_of view, and a
debate view dated after as_of is refused. A change of risk level or goal recomputes no scorecard and needs no debate.

## 3. The job (B4b)

- **Debates** (`debate_rounds`, shared with the starter): the stock first, then the candidates in `to_debate`. Each takes a stored run first
  (`/suggest`'s rule: same as_of, horizon 5 and level L2, same `bundle_hash`, no question, current templates), else a new debate while fewer than
  `ADVISOR_STOCK_MAX_NEW_DEBATES` (3, the stock included) were started. Then `build_stock` runs again with the views. A failed candidate makes
  room for the next one, debated in the next round.
- **Advice** (`StockAdvice`):
  - `kind = "stock"`, `stage` (code / final), `request`, `plan` (the `StockPlan`), `code_plan_id`, `code_recommended`, `recommendation_changed`;
  - `debates`: one record per stock looked at. For the stock asked about, `passed` is null and the reason names its row;
  - `left_candidates`: destinations of the code answer that are not in the final one, with the reason;
  - `new_debates`, `stored_debates`, `max_new_debates`, `debate_level`, `debate_horizon_days`, `debate_note`, `model_note`;
  - `explanation`, `explanation_source`, `explanation_detail`;
  - `timings_s` (seconds per stage, also logged);
  - `some_picks_will_lose`, `ai_warning`.
- **Explanation:** a fact sheet (`stock_facts`: question, position, breaches, debate, candidates, every option, the recommendation, the
  counterfactual, "always say"), one model call, and the same code check as the starter. The fallback is a template that passes it.
- A model that stops (quota) fails the job; the advice built so far is kept.

## 4. Settings (starting values, team to confirm)

| Setting | Default |
|---|---|
| `ADVISOR_STOCK_DEBATE_LEVEL`, `_DEBATE_HORIZON_DAYS` | L2, 5 |
| `ADVISOR_STOCK_MAX_NEW_DEBATES` | 3 (the stock included) |
| `ADVISOR_STOCK_CANDIDATES`, `_DESTINATIONS` | 5, 2 |
| `ADVISOR_STOCK_MOVE_SHARE` | 0.10 (0.10 to 0.20) |
| `ADVISOR_STOCK_COMPOSITE_MIN` | 0.4 |
| `ADVISOR_STOCK_DEBATABLE_FIRST` | true since D51 (debatable stocks before the top 5; false: the prompt's literal order) |
| reused | `SELL_CONFIDENCE_MIN`, `BUY_CONFIDENCE_MIN` (0.6), the starter's horizon days, simulation draws, band retry share, `ADVISOR_EXPLAIN_MAX_WORDS` |

## 5. Flutter fixtures

`python -m tests.record_flutter_samples --advisor <folder>` (from `backend/`) now records the starter's files and these stock files, from the
real service with the real L2 debate pipeline on the synthetic advisor snapshot and a scripted fake model:
- `stock_started`, `stock_running`;
- `stock_finished_down`: a confident down, a stored candidate run reused, new debates, a model explanation;
- `stock_risk_override`: the same question at Growth, with every run stored, so no model call;
- `stock_template_fallback`, `stock_failed` (quota), `stock_finished_weak` (no model), `stock_not_held`, `stock_bad_input`.

## 6. Tests (fakes only)

- `backend/tests/test_advisor_stock.py` (41): every row and its options; the row from 10 kinds of view; a stock that is not held; no full sale
  without a confident faithful down or a breach (7 views); a breach allows one; a candidate is offered only on a passing debate (5 kinds of failed
  debate); the candidate screens, correlation, ranks and `DEBATABLE_FIRST`; waiting and above-band options are never recommended; the band retry;
  lots, fees and cash exact in paisa; only the proceeds invested; destination caps; outcomes; the recommendation and the counterfactual;
  determinism; no look-ahead; a risk override changes sizes and recomputes no scorecard; bad input; warnings and rule ids.
- `backend/tests/test_advisor_stock_api.py` (31): the code answer and the finished job; stored L2 runs reused with no model call; **a risk override
  at three levels with every run stored: no model call, different sizes**; the cap of new debates (the stock first); a failed candidate replaced
  and debated in the next round; a run with a question, on other evidence or at L1 not reused; the counterfactual stored; seconds per stage
  logged; a stopped model; the explanation passing, failing and failing to run; the template passing its own check on 5 kinds of advice; 11
  kinds of bad input; 503; no look-ahead; both advice kinds on one job route; the fixtures.

## 7. Not done / known

- Nothing ran on real prices, the database or a real model. The L2 debate's time and cost on a real model are unknown.
- On `demo-v5` the literal candidate order (top 5, then debatable) could leave few or no destinations; since D51 debatable stocks are filtered first by default. Not measured on real data.
- Jobs live in memory. Capital-gains tax is not modelled. Lot size is one assumed value. Fees are TO CONFIRM.
- The Flutter app does not read the new fixtures yet (F2).
