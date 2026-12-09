# Advisor layer: business logic plan (draft for review, 2026-12-08)

Status: plan only, nothing built. Written from the backend code on branch main (525ab91) and the pilot runs of 2026-12-08.
Scope: PSX stocks only, decision support and paper trading, not financial advice. The AI warning stays on every screen.
Priority (Shahzeb, 2026-12-08): faithful and accurate answers first; time second, but no question should take an unreasonable time.

## 1. Principles

1. **Numbers come from code, never from a model.** Every number shown (weights, trade sizes, fees, ranges, scores) is computed by code from dated data
   and carries its evidence id. A model may only (a) argue bull / bear / judge on evidence, as today, and (b) write the explanation of options the code built.
2. **Every recommendation has a trace.** Each option lists the rules that produced it ("TRIM: OGDC is 34 % of the portfolio, the cap for your risk level is 20 %"),
   the scorecard items and debate runs it rests on, and the data snapshot hash. Rule-based reasons are faithful by construction.
3. **The faithfulness layer is used where a model speaks.** The debate keeps L0-L2. The advisor's explanation gets its own checks (section 6).
4. **Do no harm on weak evidence.** If the debate abstained, was contested, or scored below the faithfulness threshold, the advisor only offers "keep" or
   risk-reducing tweaks (trim an oversized position, diversify). It never recommends a full exit or a new buy on weak evidence.
5. **No look-ahead** (as of the question date), ranges with fees, "some picks will lose", capital-gains tax not modelled (said on screen).
6. **Everything is stored and tracked** (suggestion tables and the outcome tracker exist), so the advice can be graded later against what happened.

## 2. How other stocks are judged: the stock scorecard (no model)

Each stock gets a scorecard per day, computed by code from the data layer. It is cheap (seconds for the whole universe), so it replaces running the
faithfulness debate on every stock. Each component is stored as a dated evidence item (for example `OGDC-SCORE-2026-09-30`), so the debate and the
explanation can cite it and the grounding check can verify its numbers deterministically.

| Family | Metrics (what advisors use) | Data needed | Available now? |
|---|---|---|---|
| Risk | volatility 20/60/250 days (annualised), downside deviation, max drawdown 1 year, 5-day historical VaR and CVaR (95 %), beta to KSE-100 | daily prices; KSE-100 series for beta | prices yes; KSE-100 series not in the central database |
| Liquidity | 20-day median traded value (PKR), share of low-volume days, days at the price limit, order size vs daily value | prices, volume | yes |
| Trend | 1/3/6/12-month returns, 12-minus-1-month momentum, price vs 50 and 200-day averages | prices | yes (10 years of prices) |
| Income | trailing 12-month dividend yield, payouts in the last 3 years, payout consistency | dividend announcements, financial results | partly (announcements; image-only PDFs lose detail) |
| Quality / growth | EPS growth year on year, profit after tax trend, margin trend, earnings stability | financial results rows | partly (results table covers about 6 months; report passages exist) |
| Value | P/E, P/B, market cap | EPS (results) plus book value and shares outstanding | P/E roughly; P/B and market cap need fundamentals (psxdata has them, loader not verified) |
| Events | material announcements in the last 30 days (quantised signal cards, docs/qual-quantization.md), upcoming board meeting / results, closed period | announcements | yes for announcements; signal cards are empty on the Mizan bridge today |
| Data quality | stale price, few non-price items, image-only announcements, bonus / split break | all | yes |
| Shariah | in the KMI All-Share Islamic index or not | the public constituent list | no (needs a loader) |

**Portfolio-fit metrics** (depend on the user, computed at question time): correlation with each holding, sector weight after the trade, marginal
contribution to portfolio volatility, weight vs the cap of the user's risk level, lot size and minimum trade.

**From metrics to a score.**
- Each metric is turned into a percentile within the universe (and within the sector, shown side by side), so no unit dominates.
- Family scores are averages of their metrics. The overall score is a weighted sum whose weights depend on the user's goal:
  - preserve capital: risk 40, liquidity 20, quality 20, income 20
  - income: income 40, quality 25, risk 20, liquidity 15
  - growth: trend 30, quality 30, value 15, risk 15, liquidity 10
  - balanced: equal weights
  (starting values, team to confirm, stored as settings, never tuned on test outcomes).
