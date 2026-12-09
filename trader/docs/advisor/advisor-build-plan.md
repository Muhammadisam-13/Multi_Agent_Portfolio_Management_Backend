# Advisor build plan: setup + prompts (2026-12-09). Supersedes advisor-v1-current-data.md.

Three features on today's data (demo-v5: KSE-100 prices to 2026-12-08, 25 debatable stocks):
A. Starter portfolio at onboarding (new user with cash, no stocks): suggested, previewed, accepted into the account.
B. Q2 Analysis as an advisor (hold / sell / split / add, with the faithfulness layer).
C. Q3 Portfolio advisor for an existing portfolio.
Plus: "Load PSX demo stocks" for a demo account, and manual entry as today.

Testing rule for every prompt: FakeLLM / recorded replies / fake HTTP only. No Codex, Claude CLI or Ollama runs until prompt T (last).
Model for every build prompt: Opus 5.5, high effort. Setup checks: Sonnet 5.5, medium.

---------------------------------------------------------------------------------------------------------------------------------
## 0. Setup (do once, in this order)

### 0.1 Backend repo (Multi_Agent_Portfolio_Management_Backend). Main is 4e7c74e (Isam, demo-v5).
```powershell
cd <backend repo>
git status                 # must be clean; if not, commit or stash first
git checkout main
git pull                   # expect 4e7c74e at the top: git log --oneline -3
.venv\Scripts\Activate.ps1 # or venv\Scripts\..., whichever the repo uses
pip install -r requirements.txt
cd trader\backend; pip install -r requirements.txt; cd ..\..   # if trader has its own venv, activate that one for trader commands
```
Then Isam's .env switch (exactly as he sent):
- root `.env`: `MIZAN_SNAPSHOT=demo-v5`, `MIZAN_TICKERS_FILE=data/kse100_names.json`, `MIZAN_EVIDENCE_SOURCE=database`, `MIZAN_DATABASE_URL=<reader URL>`
- `trader\backend\.env`: `MIZAN_SNAPSHOT_NAME=demo-v5`, `EVIDENCE_SOURCE=mizan`, `MIZAN_EVIDENCE_SOURCE=database`, `MIZAN_DATABASE_URL=<same reader URL>`
Run Isam's check prompt in Claude Code (Sonnet, medium). Pass = `/health` demo-v5 with 19,754 items, `/tickers` 100, trader `/health` `mizan:demo-v5`, as_of 2026-12-08.
Both test suites must pass before any build prompt: `python -m pytest` at the root and in `trader\backend`.
The old branch feature/postgres-store is already merged in spirit (main has the database work); ignore it.

### 0.2 Flutter repo (Multi-Agent-Portfolio-Management). Main is 46ec89c (your PR #5 + Isam's Markets page).
```powershell
cd <flutter repo>
git status; git checkout main; git pull
flutter pub get; flutter analyze; flutter test
```
Open branch: `ui/warm-sage-editorial` (Aaiz, 2026-12-08, UI redesign, 13 files, not merged). It touches the theme and pages our
onboarding work will touch. **Ask Aaiz to open a PR into main and merge it before prompt F1**, or tell him to hold it until F1-F2 are merged.
Merging it first is better: our work then follows the new design and there is one conflict round, not two.
Then: `git checkout -b feature/advisor` (Flutter repo rule: feature branch, PR, teammate review; Claude never pushes).

### 0.3 Supabase (one project, both migrations through the SQL editor or the Supabase CLI)
- Still not applied: `supabase/migrations/20261205000005_model_backend_and_debates.sql` (saved debates, AI-models switch). Apply it now.
- F1 adds one more migration (onboarding answers, holding ticker, proposals). You apply it after F1, before testing Supabase mode.

### 0.4 How to run each prompt
Open Claude Code in the named repo, `/model` -> Opus 5.5, effort high, auto mode on. Paste the SHARED OPENING, then the prompt.
One prompt per session; after it ends, read its summary, check tests passed, then start the next. You push and open PRs yourself.

---------------------------------------------------------------------------------------------------------------------------------
## Shared opening (paste first in every session)

Read CLAUDE.md (and trader/CLAUDE.md in the backend), the docs it points to, and the Handoff/progress block. Then read the plan files I attach:
advisor-plan.md, advisor-plan-v2.md and this advisor-build-plan.md. Rules: never push; never read or print any .env or database URL; tests use fakes only
(FakeLLM, recorded replies, fake HTTP, fake Supabase gateway), no network and no real model; follow every hard rule in CLAUDE.md (no look-ahead,
ticker isolation, every number dated and sourced, AI warning on every suggestion, no guaranteed-profit wording, returns as averages with ranges, fees
included, "some picks will lose"); commit messages follow the repo rule (backend: no AI co-author trailer); small commits; run the test suites before
every commit; at the end update progress/status docs and the AI usage log and say plainly what was and was not checked. Stop and ask if something
needs scope beyond this prompt.

---------------------------------------------------------------------------------------------------------------------------------
## B1. Backend: data access and the two universes (backend repo)

