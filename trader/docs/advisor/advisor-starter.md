# Advisor starter portfolio: the rules as code (advisor build plan B3a, 2026-12-09)

Pure code: no model call, no route, no debate run. B3b adds the route `POST /advise/starter`, the debates of the picks (stored runs first) and
the checked explanation. Decision: **D47** in `../decisions.md`. Checked with **synthetic prices only**: no run on `demo-v5` or the central database,
no real model. Every value marked **team to confirm** is a starting value chosen in this task, stored as a setting, never tuned on outcomes.

## 1. Files

| File | What |
|---|---|
| `backend/app/advisor/starter.py` | `build_starter(request, data, debate_views=None)`: rules 1 to 7, the two variants, `validate_horizon_days`, `debate_problem` |
| `backend/app/advisor/starter_schemas.py` | `StarterRequest`, `DebateView`, `StarterPlan` and its parts, `RULES` (rule id -> one line), `SOME_PICKS_WILL_LOSE`, `AI_WARNING` (the trader's `NOTICE`) |
| `backend/app/advisor/weights.py` | minimum variance with a cap, capped-simplex projection, inverse volatility, annual volatility, max drawdown: **moved unchanged** from `scripts/advisor_calibration.py` (which now imports them), so there is one implementation |
| `backend/app/core/config.py`, `backend/.env.example` | the `ADVISOR_STARTER_*` settings (section 4) |
| `backend/tests/test_advisor_starter.py` | 47 tests on synthetic prices (section 6) |

Reused, not copied: `AdvisorData` (B1: prices cut at as_of, `can_debate`, `evidence_depth`, `lot_size`, the per-as_of `ScoreBook` cache),
`scorecard.rank` (B2: goal weights and the D46 percentile filters), the sector proxy (D46), `riskband.band_label` and `limits_for_level`,
`app/portfolio/risk.py` (`max_weight`, `max_stocks`, `cash_reserve`, `min_liquidity_pkr`, `max_correlation`), `fees.py` (`fees`, `side_pct`,
`round_trip_pct`, `NOT_MODELLED_TAX`), `simulate.py` (`simulate`, the block bootstrap), `sizing.round_down_to_lot`, `market.AsOfView` (`state`, the same
screens as the portfolio builder, and `daily_returns`).

## 2. Input and output

**`StarterRequest`:** `amount_pkr` (> 0), `risk_level` (backend names, or the app's Conservative / Balanced / Growth mapped by `to_risk_level`),
`goal` (preserve / income / growth / stability / balanced), `horizon` (`under_1y`, `1_3y`, `3y_plus`), `experience` (beginner / intermediate /
expert), `monthly_topup` (PKR, optional), `avoid` (tickers, optional), `as_of` (a trading day in the data).

**`debate_views`** (optional): ticker -> `DebateView(direction, confidence, contested, abstained, composite, run_id, as_of)`, supplied by the
caller. This module never runs a debate. A view dated after the request's as_of is refused (look-ahead). Added beyond the prompt: the optional
`as_of` of the view (for that check) and the direction `hold` (the debate summary's word; `flat` is the prediction's).

**`StarterPlan`** (pydantic, JSON-ready): `plan_id` (sha256 of the request, level, views, price source and the settings the rules read), `status`
(`preliminary` / `final` / `empty`), `final`, `to_debate`, `picks`, `n_positions_target`, `min_position_pkr`, `invested_pkr`, `total_fees_pkr`,
`cash_left_pkr` and `cash` (reserve / unallocated by the caps / lot rounding), `weights_method`, `risk` (volatility, worst 1-year drawdown,
window dates, source, `band` from `band_label`), `outcomes` (80 % range, median, mean, share of draws with a loss, days, draws, seed, window,
source, note), `tranches`, `swaps`, `skips`, `exclusions`, `scored_not_debated` (top 10) and `scored_not_debated_total`, `not_scored` (families
with no data and the goal's weight), `assumptions`, `notes`, `some_picks_will_lose`, `ai_warning`, `trace`, `rules`, `variants` (`safer`,
`riskier`), `variant_notes`.

Each **pick**: ticker, name (`universe.json`), rank, fit score, sector-proxy label, lots, lot size and its status (`assumed`), shares, price, price
date (= as_of), price source, value, the `Fees` of the purchase, cost (value + fees), target and final weight, highest correlation with another
pick, `why` (scorecard id `<T>-SCORE-<as_of>`, the rule ids, one sentence), evidence depth (B1), the debate view if any, and `status`
(`debated` / `not_yet_debated`).

## 3. The rules (each a rule id in the trace)

**Rule 1, candidates.**
1. `R1_UNIVERSE`: the scoring universe (at least `SCORING_MIN_DAYS` = 250 trading days to as_of). Others are listed in `exclusions` with
   the number of days, never picked.
2. Hard screens, from the as_of view as in the portfolio builder (`app/portfolio/builder.py`): `R1_AVOID` (avoid list), `R1_STALE` (no price
   on as_of itself: stricter than the scorecard's 5-day `stale_price` flag), `R1_LIMIT` (closed within `PRICE_LIMIT_NEAR_FRACTION` of the day's
   limit), `R1_BREAK` (a suspected bonus / split break in the last `HISTORY_LOOKBACK_DAYS`), `R1_LIQUIDITY` (20-day median traded value below the
   level's `min_liquidity_pkr`: 100 / 50 / 20 million PKR), `R1_ORDER_SIZE` (the largest order, `min(max_weight x amount, investable)`, above
   `LIQUIDITY_MAX_SHARE` = 5 % of that value), `R1_FEES` (round-trip fees above `ADVISOR_STARTER_MAX_FEE_SHARE_PCT` = 1 % of the value; with the
   default fees this removes stocks priced under about PKR 7.3, where the 0.03 PKR per-share minimum commission dominates). Every rule that
   would remove a stock is listed; the first one names the exclusion. The builder's "no ATR" screen is not used: a starter position has no stop.
3. `R1_GOAL_FILTER`: `rank()`'s goal filter (D46 percentile rule for stability and preserve; none for growth and balanced; income's filter is
   skipped for lack of dividend data, said in the trace).
4. `R1_DEBATABLE`: only `can_debate` stocks (the 25 of `universe.json`) go on. The others that passed are listed (best 10, setting) as "scored by
   code, not debated: never a pick", with the total count.

**Rule 2, ranking and diversification.** `R2_RANK`: the order of `rank()` (passed, fit score high first, ticker). The walk goes down that order
and takes a stock only if: `R2_GROUP_CAP` its sector-proxy group (D46, threshold 0.3 since the D46 follow-up) holds fewer than
`ADVISOR_STARTER_MAX_PER_GROUP` = 2 picks; `R2_CORRELATION` its correlation with **every** pick already taken is known (at least
`ADVISOR_STARTER_MIN_JOINT_DAYS` = 120 common return days) and at most the level's `max_correlation` (0.6 / 0.7 / 0.8), computed on raw daily
returns over the last 250 trading days to as_of (`AsOfView.daily_returns`: bonus / split days dropped); `R4_LOTS` one lot with fees fits under the
weight cap. Unknown correlation is treated as too high (careful choice). Every skip is in `skips` with the reason and the numbers.

**Rule 3, number of stocks.** `R3_POSITIONS`: `n = max(1, min(max_stocks, floor(amount x (1 - cash_reserve) / ADVISOR_STARTER_MIN_POSITION_PKR)))`.
The prompt asked for the minimum position from fees and lot size; **with the repo's fee schedule (D38) there is no fixed charge per order**, so
round-trip fees are about 0.41 % of the value at any size (prices above PKR 20) and the fee rule alone sets no PKR minimum. The fee rule is
therefore a per-stock screen (`R1_FEES`) and the PKR floor `ADVISOR_STARTER_MIN_POSITION_PKR` = **25,000 (team to confirm)** sets the minimum
position; one lot is checked per stock (rule 2). `R3_SMALL_AMOUNT`: when the amount, not the level, limits n; for n <= 2 a plain note says so.
Examples with the defaults: PKR 30,000 moderate -> 1 stock; 60,000 -> 2; 80,000 aggressive -> 3; 1,000,000 moderate -> 8; conservative -> 5.

**Rule 4, weights, cash, lots.** `R4_CASH_RESERVE`: the level's reserve (20 / 10 / 5 %) is never invested. `R4_WEIGHTS`: inside the invested part,
long-only **minimum variance** with the cap `max_weight / (1 - reserve)` on the joint daily returns of the picks (up to 250 days to as_of). The
covariance is **unstable** with fewer than 120 joint returns or a condition number above `ADVISOR_STARTER_MAX_COV_CONDITION` = 1e6; then
**inverse volatility**, projected onto the capped weights (equal weights if even that has too few returns). One pick: its cap. `R4_WEIGHT_CAP`: if
n x `max_weight` is below the investable share (always at conservative: 5 x 10 % < 80 %), every pick sits at the cap and the rest stays in cash,
shown as `unallocated_by_caps_pkr`. **Caps are never relaxed for small amounts** (careful choice; team to confirm), so a small amount keeps most
of its cash. `R4_LOTS`: each budget (rounded down to the paisa) buys whole lots, rounded down, with the buy fees of `fees.py` included; a pick that
cannot buy one lot is dropped and its money stays in cash. Cash left = amount - values - fees, exact in paisa (tested); it is split into reserve,
unallocated by the caps and lot rounding.

**Rule 5, beginners and top-ups.** `R5_BEGINNER_TIEBREAK`: beginners only; candidates whose fit scores are equal at the displayed precision (0.1)
are ordered by lower 250-day volatility, then higher 20-day median traded value (a tie-break only, as the prompt says). `R5_TRANCHES`: beginners
get `ADVISOR_STARTER_TRANCHES` = 3 tranches, `ADVISOR_STARTER_TRANCHE_WEEKS` = 2 weeks apart (weeks 0, 2, 4): each pick's lots are split as
evenly as possible (earlier tranches take the remainder), each tranche shows its lots, value, fees and cost at the closes of as_of, and the note
says it is a suggestion, not an order, with the reason. `R5_TOPUP`: a monthly top-up is shown for `ADVISOR_STARTER_TOPUP_MONTHS` = 3 months, in the
picks' current proportions, the level's reserve kept in cash, whole lots with fees, labelled indicative (prices will differ; re-check the picks).

**Rule 6, debates (optional input).** A would-be pick whose view is `down`, contested, abstained, or has a composite below
`ADVISOR_STARTER_COMPOSITE_MIN` = 0.4 (a missing composite counts as below) is not taken: the walk goes on to the next candidate
(`R6_DEBATE_SWAP`). The swap names the stock that entered the plan in its place (the walk is also run without the views; the stocks taken only with
them are the replacements, paired in rank order). `hold` / `flat` directions pass (the plan's list names only down). A pick with no view is
`not_yet_debated` (`R6_NOT_DEBATED`), `to_debate` lists it, and the plan is `preliminary`; with a passing view for every pick it is `final`
(`R6_DEBATED`). B3b: call once without views, debate `to_debate`, call again with the views (tested).

**Rule 7, output.** `R7_RISK_BAND`: the plan's weights (value / amount; cash at 0 %) held each day on the picks' joint daily returns (last 250
to as_of): annual volatility and worst drawdown, labelled with `band_label` for the level and goal (D45 bands). `R7_OUTCOMES`: `simulate.py`'s block
bootstrap (blocks of `SIM_BLOCK_DAYS` = 5, seed `SIM_SEED`, `ADVISOR_STARTER_SIM_DRAWS` = 2,000 draws) over the horizon's trading days
(`ADVISOR_STARTER_HORIZON_DAYS`: under 1 year 125, 1-3 years 250, 3+ years 250), P&L of the whole amount after buying fees now and selling fees
at the end, capital-gains tax not included: 10th to 90th percentile (the 80 % range), median, mean and the share of draws with a loss. **The
history used is 250 days, so 1-3 and 3+ years simulate one year and the note says so.** `R7_VARIANTS`: the same function at one level safer and
one riskier (no safer variant at conservative, no riskier at aggressive, said in `variant_notes`); variants have no variants of their own.

**Determinism and no look-ahead.** Everything is sorted; the bootstrap has a fixed seed; the plan holds no time stamp. Prices come only from
`AdvisorData` (frames cut at as_of) and the as_of view (`AsOfView` refuses later rows). Tested: the same inputs (and the frames in reverse order)
give the same plan; changing every price after as_of gives the same plan; a debate view dated after as_of is refused. Changing the risk level or the
goal reads the same `ScoreBook`: a test replaces the metric and percentile functions after the first plan and builds 9 more (3 levels x 3 goals,
with variants): no recomputation.

## 4. Settings (all starting values, team to confirm)

| Setting | Default | Used by |
|---|---|---|
| `ADVISOR_STARTER_MAX_FEE_SHARE_PCT` | 1.0 | R1_FEES |
| `ADVISOR_STARTER_MIN_POSITION_PKR` | 25,000 | R3 |
| `ADVISOR_STARTER_MAX_PER_GROUP` | 2 | R2_GROUP_CAP |
| `ADVISOR_STARTER_MIN_JOINT_DAYS` | 120 | R2_CORRELATION (unknown below it), R4_WEIGHTS (unstable below it) |
| `ADVISOR_STARTER_MAX_COV_CONDITION` | 1e6 | R4_WEIGHTS |
| `ADVISOR_STARTER_COMPOSITE_MIN` | 0.4 | R6 (the plan's threshold; the same value as `FAITH_ABSTAIN_THRESHOLD`) |
| `ADVISOR_STARTER_TRANCHES`, `_TRANCHE_WEEKS` | 3, 2 | R5_TRANCHES |
| `ADVISOR_STARTER_TOPUP_MONTHS` | 3 | R5_TOPUP |
| `ADVISOR_STARTER_SIM_DRAWS` | 2,000 | R7_OUTCOMES (memory grows with draws x days x stocks: about 160 MB at 250 days and 10 stocks; the builder's `SIM_DRAWS` 10,000 is for 1 to 5 days) |
| `ADVISOR_STARTER_HORIZON_DAYS` | 125 / 250 / 250 | R7_OUTCOMES (validated: the three horizons, 1 to 750 days) |
| `ADVISOR_STARTER_NOT_DEBATED_SHOWN` | 10 | scored_not_debated |

Also chosen in code: a tie at 0.1 points (rule 5), unknown correlation = skip, caps never relaxed, `hold` passes rule 6.

## 5. Measured (synthetic, dev laptop, 2026-12-09)

100 synthetic stocks of 800 days (25 debatable): scorebook 0.36 s once; a plan with its two variants (beginner, top-up, 3+ years) **1.9 s median,
2.1 s max** over 9 runs (3 levels x 3). Not measured on `demo-v5` or the database.

## 6. Tests (`backend/tests/test_advisor_starter.py`, 47, synthetic only)

Shape, dates and sources, warnings, no banned wording (`wording.banned_hits`); every trace id is a known rule and the main rules appear;
determinism (also with the frames reversed) and `plan_id`; no pick outside a custom debatable set at every level and goal (variants too);
short-history stock never picked; each hard screen (stale, limit, split, illiquid, cheap-stock fees, avoid) and order size; the liquidity minimum
follows the level; the stability filter; correlation cap (a twin skipped with the number); group cap (2 of 3 in one proxy group; 1 with the setting
at 1); number of stocks for 5 amounts / levels and the small-amount note; lots, fees and cash add up exactly in paisa for 4 amounts, caps and the
reserve hold, fees equal `fees.py`; minimum variance and the inverse-volatility fallback; every pick at the cap at conservative; lot size 100 and an
unaffordable lot; beginner tranches add up to the picks, weeks 0/2/4, not for experts; top-up tranches; the beginner tie-break order; swap on down,
contested, abstained, low and missing composite (the replacement is the newcomer); callable before and after debates (preliminary -> final);
`hold` passes; a view after as_of refused; band label equals `band_label`; outcome range ordered, 125 vs 250 days and the note; fees lower the
mean outcome; variants one level each side with different, ordered bands and none beyond the ends; no look-ahead (prices after as_of changed);
no scorebook or percentile recomputation across levels and goals; request validation; as_of not a trading day or after the data; horizon setting
validation; an empty plan when nothing passes; the calibration script and the starter share `weights.py`; no debate, model, faithfulness or
evidence-store import.

## 7. Left out / for B3b

- No route, job, debate run, explanation or Flutter fixture (B3b). B3b decides how debate views are built from `DebateSummary` (final direction,
  contested, composite, abstained from the final prediction).
- Not run on `demo-v5` or the database. With real data the conservative level's 100-million-PKR liquidity minimum and the debatable set of 25 may
  leave few candidates; measure before relying on it.
- Bootstrap beyond one year is not simulated (the history used is one year). Capital-gains tax not modelled. Lot size is one assumed value for
  every stock. Fees are TO CONFIRM.
- Caps are never relaxed for small amounts, so a small amount keeps much cash (team to confirm whether that is the wanted advice).
- No "reserve candidates" list for B3b to pre-debate (it can call the function again after swaps).