- The score is a **fit score, not a return forecast**. Whether it predicts anything is measured, not assumed: an information-coefficient backtest
  (score at month start vs next-month return, on the 10 years of prices) is reported as it comes out, with sample size.
- Hard screens before scoring (exist in `app/portfolio/builder.py`): stale price, at the daily limit, bonus/split break, no ATR, avoided sector,
  minimum liquidity, order too large for the 20-day median traded value; plus Shariah when the user asks.

## 3. The funnel (why this does not need a debate per stock)

| Step | Model? | Cost | When |
|---|---|---|---|
| Scorecards for every stock | no | seconds | nightly, or after each data refresh |
| Pre-run debates (L2) for the most-held and top-scored stocks | yes, local model | free, overnight | nightly |
| Screen + score + portfolio fit for this user | no | milliseconds | at question time |
| Debate the stock asked about and the top 2-3 candidates | yes | 0 if a stored run exists for (stock, date, horizon, level); about 3 min each with Codex otherwise | at question time |
| Options, sizes, fees, ranges | no | seconds | at question time |
| Explanation + its faithfulness checks | yes, one call | short | at question time |

A debate depends on (stock, as-of date, horizon, level), not on the user, and stored runs are already reused (`app/portfolio/debates.py`).
So the cost is at most one debate per stock per day, shared by all users.

## 4. Question 2, Analysis: from "hold or not" to an advisor's options

Input: the stock asked about (X), the user's holdings with weights and average cost (Supabase holdings), cash, risk level and goal (from the profile;
asked once if missing), horizon.

1. **Debate X** (existing pipeline, L2): direction, confidence, range, faithfulness composite, contested / abstained.
2. **Position check (no model):** weight of X, unrealised gain or loss, concentration (top holding, HHI), sector weight, X's scorecard vs its sector.
3. **Candidates:** score the universe for this user's goal, keep stocks that pass the screens and improve the portfolio (lower correlation with X and
   the holdings, sector cap respected). Take the top 3; debate the top 2 (stored runs first). A candidate is offered as a destination only if its
   debate is not "down", not contested, and its faithfulness composite is at or above the threshold (0.4 today). Otherwise it can appear only as
   "diversify, not debated", marked so.
4. **Options (rules, no model):**

   | X's debate | Options offered |
   |---|---|
   | down, confident, faithful | A exit and split into the top 2 candidates; B sell half and move it to the top candidate; C keep with a stop (ATR-based) |
   | abstain / contested / low faithfulness | A keep; B trim to the weight cap if X is over it; C move 10-20 % into the least-correlated candidate |
   | up, confident, faithful | A keep; B add up to the weight cap (with new funds or from the weakest holding) |

   Proportions between destinations: minimum-variance weights over the chosen stocks (from their 1-year daily covariance), capped by the weight cap
   and liquidity, rounded to PSX lots, cash reserve kept. Inverse volatility is the fallback when the covariance is unstable.
5. **Each option shows:** trades (lots, PKR, fees), weights before and after, portfolio volatility and 1-year historical drawdown before and after,
   income yield before and after, the 80 % range over the horizon from bootstrap (fees included), probability of a loss, and the trace (rules + ids).
6. **Recommended option:** the one with the best goal fit that respects "do no harm" (section 1, rule 4). The screen shows all options, never one answer.
7. **Follow-up questions** ("what if I add 100,000?", "only Shariah stocks") reuse the cached debates and scorecards and re-run steps 4-7 only: seconds.

## 5. Question 3, Portfolio advisor (new)

1. **Intake, as an advisor would ask** (stored on the profile, asked once, editable):
   goal (grow / income / preserve / a target amount by a date), horizon (under 1 year, 1-3, 3-5, over 5), risk questionnaire (8 questions exist),
   money needed soon and when, monthly contributions, constraints (Shariah only, sectors to avoid, maximum per stock), experience level,
   share of net worth in stocks (the app already holds all asset classes, so this is computed, not asked).