1. Map what the portfolio builder, market data, debate and bridge read today (app/api/portfolio.py get_market, app/portfolio/market.py,
   app/data/universe.json, app/bridge/mizan.py) and whether demo-v5 reaches each. Write it in trader/docs.
2. Let the builder read daily prices for any KSE-100 ticker from evidence.prices through existing settings (reader URL, never printed), with the
   existing memory cache; files stay the default in tests. Nothing after as_of.
3. Two lists: SCORING universe (tickers with >= 250 trading days of prices) and DEBATE universe (universe.json, 25). Add `can_debate(t)` and
   `evidence_depth(t, as_of)` = full_text / titles_only / prices_only, from the snapshot items.
4. Lot size per ticker: use what the repo has (TO CONFIRM defaults in progress.md); if unknown, mark it "assumed" in every output.
5. Tests: universes, can_debate, depth, as_of slicing, isolation. No change to debate or faithfulness code.

## B2. Backend: scorecard, goals, risk bands (code only)

New package app/advisor/. Deterministic, pure functions on price series.
1. Scorecard per (ticker, as_of) from prices: volatility 20/60/250 d, downside deviation, max drawdown 1y and 3y, 95% VaR/CVaR, 20-day median traded
   value, 1/3/6/12-month returns, 12-1 momentum, price vs 50/200-day averages, days since last trade, limit-hit count, data-quality flags.
   Percentile within the scoring universe. Missing families (beta, income, quality, value, sector, Shariah): listed in `not_scored`, weights
   renormalised, never zero-filled. Each scorecard is an evidence-style item `<T>-SCORE-<date>` (source "computed from evidence.prices", dated) kept in
   the trader's store, so explanations can cite it.
2. Proxy for sectors while tags are missing: cluster stocks by 1-year return correlation (state it as a proxy everywhere it shows).
3. Goals (settings, not code constants): preserve, income, growth, stability, balanced, weights from advisor-plan v1/v2 over available families.
4. Risk levels from app/portfolio/risk.py; map app Conservative/Balanced/Growth -> conservative/moderate/aggressive in one function. Add a risk BAND
   per level (target annual volatility range and worst-drawdown range for a portfolio) and `band_label(portfolio) -> fits/below/above`.
5. Every function takes risk_level and goal as arguments (per-question override; caller passes the profile default otherwise).
6. Script (not in the app): monthly information coefficient of the score vs next-month return on the available history; results to docs with n.
7. Tests: determinism, no look-ahead, renormalisation, goal ordering, band labels, 100-stock scorecard time (record it).

## B3. Backend: starter portfolio for a new user (Feature A)

Route POST /advise/starter (job pattern like the portfolio builder; first answer from code in seconds).
Input: amount (PKR), risk_level, goal, horizon (<1y, 1-3y, 3y+), experience (beginner/intermediate/expert), monthly top-up (optional), avoid list (optional).
Rules of a careful PSX advisor, as code (each rule named in the output trace):
- Only liquid, established stocks: minimum 20-day median traded value by risk level; at least 1 year of history; not at a price limit; no stale price.
- Number of stocks scales with the amount, because lots and fees make tiny positions wasteful: compute the minimum sensible position from fees
  (fees.py) and lot size; fewer stocks for small amounts, up to the risk level's max_stocks.
- Diversify: at most one or two stocks per correlation cluster; weight cap per stock from the risk level; cash reserve from the risk level.
- Beginners: prefer lower volatility and higher liquidity within the band; suggest entering in 2-3 tranches over a few weeks (shown as a suggestion
  with the reason, not executed).
- Weights: minimum-variance on the available history, fallback inverse volatility; caps applied; rounded to lots; leftover cash shown.
- Only stocks with can_debate may be included as picks. Debates for the picks reuse stored runs; at most 3 new debates (setting), run after the code
  answer; a pick whose debate is "down", contested or below the composite threshold (0.4, setting) is swapped for the next-best and the swap is shown.
- Output per pick: ticker, name, lots, price and its date and source, cost with fees, weight, why (scorecard ids + debate id), evidence depth.
  Portfolio: expected volatility and worst-drawdown vs band (label), 80% bootstrap range of outcomes over the horizon, chance of a loss, total fees,
  "some picks will lose", AI warning, what was not scored. Also two variants: one step safer and one step riskier (same code, other risk level).
- Explanation: one short model call that may cite only the output's numbers and ids; a code check verifies every number and id; failure -> template.
- Tests (FakeLLM): small amount gives fewer stocks; caps, cash reserve, lots; non-debatable never picked; down/contested pick swapped; explanation
  fallback; variants differ in band; no look-ahead; record replies for Flutter fixtures (extend tests/record_flutter_samples.py).

## B4. Backend: Q2 Analysis as an advisor (Feature B)

