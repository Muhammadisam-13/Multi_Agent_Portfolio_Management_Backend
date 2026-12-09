# Q3, the portfolio advisor: `POST /advise/portfolio` (advisor build plan B5; decision D52)

Reviews an existing portfolio. The code builds the review; the debates check the trades; the model writes only the explanation, which code checks.
Decision support and paper trading, not financial advice. Every reply carries the AI warning, and every review says that some picks will lose.
Built and tested with fakes only (synthetic prices, a stubbed debate pipeline, `FakeLLM`). **Nothing was run on real prices, the database or a real
model.**

Code: `backend/app/advisor/portfolio.py` (`build_portfolio`, pure code), `portfolio_schemas.py`, `portfolio_service.py` (the job's work),
`portfolio_explain.py` (the facts sheet, template and model call), routes in `backend/app/api/advisor.py`.
Tests: `backend/tests/test_advisor_portfolio.py` (49, pure code), `backend/tests/test_advisor_portfolio_api.py` (37, the routes and the fixtures).

## Route
| Method and path | What it does |
|---|---|
| `POST /advise/portfolio` | With an intake field missing: `{needs_intake: true, missing, questions, warning}`, no job, no model call. Otherwise the review from code at once (`advice.stage = "code"`, `kind = "portfolio"`) plus a job. |
| `GET /advise/jobs/{job_id}` | The job's status and stage, and the advice (the code answer while it runs, the final one when done). Shared with the starter and Q2. |
| `POST /advise/portfolio/{job_id}/check` | "Check these too": a new job (`kind = "portfolio_check"`) on a finished review that debates the trades left not yet fully checked, with the deep cap, and builds the review again. 404 unknown job; 409 still running, not a portfolio review, or nothing left to check. |

Request (`PortfolioIn`): `holdings` [{ticker, lots, avg_cost_pkr}] (max 200), `cash_pkr`, `new_cash_pkr`, `as_of` (default the newest trading day),
`horizon` (`under_1y` / `1_3y` / `3y_plus`), `risk_level` and `goal` for this review (they may differ from the profile's), `review`
(`interactive` / `deep`), `backend` (optional). Errors: 422 bad input (unknown risk level or goal, repeated ticker, a holding with no price, as_of
after the data or not a trading day); 503 prices not usable.

## Steps (rule ids in `PORTFOLIO_RULES`; every step is in the trace)
1. **P3_INTAKE.** Risk level, goal, horizon, and holdings with lots or cash are needed; otherwise the questions are returned.
2. **P3_HOLDINGS, P3_T0.** Every holding is valued at its last close on or before as_of (date and source shown). For each: scorecard id, weight
   against the level's cap, its share of the portfolio's risk, correlated pairs (the level's pairwise cap is the main guard), the sector proxy
   (labelled proxy, no trade on it), goal fit, the stored debate (L2, 5 days, reuse rule), evidence depth. Flags; only flagged holdings need attention.
3. **P3_BAND.** The portfolio's volatility and worst 1-year drawdown on the holdings' joint daily returns, against the band of the requested level and goal.
4. **Three candidates** under the turnover limit (**P3_TURNOVER**, 30 % of equity before the trades, buys and sales together; rule fixes first):
   - *minimal*: P3_BREACH_EXIT (illiquid holding sold in full), P3_TRIM_CAP, P3_PAIR_CAP, P3_BAND_SCALE (uniform trim when above the band);
   - *balanced*: the same, plus P3_DEBATE_SELL (half of a confident faithful 'down'), and buys of up to 2 new stocks in minimum-variance proportions;
   - *goal-focused*: the same, with a confident 'down' sold in full, P3_GOAL_MOVE (10 % out of holdings that fail the goal's filter), buys of up to 3
     new stocks in fit-tilted proportions.
5. **P3_DESTINATIONS, P3_BUY_DEBATE.** Buys go to new low-correlation candidates while the level's max_stocks leaves room, else to holdings that pass
   the goal filter and are under the cap. A stock is bought only on a passing debate; a stock that cannot be debated is never bought.
6. **P3_RANK_TRADES, P3_NOT_CHECKED.** Trades that need a debate are ranked by size. The job debates them largest first: stored runs first, then at
   most K new ones (3 interactive, 8 deep). A trade still waiting is "not yet fully checked": listed with its size, left out of the portfolio shown.
7. **P3_BAND_RETRY, P3_OUTCOMES.** Buys that push a candidate above its band are retried once, scaled down. Each candidate shows trades with lots and
   fees, turnover, cash after, new weights, band label, the 80 % bootstrap range and chance of a loss (fees included; not a forecast), debate ids,
   scorecard ids, evidence depth, the breaches it leaves.
8. **P3_RECOMMEND.** Do no harm: never above the band, never a waiting trade; fewest breaches left, then goal fit, then smallest turnover; none if all
   are above the band. A full sale needs a confident faithful 'down' or a rule breach.
9. **P3_COUNTERFACTUAL.** The candidates rebuilt with the holdings' debates removed and flipped; whether the recommendation changes is stored.

## The job
The holdings' stored runs (never a new debate to review a holding), the review with them, then `debate_rounds` (shared with the starter and Q2) on
`to_debate` with cap K, the review again with every view, then one explanation checked by code (numbers, dates, ids, wording) with a template
fallback (`explanation_source`). The advice also has `holding_debates`, `debates`, `left_trades`, `not_yet_checked`, `k`, `k_name`, `new_debates`,
`stored_debates`, `checks`, `recommendation_changed`, `timings_s` (logged on `uvicorn.error` as "seconds per stage").

## Settings (`ADVISOR_PORTFOLIO_*`, starting values, team to confirm)
`DEBATE_LEVEL` L2, `DEBATE_HORIZON_DAYS` 5, `K_INTERACTIVE` 3, `K_DEEP` 8, `TURNOVER_MAX` 0.30, `CANDIDATES` 5, `NEW_STOCKS`
{"balanced": 2, "goal_focused": 3}, `COMPOSITE_MIN` 0.4, `RISK_SHARE_MULT` 2.0.

## Measured (synthetic prices only)
- Code answer: about 0.2 to 0.3 s for 3 holdings and for 50 holdings (80 synthetic stocks x 600 days, after warm-up). The number of trades to
  debate does not grow with the number of holdings (5 and 50 holdings: K = 3 new debates each in the route test).
- Flutter fixtures: `python -m tests.record_flutter_samples --advisor <folder>` writes 11 `portfolio_*.json` files (real service, real L2 pipeline,
  synthetic advisor snapshot, scripted fake model). Written to the Flutter repo's `test/fixtures/advisor/`; nothing committed there.

## Not checked
- Anything on real prices, the database or a real model; the time and cost of K L2 debates on a real model; how many destinations `demo-v5` leaves;
  the HTTP route on real data.
- Counting new cash in the turnover limit means a large top-up is invested over more than one review (D52, to confirm).
- Capital-gains tax not modelled. Fees, lot size TO CONFIRM. Jobs live in memory.