2. **Diagnosis (no model):** weights, sector mix, concentration, correlation clusters, portfolio volatility and drawdown from history, income yield,
   each holding's scorecard, rule breaches (over cap, too few holdings, illiquid, not Shariah when required).
3. **Targets from the risk level** (caps already in `app/portfolio/risk.py`): maximum weight per stock and sector, number of holdings, cash reserve.
4. **Three candidate portfolios:**
   - *Minimal change:* fix rule breaches only, fewest trades.
   - *Balanced:* optimise goal score minus a risk penalty under the caps, with a turnover limit to keep fees down.
   - *Goal-focused:* the same with the goal weights pushed further.
5. **Debate budget:** the 2 largest holdings and the proposed new buys, at most 5 debates, stored runs first. A buy needs a non-negative debate;
   a full sale of a holding needs a confident, faithful "down" or a rule breach.
6. **Simulate** each candidate (block bootstrap exists, `app/portfolio/simulate.py`): ranges over the horizon with fees, probability of a loss, drawdown.
7. **Explain, check, save.** Explanation with its checks (section 6); stored as a suggestion; the user can accept it to the paper portfolio; the
   outcome tracker grades it later.

Time: with pre-run debates, about 1-2 minutes. Worst case (5 new Codex debates) about 15 minutes, run as a background job with progress
(`app/portfolio/jobs.py` exists). MAX_DEBATES caps it.

## 6. Faithfulness and accountability additions

- **Scorecards as evidence items** with ids, so claims about them are checked deterministically (exact numbers, dates).
- **Explanation checks:** every number in the advisor's text must equal a number the code produced (deterministic); every claim cites an id
  (grounding, L1 model-judged on the cited items); no claim may contradict the option table. If the text fails, the screen shows a template
  explanation built from the trace instead, and says so.
- **Advice counterfactual (no model):** rebuild the options with X's debate removed or flipped. If the recommended option does not change, the
  advice did not depend on the debate, and the screen says so. This tells the user how much the AI part mattered.
- **Determinism:** the same inputs give the same options (code); only the explanation text can vary. Tested.
- **Outcome tracking:** every option (including "keep") is graded after the horizon, after fees, so the report can compare "followed the advice"
  with "kept as is".

## 7. How we will measure it (for the report)

- Options vs "keep": realised return and drawdown after fees over the horizon, per option type, with sample size.
- Range calibration: share of realised outcomes inside the 80 % range (target about 80 %).
- Risk promises: did the recommended portfolio's realised volatility fall as the diagnosis said it would?
- Scorecard backtest: information coefficient of the score, with sample size, reported as it comes out.
- Explanation faithfulness: share of explanations that pass the checks; share of numbers verified.
- Advice counterfactual rate: how often the recommended option depends on the debate.
- Time per question (stopwatch and logged seconds), debates per question, stored-run reuse rate.

## 8. Data gaps (Isam, central database)

1. More tickers: the database has 6 stocks, so "alternatives" today means the other 5. Prices for the KSE-100 constituents are the main need
   (scorecards need only prices); announcements only for stocks that reach a shortlist.
2. The KSE-100 index series (beta, market context).
3. Shariah index constituents (KMI All-Share), dated.
4. Fundamentals (book value, shares outstanding) for P/B and market cap; psxdata may provide them (not verified).
5. A refresh schedule, so scorecards and debates are recomputed nightly.

## 9. Build phases (prompts for Shahzeb's Claude Code, written after this plan is approved)

1. Portfolio builder reads the central database (today `/suggest` reads the local snapshot; not checked on the database).
2. Scorecard module, evidence items, tests, and the IC backtest.
3. Options generator and Question 2 integration (API, then Flutter).
4. Intake, diagnosis and candidate portfolios for Question 3 (API, then Flutter).
5. Advisor explanation with its checks and the advice counterfactual.
6. Nightly job: scorecards and pre-run debates with the local model.
7. Evaluation: extend the testkit with section 7.

## 10. Open choices for the team

- The goal weights in section 2 and the faithfulness threshold for offering a candidate (0.4 today).
- Whether Shariah-only is the default (the app's onboarding asks; `islamic_only` defaults to true on profiles).
- How many options to show (3 proposed) and whether "recommended" is highlighted.