Route POST /advise/stock. Input: ticker, as_of, horizon, risk_level, goal, holdings (ticker, lots, avg cost), cash, new_cash.
Debate the stock (L2, stored run reused). Candidates: scoring universe -> screens -> risk band + goal -> low correlation with holdings -> top 5 ->
can_debate only -> debate top 2 (stored reused). Offer a candidate only if not down, not contested, composite >= threshold.
Options from the rules table (advisor-plan section 4): exit and split into 2 (proportions by min-variance), sell half and move, keep with ATR stop,
trim to cap, move 10-20% to the least-correlated candidate, add to cap. A full sale needs a confident, faithful "down" or a rule breach.
Each option: trades, fees, new weights, band label, 80% range, chance of loss, debate ids, scorecard ids, evidence depth. Checked explanation as B3.
Advice counterfactual: recompute with the stock's debate removed and flipped; store whether the recommended option changes.
Log seconds per stage. Tests: each table row, do-no-harm, risk override changes sizes but makes no extra model calls when runs are stored.
Record replies for Flutter fixtures.

## B5. Backend: Q3 Portfolio advisor (Feature C)

Route POST /advise/portfolio (job, progress). Intake fields as B3 plus holdings. If fields are missing, return the questions (no model).
Diagnose every holding by code (weight vs cap, risk contribution, band, flags, stored debate if any, depth). Three candidates: minimal change,
balanced, goal-focused, under a turnover limit (30%, setting). Rank trades by size; debate at most K (3 interactive, 8 deep review, settings);
trades beyond K are "not yet fully checked" and not in the recommended portfolio; "check these too" endpoint. Checked explanation, counterfactual,
warnings. Tests: 5 and 50 holdings need the same new debates; K; turnover; non-debatable never bought. Record replies for Flutter fixtures.

## B6. Backend: one quick end-to-end smoke script (fakes)

scripts/advisor_smoke.py: starts nothing external; runs starter, stock and portfolio advice with FakeLLM on demo-v5 (or a synthetic snapshot when
the database is not configured) and prints timings per stage and pass/fail of every rule. Used after each change and before prompt T.

---------------------------------------------------------------------------------------------------------------------------------
## F1. Flutter: onboarding with a starter portfolio, PSX demo stocks, accept into the account (Flutter repo, branch feature/advisor)

1. Extend onboarding after the risk questions (keep them and the Shariah question as they are): goal (Growth / Income / Stability / Preserve),
   horizon, amount to invest (PKR, validated), monthly top-up (optional), experience. Then a choice:
   (a) "Suggest a starter portfolio" (needs the debate service URL; otherwise this choice is hidden),
   (b) "I already own stocks: add them" (existing manual holding form, equities),
   (c) "Load PSX demo stocks" (demo account),
   (d) "Skip for now".
2. (a) calls POST /advise/starter through lib/services/mizan_api.dart only. Preview screen: picks with lots, price + date + source, weights, fees,
   cash left, band label, range, chance of loss, why per pick, not-scored list, AI warning, "safer" / "riskier" toggles (the variants), change risk
   for this preview only. "Accept" writes one equity holding per pick (name, ticker, quantity = lots x lot size, unit price, value, last_priced =
   price date, valuation source market with the backend as source) plus an activity entry, through AppState and the repository (optimistic, rollback
   on failure). "Not now" keeps nothing.
3. (c) "Load PSX demo stocks": 5-8 KSE-100 stocks from the debate universe with fixed quantities; prices from the backend (dated) when it is
   reachable, else the demo data's values labelled as demo. Saved to the account like (a). Separate from the existing seed_demo_portfolio()
   (all asset classes), which stays.
4. Migration `supabase/migrations/2026120900000X_onboarding_and_proposals.sql`: profiles.goal, horizon, investable_amount, monthly_topup,
   experience (check constraints); holdings.ticker (text, null for non-equities); table portfolio_proposals (user_id, created_at, request jsonb,
   reply jsonb, accepted bool, accepted_at) with RLS user_id = auth.uid() (select, insert, update own). Update docs/data-model.md and decisions (D18).
5. Demo mode keeps working offline; all 32+ existing tests pass; new tests on recorded backend replies; layout test at 5 widths x 2 themes.
6. flutter analyze, flutter test, flutter build web before each commit. Commit on feature/advisor; do not push.

## F2. Flutter: Q2 and Q3 advisor screens

1. Under the Analysis bar: "Risk for this question" (default from profile, "make default"), goal chips, horizon, new cash. Calls /advise/stock.
   Option cards: trades, fees, weights, band label, range, chance of loss, faithfulness of each stock involved, not-debated / titles-only badges,
   trace, counterfactual note, AI warning. Staged: code answer, "full check running", final.
2. Portfolio advisor (new bar or Agents tab): intake (prefilled from profile), three portfolios, "not yet fully checked" trades, "Check these too",
   "Apply" writes the trades as holdings changes with activity entries (optimistic, rollback).
3. Holdings with a ticker are sent to the backend; holdings without one are shown as "not analysed (no ticker)".
4. Tests on recorded replies, layout, demo mode unchanged. Do not push.

---------------------------------------------------------------------------------------------------------------------------------
## T. Real-model check (last, after everything above is merged)

One session per backend: local Qwen3 (Ollama) and Codex. Run scripts/advisor_smoke.py with the real provider on 3 starter requests, 3 stock
questions, 1 portfolio; record seconds per stage, faithfulness composites, fallbacks used, and failures. Report as it comes out; no accuracy claim.
