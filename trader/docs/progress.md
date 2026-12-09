# Progress

## Handoff

- **Advisor B6: the smoke script `backend/scripts/advisor_smoke.py` (2026-12-09, `feature/advisor`).**
  - Current prompt: B6, one code commit (`c8c5ff1`). The script starts nothing external. It runs the starter, Q2 and Q3 through the real routes
    (TestClient) with the scripted `FakeLLM` of `tests/record_flutter_samples.py` on the synthetic advisor snapshot, prints seconds per stage, one
    PASS / FAIL / SKIP line per rule and one SUMMARY line, and exits 1 on any FAIL.
  - Rules: no look-ahead (date fields, the future item's id, as_of after the data gives 422, bundle), ticker isolation (bundles of the stocks used),
    a stock that can't be debated is never bought (KEL and PAEL), do no harm, the debate cap, turnover under the limit, a plan above its band is
    never recommended, the explanation check and its template fallback, risk ordering conservative <= moderate <= aggressive.
  - Run: synthetic run 12 to 15 s, 9 PASS, 0 FAIL. `--database [--snapshot demo-v5]` is built (code stages only, read-only, reuses
    `advisor_starter_check.database_data`) but **was not run** (no real-data run allowed in this task).
  - Found while building it (not changed):
    - **Risk ordering is not ordered on the 14-stock snapshot**: volatility 13.71 / 12.98 / 16.13 % (conservative / moderate / aggressive). This is the
      known P2 limit (strict xfails in `test_advisor_starter_d48.py`; D48, D49). The script therefore checks the rule on the 40-stock realistic fixture
      (seed 7: 7.09 / 10.39 / 15.84, ordered) and prints the 14-stock result as a NOTE. I did not loosen the rule.
    - "a plan above its band is never recommended" is **not exercised** when no plan is above its band; the script then prints SKIP, not PASS (on the
      synthetic snapshot none was above, so it prints SKIP; the unit tests cover the rule).
    - "Do no harm" for Q3 means a recommended candidate holds no trade that is still waiting for its debate; trades still waiting are listed in
      `pending_trades` and left out, by design (D52).
  - Tests: `trader/backend` **1,542 passed, 7 skipped, 4 xfailed**; root **550 passed, 2 skipped** (both once, before the code commit; docs-only commits
    not tested). New: `tests/test_advisor_smoke.py` (2: the synthetic run exits 0 with a line per rule; a failing rule exits 1).
  - Not checked: anything on real prices, the database or a real model; the HTTP server over a real socket (TestClient only); the Flutter app.
  - Files touched: `backend/scripts/advisor_smoke.py`, `backend/tests/test_advisor_smoke.py` (new), this file, `docs/ai_usage_log.md`, `../docs/status.md`,
    `../docs/ai_usage_log.md`.
  - Test commands: from `trader/backend`, `../.venv/Scripts/python -m pytest tests/test_advisor_smoke.py`; the script: `../.venv/Scripts/python
    scripts/advisor_smoke.py`. Full: `../.venv/Scripts/python -m pytest`. Root: `venv/Scripts/python -m pytest`.
  - **Exact next step:** prompt **F1** (Flutter): read `test/fixtures/advisor/` (30 files) in the Flutter repo and build the advisor screens against
    the three routes. Still open: a read-only check of `build_stock` and `build_portfolio` on `demo-v5` (`advisor_smoke.py --database` can do it),
    a real-model L2 run for its time, and the team's confirmation of the D49 to D52 choices.

- **Advisor B5 (step 0 + B5a + B5b): Q3, the portfolio advisor, `POST /advise/portfolio` (2026-12-09, `feature/advisor`).** Decisions **D51**
  and **D52** in `docs/decisions.md` (every choice made in auto mode is marked for the team to confirm); rules, route and fields in
  **`docs/advisor/advisor-portfolio.md`**.
  - Current prompt: B5, done in three commits. **Step 0** (`3ab69aa`): `ADVISOR_STOCK_DEBATABLE_FIRST` true by default (D51). **B5a** (`e04c2c3`):
    pure code `backend/app/advisor/portfolio.py` (`build_portfolio`) and `portfolio_schemas.py`, 9 `ADVISOR_PORTFOLIO_*` settings. **B5b**
    (`d75efe3`): `portfolio_service.py`, `portfolio_explain.py`, the routes in `app/api/advisor.py`, the Flutter recorder.
  - Done:
    - **Intake:** a missing risk level, goal, horizon, or holdings-and-cash returns `needs_intake` with the questions; no job, no model call.
    - **T0 by code, every holding:** scorecard id, weight against the cap, risk share, correlated pairs (pairwise cap), sector proxy (labelled
      proxy, no trade on it), goal fit, stored debate, evidence depth, flags; only flagged holdings need attention. Portfolio against the band.
    - **Three candidates** (minimal / balanced / goal-focused) under `ADVISOR_PORTFOLIO_TURNOVER_MAX` 0.30 (buys and sales together; rule fixes
      first). Breach exit, trim to cap, pair cap, uniform trim above the band; half / all of a confident 'down'; 10 % goal moves; buys to new
      low-correlation candidates (else to holdings) only on a passing debate, never of a non-debatable stock.
    - **Each candidate:** trades with lots and fees, turnover, cash after, new weights, band label (D49 retry), 80 % range, chance of loss, debate,
      scorecard ids, evidence depth, breaches left. Do-no-harm recommendation; counterfactual without and with flipped holding debates.
    - **Route and job:** the holdings' stored L2 runs only (never a new debate to review a holding); the trades largest first, stored first, at
      most K new (3 interactive, 8 deep); the review again; one checked explanation with a template fallback. `POST /advise/portfolio/{id}/check`
      ("check these too") with the deep cap. `left_trades`, `not_yet_checked`, `recommendation_changed`; seconds per stage logged.
    - **Flutter fixtures:** `python -m tests.record_flutter_samples --advisor <folder>` now also writes 11 `portfolio_*.json` files; written to the
      Flutter repo's `test/fixtures/advisor/` (30 files there now, the folder untracked); nothing committed there.
  - Tests: `trader/backend` **1,540 passed, 7 skipped, 4 xfailed**; root **550 passed, 2 skipped** (both once, before the B5b code commit;
    docs-only commits not tested). New: `tests/test_advisor_portfolio.py` (49), `tests/test_advisor_portfolio_api.py` (37), 1 in `test_advisor_stock.py`.
  - Not done / not checked:
    - Nothing ran on real prices, the database or a real model (no real-data run allowed). The time of K L2 debates on a real model is unknown;
      so is how many destinations `demo-v5` leaves for a real portfolio.
    - Counting new cash in the turnover limit means a large top-up is invested over more than one review (D52 choice, to confirm).
    - The synthetic prices fall over the last year, so tests use wide bands where they need a recommendation.
    - Jobs live in memory. Capital-gains tax not modelled. Fees, lot size TO CONFIRM. The Flutter app does not read the fixtures yet.
  - Files touched: `backend/app/advisor/{portfolio.py, portfolio_schemas.py, portfolio_service.py, portfolio_explain.py}` (new),
    `backend/app/api/advisor.py`, `backend/app/core/config.py`, `backend/.env.example`, `backend/tests/{test_advisor_portfolio.py,
    test_advisor_portfolio_api.py}` (new), `backend/tests/{test_advisor_stock.py, record_flutter_samples.py}`, `docs/decisions.md`,
    `docs/advisor/{advisor-portfolio.md (new), advisor-stock.md}`, this file, `docs/ai_usage_log.md`, `../docs/status.md`, `../docs/ai_usage_log.md`.
  - Test commands: from `trader/backend`, `../.venv/Scripts/python -m pytest tests/test_advisor_portfolio.py tests/test_advisor_portfolio_api.py`;
    full: `../.venv/Scripts/python -m pytest`. Root: `venv/Scripts/python -m pytest`.
  - **Exact next step:** prompt **B6**, the smoke script (`advisor-build-plan.md` B6). Still open: a read-only check of `build_stock` and
    `build_portfolio` on `demo-v5`, a real-model L2 run for its time, and the team's confirmation of the D49 to D52 choices.

- **Advisor B4 (B4a + B4b): Q2 Analysis as an advisor, `POST /advise/stock` (2026-12-09, `feature/advisor`).** Decision **D50** in
  `docs/decisions.md` (every choice made in auto mode is marked for the team to confirm); rules, route and fields in **`docs/advisor/advisor-stock.md`**.
  - Current prompt: B4, done in two parts like B3. **B4a** (commit `f6a88b9`): pure code `backend/app/advisor/stock.py` (`build_stock`) and
    `stock_schemas.py`, 8 `ADVISOR_STOCK_*` settings. **B4b** (commit `dbfa453`): `stock_service.py`, `stock_explain.py`, the route in
    `app/api/advisor.py`, the shared `debate_rounds` and `explain_lines`, the Flutter recorder.
  - Done:
    - **Rules table** (advisor-plan section 4) as code. The row comes from the stock's debate: `down_confident` / `up_confident` need direction,
      not contested, not abstained, composite >= 0.4 and confidence >= SELL_/BUY_CONFIDENCE_MIN (0.6); anything else is `weak`. Options:
      - down: exit and split into 2 (minimum variance), sell half and move, keep with an ATR stop;
      - weak: keep, trim to the cap, move 10 % to the least-correlated candidate;
      - up: keep, add up to the cap (trim too when over the cap);
      - `exit_breach` (sell all) only on a rule breach (liquidity below the level's minimum). **A full sale needs a confident faithful down or a
        breach** (tested).
    - **Candidates:** scoring universe -> screens -> goal -> not held -> correlation with the holdings -> top 5 -> debatable; at most 2 offered,
      each only on a debate not down, not contested, not abstained, composite >= 0.4; a failed one makes room for the next.
    - **Each option:** trades with lots and fees (cash exact in paisa), new weights, band label (with D49's retry, buys scaled down), 80 % range,
      chance of loss, debate ids, scorecard ids, evidence depth, rule ids. **Do no harm:** waiting and above-band options are never recommended;
      when none qualifies, nothing is recommended.
    - **Advice counterfactual:** the options rebuilt with the stock's debate removed and flipped; `changed` and `depends_on_debate` stored.
    - **Route:** `POST /advise/stock` answers from code at once, plus a job on the advisor worker (`GET /advise/jobs/{id}`, `advice.kind` =
      `starter` / `stock`). Debates at **L2** over 5 days, the stock first, stored runs first (`/suggest`'s rule: same `bundle_hash`, no
      question), at most 3 new ones (the stock included). The options are built again with the views. One checked explanation, template fallback.
      `left_candidates`, `recommendation_changed`. Seconds per stage in `timings_s` and logged.
    - **Flutter fixtures:** `python -m tests.record_flutter_samples --advisor <folder>` now also writes 9 `stock_*.json` files (real service, real
      L2 pipeline, synthetic advisor snapshot, scripted fake model). 19 files written to the Flutter repo's `test/fixtures/advisor/`; nothing
      committed there, its own uncommitted plugin / pubspec changes left alone.
  - Tests: `trader/backend` **1,453 passed, 7 skipped, 4 xfailed**; root **550 passed, 2 skipped** (both once, before the B4b code commit; docs-only commits not
    tested). New: `tests/test_advisor_stock.py` (41), `tests/test_advisor_stock_api.py` (31).
  - Not done / not checked:
    - Nothing ran on real prices, the database or a real model (no real-data run allowed in this task). The L2 debate's time and cost on a real
      model are unknown; so is how often the literal candidate order (top 5, then debatable) leaves no destination on `demo-v5`.
    - The synthetic prices fall 30-60 % over the last year, so in many test plans every option is above the default band; the tests use wide
      bands where they need a recommendation.
    - Jobs live in memory. Capital-gains tax not modelled. Fees, lot size TO CONFIRM. The Flutter app does not read the fixtures yet.
  - Files touched: `backend/app/advisor/{stock.py, stock_schemas.py, stock_service.py, stock_explain.py}` (new), `explain.py`, `starter_service.py`,
    `backend/app/api/advisor.py`, `backend/app/core/config.py`, `backend/.env.example`, `backend/tests/{test_advisor_stock.py,
    test_advisor_stock_api.py}` (new), `backend/tests/record_flutter_samples.py`, `docs/decisions.md`, `docs/advisor/advisor-stock.md` (new), this
    file, `docs/ai_usage_log.md`, `../docs/status.md`, `../docs/ai_usage_log.md`.
  - Test commands: from `trader/backend`, `../.venv/Scripts/python -m pytest tests/test_advisor_stock.py tests/test_advisor_stock_api.py`; full:
    `../.venv/Scripts/python -m pytest`. Root: `venv/Scripts/python -m pytest`.
  - **Exact next step:** prompt **B5**, the Q3 portfolio advisor (`advisor-build-plan.md` B5). Still open: a read-only check of `build_stock` on `demo-v5` like B3c (how many
    destinations the literal candidate order leaves; band labels on real prices), a real-model L2 run for its time, and the team's confirmation
    of the D50 choices (and D49's).

- **Advisor B3c: one read-only real-data check of the B3b route's code, debate stage stubbed (2026-12-09, `feature/advisor`).** Results in
  **`docs/advisor/advisor-starter-real.md` section 8**. No code behind the route, setting or threshold changed.
  - Current prompt: B3c. `advisor_starter_check.py --database --snapshot demo-v5 --warm --advice` once: 15 requests (the 13 usual plus 500k and 10m
    balanced moderate), no model, no stored runs, no new debate, template explanation.
  - Done (commit `c66b653`: the script's `--advice` option, 1 test):
    - **Time:** warm-up 11.11 s; first plan after it 0.16 s; the others 0.14 to 1.17 s (mean 0.84); none over 3 s.
    - **Retry:** one plan above its band (1m moderate stability, 22.79 %), retried at scale 0.855, fits (19.47 %), 13.08 % held in cash. No plan was
      not recommended, none needed a safer-plan promotion, none was above its band without a retry.
    - **`left_plan`:** empty in all 15 (expected: no views, so the plan built again is the same plan; this does not test the rule).
    - **Money:** conservative invests about 60 % at 1m and 5m (20 % reserve, 20 % unallocated), moderate about 90 %, aggressive about 95 %; the
      full table is in section 8.4.
    - The template explanation passed its check in all 15.
  - Tests: `trader/backend` **1,381 passed, 7 skipped, 4 xfailed**; root **550 passed, 2 skipped** (both once, before the code commit; docs-only
    commits were not tested).
  - Not checked: the HTTP route and job manager on real data (functions called directly); any debate view (so no swap, no real `left_plan`, no
    promotion or "not recommended" on real prices); a real model; other dates; the lab machine's warm-up; Flutter against the route.
  - Files touched: `backend/scripts/advisor_starter_check.py`, `backend/tests/test_advisor_starter_check.py`, `docs/advisor/advisor-starter-real.md`,
    this file, `docs/ai_usage_log.md`, `../docs/status.md`, `../docs/ai_usage_log.md`. Read-only: one database connection, counted and set read-only;
    no URL or setting printed; the full output stayed in a scratch folder.
  - **Exact next step:** prompt **B4**: `POST /advise/stock` (Q2 analysis as an advisor, `advisor-build-plan.md` B4). Still open from B3b: a run of
    the route with stored debate views (to see swaps, `left_plan` and the promotion on real prices) and the team's confirmation of the D49
    interpretations.

- **Advisor B3b: `POST /advise/starter` with debates and a checked explanation; D49 step 0 (2026-12-09, `feature/advisor`).** Decision **D49**
  in `docs/decisions.md`; route and fields in **`docs/advisor/advisor-starter-api.md`**; rules in `docs/advisor/advisor-starter.md`.
  - Current prompt: B3b. Step 0 (D49): P2 default, the band rule at every level, the warm-up. Steps 1-5: route as a job, debates (stored first,
    at most 3 new at L1), swaps, checked explanation with a template fallback, Flutter fixtures, tests, docs.
  - Done (commits `a2ee3fb` P2 default, `ad122d3` retry / not recommended / promotion for every goal, `c5146f5` route + debates + explanation +
    warm-up, `aa960a3` check script `--warm`, `389c4a3` `left_plan` + Flutter recorder):
    - **P2 default:** `ADVISOR_STARTER_WEIGHTS` = min_variance / min_variance / inverse_vol. The blend stays an option. Ordering test on both
      methods with strict xfails (P2 seed 99 at 500k / 1m / 5m; blend seed 23 at 5m).
    - **Band retry:** a plan above its band is retried with the same picks scaled to 95 % of the band's upper edges (the rest in cash). If it is
      still above, `recommended=False` with a plain warning, and the safer plan is promoted if it fits the requested band (every goal now).
      **Interpretation** of "tighter volatility target", for the team to confirm.
    - **Warm-up:** `AdvisorData.warm` runs in a thread at trader API startup. A failure only shows in `GET /advise/status`. Synthetic, real shape
      (100 x 2,479 days): first plan 2.86 s cold, 0.15 s after a 3.11 s warm-up. **Not measured on real data.**
    - **Route:** `POST /advise/starter` gives the code plan at once plus a job (own worker, in memory). `GET /advise/jobs/{id}`. The job:
      - uses stored runs first (`/suggest`'s rule) and at most `ADVISOR_STARTER_MAX_NEW_DEBATES` = 3 new ones, at L1 over 5 days;
      - rebuilds with the views; swaps go down, contested, abstain or composite under 0.4; replacements are debated in the next round under the
        same cap;
      - lists the debated and not-debated picks with reasons, the swaps, and `left_plan` (code picks that left without a swap);
      - on a quota stop, the job fails and the advice is kept.
    - **Explanation:** one model call on a fact sheet, checked by code (ids, dates and numbers on the sheet, at the reply's precision; banned
      wording; length). Otherwise the template, which passes the same check. `explanation_source` = model / template.
    - **Flutter fixtures:** `python -m tests.record_flutter_samples --advisor <folder>` uses the real service on a synthetic Mizan snapshot
      (`tests/advisor_fixtures.py`) with a scripted fake model. 10 files were written to the Flutter repo's `test/fixtures/advisor/`. Nothing
      was committed there; its own uncommitted plugin / pubspec changes were left alone.
  - Tests: `python -m pytest` in `trader/backend`: **1,380 passed, 7 skipped, 4 xfailed**; root: **550 passed, 2 skipped** (both run before each
    commit). New: `tests/test_advisor_starter_api.py` (36), `tests/test_advisor_explain.py` (16), D49 tests in `test_advisor_starter_d48.py`.
  - Not done / not checked:
    - Nothing ran on real prices, the database or a real model: no read was allowed in this task. So the retry, the promotion and the
      warm-up time on real data are unknown, and so is the explanation's wording on a real model.
    - Jobs live in memory (a restart forgets them).
    - The Flutter app does not read the new fixtures yet.
  - Files touched:
    - `backend/app/advisor/{starter.py, starter_schemas.py, data.py, explain.py (new), starter_service.py (new)}`;
    - `backend/app/api/advisor.py` (new), `backend/app/main.py`, `backend/app/portfolio/jobs.py`, `backend/app/core/config.py`,
      `backend/.env.example`;
    - `backend/scripts/advisor_starter_check.py`;
    - `backend/tests/{test_advisor_starter_api.py, test_advisor_explain.py (new), test_advisor_starter.py, test_advisor_starter_d48.py,
      test_advisor_starter_check.py, advisor_fixtures.py, record_flutter_samples.py}`;
    - `docs/decisions.md`, `docs/advisor/{advisor-starter-api.md (new), advisor-starter.md}`, this file, `docs/ai_usage_log.md`,
      `../docs/status.md`, `../docs/ai_usage_log.md`.
  - **Exact next step:** prompt **B4**: `POST /advise/stock` (Q2 analysis as an advisor, `advisor-build-plan.md` B4). Before or with it:
    - one read-only run of the starter route on `demo-v5` and the database (retry and promotion on real prices, warm-up time);
    - the team confirms the D49 interpretations.

- **Advisor D48: Shahzeb's decisions on the starter, then a second read-only run on real prices (2026-12-09, `feature/advisor`).** Decision
  **D48** in `docs/decisions.md`; results before / after in **`docs/advisor/advisor-starter-real.md` section 7**; rules in
  `docs/advisor/advisor-starter.md`.
  - Current prompt: D48 P1-P7 (P4 investigate only, P7 keep), then one read-only run of `advisor_starter_check.py` on `demo-v5` with the 13
    requests plus PKR 500k and 10m balanced.
  - Done (commits `467f18d` P5, `b34a8dd` P1, `5dbd0cc` P2, `eefdd50` P3 and the P2 fallback, `56076b3` P6, `ef88efa` check script):
    - **P1:** after weighting, a pick under the minimum position is dropped with the cause named, the next candidate is taken and the weights
      are recomputed (`R4_MIN_POSITION`).
    - **P2:** P2 as decided (aggressive inverse volatility) was coded first. With P3, its ordering test failed on the realistic fixture
      (conservative riskier than moderate). The sweep ordered 44 / 60 cases under P2 and 56 / 60 under the blend.
    - **P2 fallback, now the default:** blend of minimum variance and fit-score-tilted near-equal weights, 100 / 50 / 0 %
      (`ADVISOR_STARTER_WEIGHTS`, `ADVISOR_STARTER_MV_SHARE`). The one failing case of the fixed test grid is a strict xfail with its reason.
    - **P3:** `ADVISOR_STARTER_MAX_STOCKS` {conservative: 8}. The uninvested-cash note is shown first, also in `cash.unallocated_pct` /
      `unallocated_note`.
    - **P5:** one `AsOfView` per as_of in `AdvisorData`.
    - **P6:** stability / preserve band swap (`band_swap`, `R7_BAND_SWAP`). "Fits" is judged against the requested band.
    - **P4:** break report in the script; nothing changed in the screen.
    - New tests: `tests/test_advisor_starter_d48.py` and `tests/advisor_fixtures.py` (realistic synthetic prices).
  - Ran once with `--database`: prices for 100 tickers (6.5 s) and the 19,754 `demo-v5` items (hash checked), on **one** connection with the
    session read-only (`on`). Nothing written; no URL or setting printed; the JSON stayed in a scratch folder.
  - Key findings (as of 2026-12-08):
    - **Ordering:** volatility is ordered by level at every amount (1m: 15.85 / 24.02 / 24.88 %), but **moderate is 0.52 points above its
      band**.
    - **P2 alone, same data, in memory:** 15.85 / 22.04 / 24.54 %, all three fit; its moderate plan keeps only 6 picks. **Open: blend or P2
      alone.**
    - **Picks:** conservative now 6 picks (target 8; the 0.6 correlation limit skips 13), 60 % invested, 20 % unallocated and said first.
      Moderate 8 picks, aggressive 10 (were 7 and 6).
    - **Minimum position:** no pick under it.
    - **Stability:** still above its band. The safer plan (2 picks, 4.68 %) is below the moderate band, so there was no swap.
    - **Time:** 0.13-0.88 s per plan after the first; **the first call at an as_of is still 10.38 s**.
    - **P4:** not shown to be dividends. POL (-11.94 %, a week before its AGM) has no dividend item within 15 days; BAFL's -48 % is split-sized;
      AKBL and NBP are before `demo-v5` starts. So no fix was proposed.
  - Tests: `python -m pytest` in `trader/backend`: **1,308 passed, 7 skipped, 1 xfailed**; root: **550 passed, 2 skipped** (both before each
    commit). Test commands unchanged.
  - Not done / known:
    - The band swap was never triggered on real prices.
    - Only one as_of was checked.
    - The first-call time.
    - The cause of the four breaks: the items are only in the database here, and one read was allowed.
    - The blend was chosen on synthetic data.
  - Files touched:
    - `backend/app/advisor/{starter.py, starter_schemas.py, data.py}`, `backend/app/core/config.py`, `backend/.env.example`;
    - `backend/scripts/advisor_starter_check.py`;
    - `backend/tests/{test_advisor_starter.py, test_advisor_starter_d48.py (new), advisor_fixtures.py (new), test_advisor_starter_check.py}`;
    - `docs/advisor/{advisor-starter.md, advisor-starter-real.md}`, `docs/decisions.md`;
    - this file, `docs/ai_usage_log.md`, `../docs/status.md`, `../docs/ai_usage_log.md`.
  - **Exact next step:** prompt **B3b**: `POST /advise/starter` (job pattern), `DebateView`s from stored and new debate runs of `to_debate`, a
    second `build_starter` call with them, the checked explanation with a template fallback, and Flutter fixtures. Before or with B3b, decide:
    - blend or P2 alone (`advisor-starter-real.md` 7.2);
    - warming the as_of view for the route's first call (7.5).

- **Advisor B3a2: one read-only check of `build_starter` on real prices (2026-12-09, `feature/advisor`); no code, setting or threshold
  changed.** Results and proposals: **`docs/advisor/advisor-starter-real.md`**.
  - Current prompt: B3a2. 13 runs at as_of 2026-12-08 with no debate views: PKR 100k / 1m / 5m x 3 levels for the balanced goal, plus growth,
    income, stability and preserve at 1m moderate. All are beginner, 1-3 years. Reported: screen counts, candidates, picks, cash, fees, risk vs
    band, the 80 % range, the loss share and the time.
  - Done:
    - `backend/scripts/advisor_starter_check.py` (documented; reuses `advisor_calibration.py`'s loading) and
      `backend/tests/test_advisor_starter_check.py` (3 tests, synthetic).
    - Ran once with `--database`. Prices (`evidence.prices to 2026-12-08`, 100 tickers, 8.4 s) and the `demo-v5` items (19,754, hash checked,
      2.8 s) were read on **one** pooled connection: counted, set read-only, `transaction_read_only` = on. Only counts, tickers and numbers
      were printed. The JSON stayed outside the repo.
  - Key findings:
    - No empty or one-stock plan; the smallest is 3 stocks at PKR 100k, set by rule 3.
    - Candidates: 19 at conservative, 21 at moderate and aggressive, 14 for stability and preserve.
    - The bonus / split screen removes POL (the top fit score) and AKBL, BAFL, NBP in every run.
    - The group cap never bound; the correlation limit did the diversifying.
    - In 7 runs, minimum variance gives 1 to 4 picks a weight of 0 and R4_LOTS reports them as "one lot does not fit". At aggressive only 6 of
      10 remain, 3 of them at the 25 % cap.
    - Aggressive plans (21.97 % volatility, band "below") are less risky than moderate ones (23.35 %, "fits").
    - Conservative invests at most 50 % at any amount (30 % left unallocated by the caps).
    - The stability plan is "above" its band (22.78 % vs 20.5 %).
    - The top picks EFERT and MARI are titles_only.
    - About 10.5 s per call with its variants. On synthetic data of the same shape, 86 % of the time goes to recomputing indicators over
      10-year histories in a fresh `AsOfView` for each level.
    - Proposals P1-P7 are in the doc; none is implemented.
  - Tests: `python -m pytest` in `trader/backend`: **1,272 passed, 7 skipped**; root: **550 passed, 2 skipped** (both run before the commit).
    Test commands are unchanged.
  - Not done / known:
    - The exclusion reason texts (the break labels for POL and the three banks) were not kept in the run's output; the script now records them,
      but this was added after the run.
    - The 2-pick conservative variant of the stability plan was not analysed.
    - Real data was not profiled.
  - Files touched: `backend/scripts/advisor_starter_check.py` (new), `backend/tests/test_advisor_starter_check.py` (new),
    `docs/advisor/advisor-starter-real.md` (new), this file, `docs/ai_usage_log.md`, `../docs/status.md`, `../docs/ai_usage_log.md`.
  - **Exact next step:** prompt B3b: `POST /advise/starter` (job pattern), `DebateView`s from stored and new debate runs of `to_debate`, a second
    `build_starter` call with them, the checked explanation with a template fallback, and Flutter fixtures. Before or with B3b, the team decides
    P1 (zero-weight picks) and P5 (one `AsOfView` per as_of, for the route's latency); P2-P4 and P6 can follow.

- **Proxy threshold 0.3 and Advisor B3a: the starter portfolio as pure code (2026-12-09, `feature/advisor`), synthetic prices only.** Rules:
  **`docs/advisor/advisor-starter.md`**; decision D47 (and the D46 follow-up for the threshold).
  - Current prompt: Step 0 (set `ADVISOR_CLUSTER_MIN_CORR` to 0.3, settings only) + B3a (starter logic, no model, no route; B3b adds those).
  - Done: Step 0, commit `54235f8` (default 0.5 -> 0.3 in `config.py`, `.env.example`, `test_config.py`, recorded as D46's follow-up; method
    unchanged; not re-measured). Weights code moved unchanged from `scripts/advisor_calibration.py` to `app/advisor/weights.py` (`9cb5bcf`).
    `app/advisor/starter.py` + `starter_schemas.py` (`8579317`): `build_starter(request, data, debate_views=None)` -> `StarterPlan` with rules
    R1 (scoring universe, hard screens incl. avoid list and a fee screen, goal filter, debatable only; the rest listed as scored, not debated),
    R2 (fit-score ranking, greedy walk with `max_correlation` and at most 2 per proxy group, every skip recorded), R3 (n = min(max_stocks,
    floor(investable / PKR 25,000)), small-amount note), R4 (reserve and cap from `risk.py`, minimum variance or inverse volatility, lots with
    fees, cash exact in paisa and split into reserve / caps / rounding), R5 (beginner tie-break, 3 tranches 2 weeks apart, top-up tranches),
    R6 (debate views: swap down / contested / abstained / composite < 0.4; not-yet-debated picks make the plan preliminary; callable twice), R7
    (volatility and drawdown vs band, 80 % bootstrap range and loss share from `simulate.py`, safer / riskier variants). 11 `ADVISOR_STARTER_*`
    settings, all team to confirm.
  - Tests: `tests/test_advisor_starter.py` (47, synthetic). `python -m pytest` in `trader/backend`: **1,269 passed, 7 skipped**; root: **550
    passed, 2 skipped** (both run before each code commit). Timed: plan + 2 variants 1.9 s median on 100 synthetic stocks.
  - Team to confirm: minimum position PKR 25,000 (the fee schedule has no fixed per-order charge, so the fee rule is a per-stock screen at 1 %);
    caps never relaxed for small amounts (a small amount keeps most cash); unknown correlation = skip; missing composite = below threshold;
    `hold` passes; 1-3 y and 3+ y simulate one year; 2,000 draws; tranches 3 x 2 weeks; top-ups shown 3 months; 10 not-debated stocks shown.
  - Not done / known: no route, debate run, explanation or Flutter fixture (B3b); not run on `demo-v5` or the database (how many candidates survive
    at conservative's PKR 100 million liquidity minimum is unknown); no reserve-candidate list for pre-debating.
  - Files touched: `backend/app/advisor/{starter.py, starter_schemas.py, weights.py (new), sector_proxy.py (docstring)}`,
    `backend/app/core/config.py`, `backend/.env.example`, `backend/scripts/advisor_calibration.py`, `backend/tests/{test_advisor_starter.py (new),
    test_config.py}`, `docs/advisor/{advisor-starter.md (new), advisor-scorecard.md, advisor-calibration.md}`, `docs/decisions.md` (D46 follow-up,
    D47), this file, `docs/ai_usage_log.md`, `../docs/status.md`, `../docs/ai_usage_log.md`.
  - Test commands: `cd trader\backend; ..\.venv\Scripts\python.exe -m pytest` and at the root `venv\Scripts\python.exe -m pytest`.
  - **Exact next step:** prompt B3b: `POST /advise/starter` (job pattern), build `DebateView`s from stored / new debate runs of `to_debate` (at most
    3 new, setting), call `build_starter` again with them, the checked explanation with template fallback, Flutter fixtures. Before relying on it,
    one read-only run on `demo-v5` to count candidates per level and goal.

- **Advisor B2c: percentile stock filters and market-residual sector proxy (2026-12-09, `feature/advisor`), code plus one read-only run.**
  Decision D46 (Shahzeb's choices; values team to confirm). Results: **`docs/advisor/advisor-calibration.md` section 9**.
  - Done (code, commit `de743ed`): `goal_filter` keeps the lowest third / half / two thirds of the scoring universe by `vol_250` (Stability) or
    `max_drawdown_1y` (Preserve) at conservative / moderate / aggressive (`ADVISOR_FILTER_KEEP_SHARE`; percentile within the scored stocks, the
    scorecard's formula; `ScoreBook.filter_universe` built once per as_of; the filter needs it and no longer reads the bands). Sector proxy on
    1-year returns minus the universe's equal-weight return each day, same average linkage at 0.5, cap `ADVISOR_CLUSTER_MAX_SHARE` 0.2 with
    the threshold raised in `ADVISOR_CLUSTER_CAP_STEP` 0.01 steps until no group is larger (threshold used recorded in `SectorProxy.used_corr`
    and the scorecard item). Calibration script extended (cut-offs, fallback check, residual correlations, B2's method for comparison, sensitivity).
  - Ran once: `scripts/advisor_calibration.py --database --no-ic`, ONE read-only query on `evidence.prices`, counts and statistics only, JSON
    outside the repo, no IC.
  - Key numbers: 34 / 50 / 67 of 100 pass Stability and Preserve at each level, at 2026-12-08, 2026-10-12 and 2026-06-30. Of the 25
    debatable, Stability passes 10 / 16 / 19 and Preserve 10 / 17 / 22 at 2026-12-08, and at least 9 per cell on all dates, so no fallback
    was needed. Proxy at 0.5: 89 / 90 / 94 groups; the largest 5 / 5 / 3 stocks; cap (20) never reached; only 16 / 15 / 11 stocks grouped
    (cement makers, OGDC-PPL, ATRL-CNERGY, the Nishat companies, and a group of the calmest stocks); banks not grouped. ARI between dates
    0.60 (2 months) and 0.43 (5 months).
  - Tests: `test_advisor_filters.py` (13), 6 more in `test_advisor_sector_proxy.py`, updated filter tests. `python -m pytest` in
    `trader/backend`: **1,222 passed, 7 skipped**; root: **550 passed, 2 skipped** (both run before each commit).
  - Not done / open: proposals only for the proxy. A lower residual threshold (0.3 groups 44 to 45 stocks), removing the market by beta
    regression (the calmest-stocks group is probably a leftover market component), or sector tags. The banks have no group, so B3's "one or
    two per group" binds on few stocks; B3 can add `risk.py`'s pairwise `max_correlation`.
  - Files touched: `backend/app/advisor/{goals.py, sector_proxy.py, scorecard.py}`, `backend/app/core/config.py`, `backend/.env.example`,
    `backend/scripts/advisor_calibration.py`, `backend/tests/{test_advisor_filters.py (new), test_advisor_sector_proxy.py,
    test_advisor_goals_bands.py, test_advisor_scorecard.py, test_advisor_calibration.py, test_config.py}`, `docs/advisor/{advisor-calibration.md,
    advisor-scorecard.md}`, `docs/decisions.md` (D46), this file, `docs/ai_usage_log.md`, `../docs/status.md`, `../docs/ai_usage_log.md`.
  - **Exact next step:** prompt B3 (starter portfolio, `advisor-build-plan.md`), built on `AdvisorData.scorebook`, `rank` (which now applies the
    percentile filters), `band_label` and the proxy groups. Optionally the team first picks a proxy option from section 9.2 (a settings change
    for the threshold).

- **Advisor B2b: calibration on real prices (2026-12-09, `feature/advisor`), one read-only run.** Numbers and proposal:
  **`docs/advisor/advisor-calibration.md`**; decision D45.
  - Done: `backend/scripts/advisor_calibration.py` (scorecards, filter counts, 4 reference portfolios with last-year and rolling 250-day risk,
    sector-proxy stability, top 10 per goal, monthly IC for all goals, band proposal by a fixed rule; `--database` / `--csv-dir` / `--synthetic`),
    `backend/tests/test_advisor_calibration.py` (13, fixtures). Ran once with `--database`: ONE read-only query on `evidence.prices` (100
    tickers, 7.3 s), counts and aggregates printed only, JSON kept outside the repo.
  - Key numbers (2026-12-08): 100 of 100 scored, scorebook 0.45 s; median stock `vol_250` 39 %, 1-year drawdown 34 %; Stability filter passes
    0 / 2 / 11 of 100 (conservative / moderate / aggressive), Preserve 9 / 35 / 87; of the 25 debatable, Stability 0 / 0 / 1 and Preserve 2 / 11 / 24.
    Last-year portfolio risk: minimum variance (25 debatable, 15 % cap) 21.6 % vol / 18.3 % drawdown, equal weight of all 25.4 / 24.6. Proxy: one
    group of 62 stocks (sector-like groups only at 2026-06-30; ARI 0.92 over 2 months, 0.22 over 5). IC (109 months, today's KSE-100, survivorship):
    mean 0.061 to 0.071 by goal, t 2.9 to 3.3; nothing tuned on it.
  - Changed: default `ADVISOR_RISK_BANDS` (settings only, D45): conservative 12-17.5 / 8-17.5, moderate 17.5-23.5 / 17.5-27.5, aggressive
    23.5-29 / 27.5-37.5. `tests/test_advisor_goals_bands.py` now pins B2's bands for its logic tests and checks the new defaults.
  - Not done: the percentile rule for the Stability / Preserve stock filters (proposal only: needs a code change in `goal_filter`); the proxy's
    single large group (cluster settings unchanged); debatable-stock filter counts not re-measured under the D45 bands.
  - Tests: `python -m pytest` in `trader/backend`: **1,203 passed, 7 skipped**; root: **550 passed, 2 skipped** (both run before each commit).
  - Files touched: `backend/scripts/advisor_calibration.py`, `backend/tests/{test_advisor_calibration.py, test_advisor_goals_bands.py}`,
    `backend/app/core/config.py`, `backend/.env.example`, `docs/advisor/{advisor-calibration.md, advisor-scorecard.md}`, `docs/decisions.md` (D45),
    this file, `docs/ai_usage_log.md`, `../docs/status.md`, `../docs/ai_usage_log.md`.
  - **Exact next step:** (done as B2c, see the entry above) the team decides (a) the percentile filter rule and (b) the proxy method
    (market-residual clustering, a higher `ADVISOR_CLUSTER_MIN_CORR`, or sector tags); then prompt B3.

- **Advisor B2: scorecard, goals, risk bands (2026-12-09, `feature/advisor`), code only, done with synthetic fixtures.** Method, windows, values
  and limits: **`docs/advisor/advisor-scorecard.md`**; decision D44.
  - Done: `app/advisor/scorecard.py` (19 price-only metrics: volatility 20/60/250, downside deviation, drawdown 1y/3y, one-day 95 % VaR/CVaR,
    20-day median traded value, low-volume share, days at the price limit, days since last trade, 1/3/6/12-month returns, 12-1 momentum, price vs
    50/200-day averages; the repo's bonus/split rules and dated price-limit schedule; data-quality flags; percentiles within the scoring universe
    once per as_of; family and overall fit scores with weights renormalised over scored families, missing families in `not_scored`, never zero;
    `<T>-SCORE-<as_of>` items kept in memory in the `ScoreBook`, cached per as_of by `AdvisorData.scorebook`), `app/advisor/sector_proxy.py`
    (deterministic average-linkage correlation groups, labelled a proxy), `app/advisor/goals.py` (5 goals, weights as settings, filters; income
    filter skipped: no dividend record), `app/advisor/riskband.py` (`to_risk_level`: Conservative / Balanced / Growth -> conservative / moderate /
    aggressive; portfolio bands; `band_label` -> fits / below / above; limits reused from `app/portfolio/risk.py`), `scripts/advisor_ic.py`
    (monthly Spearman IC with n; synthetic fixture or CSV only, no database option). 8 `ADVISOR_*` settings. No model call, no route, no change to
    debate or faithfulness code.
  - Tests (fixtures only): `tests/test_advisor_scorecard.py` (23), `test_advisor_goals_bands.py` (16), `test_advisor_sector_proxy.py` (6),
    `test_advisor_ic.py` (5). `python -m pytest` in `trader/backend` (`trader\.venv`): **1,190 passed, 7 skipped**; at the root (`venv`):
    **550 passed, 2 skipped**. Both suites were run before each of the three code commits, on exactly the staged files.
  - Measured (synthetic, dev laptop): 100-stock scorebook plus ranks for all 5 goals **0.34 s** (800 days per stock) and **0.42 s** (2,479 days,
    10-year length); 500 re-ranks 0.30 s. IC script on a random fixture: 29 months, n 30, mean IC 0.0048 (expected near 0; shows only that it runs).
  - Team to confirm: goal weights (balanced = equal over 6 families), the bands (conservative 8-16 / 8-20, moderate 12-22 / 15-30, aggressive
    18-32 / 25-45, % a year / %), stability cap at the band midpoint, cluster correlation 0.5 and overlap 120 days, low-volume 0.2 x median, stale
    5 days, gap 10 days, 1 year = 250 trading days, 1 month = 21.
  - Not done / known: nothing run on `demo-v5` or the database (metrics, filter effect, groups and IC on real prices unmeasured); the stock-level
    stability and preserve filters compare one stock with a PORTFOLIO band and may exclude many stocks (measure first); scorecard items are not
    persisted; beta, income, quality, value, Shariah, real sectors not scored (no data).
  - Files touched: `backend/app/advisor/{__init__.py, data.py, scorecard.py, sector_proxy.py, goals.py, riskband.py}`, `backend/app/core/config.py`,
    `backend/.env.example`, `backend/scripts/advisor_ic.py`, `backend/tests/{test_config.py, test_advisor_scorecard.py, test_advisor_goals_bands.py,
    test_advisor_sector_proxy.py, test_advisor_ic.py}`, `docs/advisor/advisor-scorecard.md`, `docs/decisions.md` (D44), this file,
    `docs/ai_usage_log.md`, `../docs/status.md`, `../docs/ai_usage_log.md`.
  - **Exact next step:** (done as B2b, see the entry above) optionally, with the team's agreement, run `build_scorebook` read-only on `demo-v5` (database mode) to see the filters'
    effect and the groups, and the IC script on a CSV export; then prompt B3 (starter portfolio), built on `AdvisorData.scorebook`, `rank`,
    `band_label` and the proxy groups.

- **Question gap closed in `/suggest`'s reuse (2026-12-09, `feature/advisor`), done with fakes.** `app/portfolio/debates.py` `DebateSource.stored`:
  a stored run made with a question (`POST /debate` with `question`; blank counts as none) is never reused, with or without an evidence key, because
  its context was ranked for that question and a suggestion runs the plain debate. The skip reason says so ("made with a question ... plain debate"),
  and both reasons appear when runs are skipped for a question and for other evidence. Counter `rejected_question`. No change to debate or faithfulness
  code. Tests: 3 more in `tests/test_suggest_evidence.py` (same-hash run with a question not reused, one without reused even when older, blank
  question, rule without an evidence key, both reasons). `trader/backend` **1,140 passed, 7 skipped**; root 550 passed, 2 skipped.
  Read-only count on the configured debate database: of the 29 stored runs reusable before, **3 were made with a question** (now skipped), 26 without.
  **Exact next step:** prompt B2 (done, see the entry above).

- **B1 follow-up: `/suggest` debates on the Mizan evidence, reuse only on the same evidence (2026-12-09, `feature/advisor`), done with fakes.**
  - `get_store_factory` (`app/api/portfolio.py`): with `EVIDENCE_SOURCE=mizan` a new debate started by `/suggest` reads the same Mizan store as
    `POST /debate` (demo-v5 in database mode); an unloadable store raises `EvidenceStoreError` with the reason. Commit `5578f82`.
  - Stored-run reuse (`app/portfolio/debates.py`): the key was (ticker, as_of, horizon, level, current templates), with no snapshot or hash. Now, when
    an `evidence_key` is given (the API always gives one, `get_evidence_key`), the run's `bundle_hash` must equal the hash the debate's own
    `build_debate_context` computes on the current store. A run made on other evidence, or with no hash, is not reused, and the reason names its snapshot.
    Identical evidence under a new snapshot name is reused (same bundle_hash). No `evidence_key` (model-free unit tests, `verify.py`) keeps the old rule.
    Commit `07a894a`.
  - Tests: `tests/test_suggest_evidence.py` (9: factory, other snapshot not reused, same snapshot reused, identical evidence renamed, no hash,
    unreadable store, the real pipeline's stamp, `POST /suggest` end to end); the two API fixtures override `get_evidence_key` with None.
    `trader/backend` **1,137 passed, 7 skipped**; root 550 passed, 2 skipped.
  - Affected stored runs (read-only count on the configured debate database and demo-v5): 31 runs, all made on `mizan:demo-v3` (29 ok, 2 failed);
    29 reusable under the old rule, all with a bundle_hash; under demo-v5 **29 have the same evidence, 0 other, 0 uncheckable**, so none is
    blocked today. Control: one trading day later the hash differs for 29 of 29.
  - Known: (the question gap is closed, see the entry above.) `/suggest` now loads the store even when only stored runs are used (warm at startup in Mizan mode).
  - **Exact next step:** prompt B2.

- **Advisor B1, data access and the two universes (2026-12-09, branch `feature/advisor`), done with fakes; one read-only run on the configured data.**
  Plan: `docs/advisor/advisor-build-plan.md`. Map of who reads what and whether `demo-v5` reaches it: **`docs/advisor/advisor-data-map.md`**.
  - Done: `app/portfolio/prices_db.py` (`DbPriceFrames` over Mizan's `DbPrices` memory cache; `prices_from_database`), `MarketData.from_database`,
    `get_market` reads `evidence.prices` in database mode (`EVIDENCE_SOURCE=mizan`, `MIZAN_EVIDENCE_SOURCE=database`, `MIZAN_DATABASE_URL`) for the Mizan
    snapshot's tickers plus `universe.json`; files stay the default. `app/advisor/data.py`: scoring universe (>= `SCORING_MIN_DAYS` 250 trading days up to
    as_of), debate universe (`universe.json`, 25), `can_debate`, `evidence_depth` (full_text / titles_only / prices_only, the ticker's own items up to
    as_of), `lot_size` (always `assumed`: `LOT_SIZE_PSX` = 1, TO CONFIRM), `facts`. Mizan: `DbPrices.has()`. Settings `MIZAN_PRICE_CACHE_TTL_S`,
    `SCORING_MIN_DAYS`. No change to debate or faithfulness code.
  - Tests: `tests/test_advisor_data.py` (14), `tests/test_prices_db_market.py` (10, fake database); Mizan `tests/test_prices_db.py` (+1).
    `python -m pytest` in `trader/backend`: **1,128 passed, 7 skipped**; at the root: **550 passed, 2 skipped**.
  - Checked once on the configured data (read-only, counts only, nothing printed from `.env`): `demo-v5` 78,413 store items; prices for 100 tickers to
    2026-12-08 (8.6 s first read, 1.1 s from memory); scoring universe 100, debate 25; of the 25, 10 full_text and 15 titles_only.
  - Not done / known: (fixed in the follow-up above: `/suggest`'s new debates now read the Mizan store); the scoring candidates are today's KSE-100 (survivorship for an earlier as_of); no freshness check in the scoring
    universe (B3's stale screen); lot size and fees TO CONFIRM.
  - Files touched: `backend/app/{portfolio/prices_db.py, portfolio/market.py, api/portfolio.py, core/config.py, advisor/__init__.py, advisor/data.py}`,
    `backend/.env.example`, `backend/tests/{test_config.py, test_advisor_data.py, test_prices_db_market.py}`, `../mizan/data/evidence_db.py`,
    `../tests/test_prices_db.py`, `docs/advisor/advisor-data-map.md`, this file, `docs/ai_usage_log.md`, `../docs/status.md`, `../docs/ai_usage_log.md`.
  - **Exact next step:** prompt B2 (scorecard, goals, risk bands in `app/advisor/`), built on `AdvisorData.prices` and `universes`. (The store
    factory point is done, see the follow-up above.)
- **Bridge maps `corporate_notice` (2026-12-08).** Mizan snapshot `demo-v5` (KSE-100) has 40 items of the Mizan type `corporate_notice` (a results-page
  row with no figures: AGM, book closure); the bridge refused them, so a store built from `demo-v5` failed. Now mapped to `filing`
  (`app/bridge/mizan.py`, 1 test in `tests/test_bridge_mizan.py`). Suite **1,104 passed, 7 skipped** on Windows (the extra skip is the `#!` stand-in).
  Checked: `load_mizan_store` on `demo-v5` from files: 78,413 items with derived ones, 7.5 s (`demo-v4`: 4,853 items, 0.4 s). New tickers still
  need a `universe.json` entry before the API accepts them. **Next step:** none required; pin `MIZAN_SNAPSHOT_NAME` to choose a snapshot.
- **Codex reasoning effort (2026-12-08, D43), done with stand-in CLIs only.** `effort` on `POST /debate` and `POST /lookup`, `CODEX_REASONING_EFFORT`,
  `CodexCLIClient(effort=...)` adds `-c model_reasoning_effort=...`; recorded model name `default (effort low)`. Also: lower-case tickers in the router
  (`LUCK` only in capitals) and the Codex/Claude binary resolved with `shutil.which` (Windows `codex.cmd`). Suite **1,104 passed, 6 skipped**.
  **Not done:** no real Codex run with the flag; speed and quality at low effort not measured. **Next step:** run one debate at low and one at high and compare
  time, tokens and the faithfulness composite.
- **Two search bars (2026-12-05, D42), done with FakeLLM and stand-in CLIs only.** New `app/search/router.py` (rules), `app/search/lookup.py`,
  `app/api/search.py` (`POST /route`, `POST /lookup`); `tests/test_search.py` (23); `tests/record_flutter_samples.py` also records the search replies.
  Full suite **1,093 passed, 6 skipped**. Checked in headless Chromium with the Flutter web build and the Codex stand-in: a lookup, a redirect sent
  to the debate, and a data question typed in the analysis bar. **Not done:** no real model answer; router word lists not tried on real questions.
  **Next step:** with `codex login` done, run the lookup command in `../docs/integration.md` ("Two search bars").
- **Model backends Local / Claude / Codex (2026-12-05, D41), done with stand-in CLIs only.** New `app/llm/cli_client.py` (`claude_cli`, `codex_cli`),
  `app/llm/backends.py`, `openai` provider; `backend` on `POST /debate` and `POST /suggest`, `GET /model/backends`; 14 settings in `.env.example`.
  Tests: `tests/test_cli_backends.py` (15, incl. the whole L2 pipeline through each CLI client); full suite **1,070 passed, 6 skipped**.
  **Not done:** no real Claude or Codex answer (no signed-in CLI in the build environment); the suggestion idempotency check ignores `backend` for
  an already-stored suggestion. **Next step:** run the short test in `docs/integration.md` ("Model backends") with your own logins.
- **First real-model debate (2026-12-07, lab PC, RTX 3080):** with the Ollama context fixed at 4096 the debate failed (prompts cut, judge answer
  rejected). Added `OLLAMA_NUM_CTX` (default 8192): `app/core/config.py`, `app/llm/__init__.py`, `.env.example`, `tests/test_config.py`,
  `tests/test_llm_cache_factory.py`. Checked: `python -m pytest` 1,060 passed, 6 skipped; one HBL debate (2 days, L1, `demo-v3` from the database,
  `qwen3:8b`, `DEBATE_MAX_OUTPUT_TOKENS=2048`) returned 200 in 74 s with no truncation in the Ollama log. One run only, no accuracy claim. Known:
  the LLM cache key ignores the context size; the HBL debate saw only price-derived items (its newest announcement is older than the 30-day window).

- **Warm start (2026-12-07):** with `EVIDENCE_SOURCE=mizan` the store is loaded at app startup (`warm_evidence_store` in `app/api/evidence.py`,
  lifespan in `app/main.py`); a failure is logged and the app starts anyway. `tests/test_warm_start.py`; suite 1,059 passed, 6 skipped.

- **Central Postgres (2026-12-07, Mizan D23):** the bridge reads the Mizan snapshot from the database when `MIZAN_EVIDENCE_SOURCE=database` and
  `MIZAN_DATABASE_URL` are set (files otherwise, and as a logged fallback). Files: `app/bridge/mizan.py`, `app/api/evidence.py`, `app/core/config.py`,
  `.env.example`, `requirements.txt` (psycopg), `tests/test_bridge_mizan_db.py`, `tests/test_config.py`. Checked: `python -m pytest` 1,057 passed,
  6 skipped; `load_mizan_store` read `demo-v3` from the real database. Not done: a debate with a real model.

- **Pointer (2026-12-03):** the project-wide status is in the repo-root `docs/status.md` (section 2026-12-03); the central Postgres data-layer decision is D23 in the repo-root `docs/decisions.md`. This log is otherwise unchanged.

- **FYP integration (2026-12-01, D40), on branch `claude/project-thread-5s7d6l` of the Mizan backend repo.** This repo is now `trader/` inside
- **Flutter recordings (2026-12-01):** `backend/tests/record_flutter_samples.py` writes real `POST /debate` and `GET /debate/{id}/faithfulness` replies (scripted FakeLLM, synthetic Mizan snapshot) that the Flutter app's tests read. The Flutter web app needs its origin in `CORS_ORIGINS` (default is port 3000 only).
  it. Done: the Mizan bridge (`app/bridge/mizan.py`), settings `EVIDENCE_SOURCE`, `MIZAN_ROOT`, `MIZAN_SNAPSHOTS_DIR`, `MIZAN_SNAPSHOT_NAME`,
  `DEBATE_QUESTION_RANKER`, the API reading a Mizan snapshot, tests `tests/test_bridge_mizan.py` and `tests/test_integration_smoke.py`.
  Checked: `python -m pytest` in `trader/backend`: 1,055 passed, 6 skipped. Not done: a real Qwen3-8B run on the lab GPU through Ollama; a
  run on the real `demo-v3` snapshot. Run guide: `../docs/integration.md` (repo root). **Exact next step:** on the lab box, run one debate
  with `EVIDENCE_SOURCE=mizan LLM_PROVIDER=ollama LLM_MODEL=qwen3:8b` and record tokens, seconds and whether the prompts fit the context.

- **Final review (2026-11-14), done; read `docs/final-review.md` first.** No feature was added.
  - **Two bugs fixed,** each with tests that fail without the fix:
    - (H1) a faithfulness retry whose re-check lost a check (L1 call failed, or an L2 check did not run) was kept as "improved" and skipped the confidence cut. Now the original is kept (`lost_on_recheck`).
    - (M1) de-duplicated PSX notices listed later re-postings, and a fetch-time REVOKED tag, in API answers for an earlier as_of. Now `EvidenceItem.visible_on(as_of)` is applied in the bundle, `store.get` and `qual_items`, and `EvidenceBundle` refuses a later-dated report. The 4 stored runs keep identical hashes.
  - **Other changes:**
    - Frontend banned-wording scans now use the backend's full list.
    - README status corrected.
    - `permissions.md` now records the tracked PSX-derived extracts, the Dawn text in screenshot 14, and that evidence goes to LLM providers.
    - The About page lists every unconfirmed default.
  - **Tests:** pytest **1039 passed** (6 skip on a fresh clone without the snapshots); vitest **71**; lint and build clean.
  - **Mutants:** 25 throwaway mutants of the rule-enforcing code, results in the review.
  - **Your decisions from the review:**
    - (a) rewrite git history to drop the 30 removed screenshots before the first push, or not;
    - (b) confirm with PSX and Dawn that redistribution of the tracked extracts and sending evidence to LLM providers are covered;
    - (c) one definition of a "right" call (outcome tracker: no flat band; testkit: 0.5 %).
  - **Files touched:** `backend/app/{schemas.py, evidence/bundle.py, evidence/store.py, evidence/reader.py, faithfulness/pipeline.py}`, `backend/tests/test_final_review_{lookahead,policy}.py`, `frontend/src/lib/wording.test.ts`, `frontend/scripts/screenshots.mjs`, `frontend/src/app/about/page.tsx`, `frontend/src/components/evidence-item.tsx`, `README.md`, `docs/{permissions,final-review,decisions,faithfulness,progress,ai_usage_log}.md`.
  - **Exact next step:** unchanged (the testkit run below, then Prompt 10).
- **Status (testkit prompt, 2026-11-14):** `testkit/` is built and tested (77 tests; `python -m pytest` in `backend/` now collects them too: 1019 passed) but **no real model or chat answer exists yet**: `testkit/responses/` is empty on purpose. **Exact next step for the testkit:** (1) `python -m testkit.app_runner --llm configured --runs 1 --level L1` (about 30 debates, about 6 days on the free tier, resumable; cost table in `testkit/README.md`); (2) paste `python -m testkit.prompt Qnn` into new Claude and ChatGPT chats (web search off), import with `python -m testkit.import_responses` (model name, plan, web search, UTC time are required); (3) `python -m testkit.score`, `python -m testkit.blind generate`, two people label, `python -m testkit.blind agree`, `python -m testkit.report`. Prompt 10 (below) is otherwise still next.
- **Earlier status:** Prompt 8 (backend) and the **frontend prompt** (all screens against the existing API, 2026-11-14) done and committed; next: **Prompt 10** (as the Prompt 8 brief says). Still **your decisions / to do** (earlier ones unchanged): (1) the exact wording of the PSX and Dawn emails in `docs/permissions.md`; (2) the D27 points (VIX, SBP, EIA `CONTACT_EMAIL`); (3) the D28 price-limit schedule;
  (4) every D30 / D33 assumption; (5) D31's label rule; (6) every D34 and D35 default; (7) every D36 default; (8) every D37 default; **(9) every D38 default: the questionnaire and its cut-offs, the level table, the risk-fit weights, `BUY_CONFIDENCE_MIN` / `SELL_CONFIDENCE_MIN` 0.6, `LIQUIDITY_MAX_SHARE` 5 %, and above all the fees, the lot size (1 share) and the tick (0.01 PKR), all marked TO CONFIRM**;
  (10) fill the two label columns of `backend/tests/data/claim_labels_blank.csv` and run the label check; (**first**) your `backend/.env` still says `SNAPSHOT_NAME=psx-12m-2026-11` (I do not touch `.env`): change it to `psx-full-2026-11` (the verify command sets it itself).
- **Current prompt:** none in progress. **Follow-up (2026-11-14, five small fixes):** `PUT /holdings/{id}` (id kept; the frontend edit uses it, the PUT /profile workaround is gone); `GET /health` now carries `snapshot_name` and `as_of` (null, still 200, when no snapshot); the dashboard snapshot card reads them from /health (it still calls /market/context for the per-series ages only); `docs/screenshots` keeps 6 files, the rest are git-ignored (how to regenerate: `docs/screenshots/README.md`); screenshot review found and fixed two bugs: the dashboard AI-model row printed `[object Object]` (now the model name), and on a narrow screen the active nav tab was out of view (it is scrolled into view). **Dawn mojibake: NOT reproduced and NOT fixed at the source** - the cached Dawn feeds (valid UTF-8, declared UTF-8) and all four snapshots' `items.jsonl` contain no `â€` / damaged characters, and every reader opens them as UTF-8; the earlier observation was most likely a console display issue (UTF-8 read as Windows-1252). No backend change or repair was made; the frontend `repairMojibake` fallback stays. If you see `â€¦` in the running app, tell me where (URL / item id) and I will look again.
  **Review fixes (2026-11-14, four items, one commit each, all four now fixed):** (1) paper gain = paper cash + paper positions - what the sale of real holdings put into cash, against the paper starting cash; `GET /paper/portfolio` has `paper_gain_pkr`, `real_holdings` (profile positions, shown apart on the page, never in equity), `real_holdings_value_pkr`, `real_sale_proceeds_pkr`; new nullable column `paper_portfolios.profile_sale_net_pkr` (added to an existing DB automatically; sales of real holdings made before this change are not separated); (2) `POST /suggest` is idempotent: same profile, as_of, horizon, level, max_debates (and stocks) returns the running job (`reused: "running"`) or, when no `tickers` are given, the stored suggestion as an already-done job (`reused: "stored"`); the Start button is disabled from the click until the answer; (3) evidence page shows 50 items, "Load N more", and "Showing 50 of 58"; date filter unchanged; (4) the portfolio date label no longer wraps on desktop. Tests: pytest 942, vitest 60; lint, build clean; screenshots 14 and 16 retaken (on a DB copy where a suggestion was accepted). Not done: no way yet to force a new run of an identical stored request.
- **Done (frontend prompt):** `frontend/` now has every screen: first-visit warning modal + persistent footer line; `/` Dashboard (backend health, snapshot name and newest as_of, model status); `/profile` (profile form, 8-question questionnaire with points, cut-offs and override rules shown live, Shariah toggle disabled with the backend's reason); `/holdings` (add / edit / delete); `/suggestions` (start `POST /suggest`, poll `/jobs/{id}`, past suggestions) and `/suggestions/[id]` (BUY / SELL / TRIM / HOLD / NO ACTION cards: size in PKR and shares, stop, target with "average after fees" beside it, past 10th-90th range with dates and base-rate id, feasibility paragraph, no-debate reason, contested with both directions, evidence-id chips); `/debates` and `/debates/[runId]` (bull, bear, judge, claims with evidence ids, faithfulness panel with composite, abstain / contested, plain vs final prediction); `/evidence` (date, type, source, id; Dawn headline + link + snippet <= 200 chars + "Source: Dawn"; an earlier as_of hides newer items and says how many); `/portfolio` (paper portfolio, fills, outcome tracker); `/about` (credit to Isam's repo). One `request()` / `readError()` turns every API failure into a readable sentence; every screen has loading, error (with retry) and empty states. API base URL from `NEXT_PUBLIC_API_URL`.
- **No backend endpoint was missing.** (Superseded by the follow-up above: editing a holding now uses `PUT /holdings/{id}`, and the dashboard reads the snapshot name and newest as_of from `/health`. The two original workarounds, `PUT /profile` with the holdings list swapped and `GET /market/context`, are gone.)
- **Done (Prompt 8):** `app/portfolio/` (risk, market, fees, sizing, paths, simulate, debates, builder, wording, schemas, tables, paper, jobs, verify), `app/eval/outcomes.py`, `app/api/portfolio.py` (15 endpoints), the tables `profiles`, `holdings`, `suggestions`, `paper_portfolios`, `paper_positions`, `paper_trades` (created by `make_engine`), CORS PUT / DELETE, 18 settings (D38); docs: new `docs/portfolio.md`, D38, architecture.
- **Half-done:** nothing. **Not done:** no real model call (a new debate in `/suggest` is tested with FakeLLM through the real faithful pipeline at L0, and with a stubbed pipeline for the quota path); fees / lot / tick not checked against PSX or a broker; adding to an existing holding, short selling, dividends, tax, slippage, the Shariah filter (no verified list) not modelled; jobs are in memory; the portfolio's "reached the target" is measured at the end of the horizon with no stops (the per-pick path walk is first-touch); the banned-wording scan is tested over the suggestion, the outcome, the paper state, the questionnaire, the scores and the job error text, but not over every possible error message.
- **Files touched:** new `backend/app/portfolio/*.py` (14), `backend/app/eval/outcomes.py`, `backend/app/api/portfolio.py`, tests `tests/{portfolio_helpers,test_portfolio_units,test_portfolio_builder,test_portfolio_paper_outcomes,test_api_portfolio,test_portfolio_review}.py`; changed `app/core/config.py`, `app/db.py`, `app/main.py`, `.env.example`, `tests/test_config.py` (the new names only); docs `portfolio.md`, `decisions.md`, `architecture.md`, this file, `ai_usage_log.md`.
- **Frontend commands (from `frontend/`):** `npm run lint`, `npm run build`, `npm test` (vitest, 71 tests since the final review); with the backend and `npm run start` running: `npm run screenshots` (Edge through playwright-core; writes `docs/screenshots/*.jpg`, 36 files, desktop 1440 px and mobile 390 px). Backend used for the screenshots: `SNAPSHOT_NAME=psx-full-2026-11 LLM_PROVIDER=fake SUGGEST_STORED_ONLY=true SUGGEST_ACCEPT_OLDER_TEMPLATES=true DATABASE_URL=sqlite:///<a COPY of data/faithful_trader.db> uvicorn app.main:app` (a copy, so your profile and paper portfolio are not touched).
- **Test commands (PowerShell, repo root):** `.venv\Scripts\Activate.ps1; cd backend; python -m pytest; cd ..` (**1039 passed** since the final review; before it **1019 passed**: 942 backend + 77 testkit, which `backend/pyproject.toml` now also collects). Verification (no model; writes 5 suggestions and the outcomes of the 3 stored runs to `data/faithful_trader.db`): `cd backend; python -m app.portfolio.verify [--no-record] [--json out.json]`.
- **Known problems (frontend):** (the Dawn "damaged characters" were checked and are not in the stored data, see the Follow-up above; the UI keeps its display-only `repairMojibake`). No stored suggestion contains a BUY, so the BUY card and the paper **fills** table are tested with fixtures but were never seen on real stored data. A new debate cannot be started from the UI (`/suggest` uses stored runs; no model). The experience level only changes the plain-language help boxes. `npm install` needed `--legacy-peer-deps` (shadcn's babel peer). Only 6 screenshots are committed (the folder is 8.5 MB locally).
- **Known problems:** everything in the Prompt 6, 7 and 7b handoffs; the stored runs were made with the v1 prompts, so the verification uses `SUGGEST_ACCEPT_OLDER_TEMPLATES=true` (named on every pick); at the profile's 2 days the DGKC and PPL runs (5 days) cannot be used, so those suggestions have no debate; with 0.4 % round-trip fees a 0.5 % target is a 0.9 % price move, and against a 2 x ATR stop the history shows a high "target first" rate with a **negative** average after fees (the paragraph says so); every simulated share rests on about 125 (2-day) or 50 (5-day) non-overlapping windows; the universe-wide shortlist's top stocks have no stored debate, so without a model they are NO ACTION.
- **Exact next step:** the testkit run in the Status line above (real answers are the only thing missing there), then Prompt 10 (read `docs/portfolio.md` and D38 first; the UI now shows the notice on every suggestion, the reasons with evidence ids, contested with both directions, the binding cap, the hit rates next to the negative averages, the feasibility paragraph, the exclusions and the job progress, so the carry list below is about data and confirmation). Carry: confirm the fees, lot and tick; one fresh v2 debate per shortlisted stock when the daily budget allows (the stored runs are v1); the testkit can call `resolve` on past as_of dates of the snapshot.

---

## Prompt log

### Prompt 1: scaffold backend, frontend, docs and reuse map (2026-11-11)

**Done**
- Python 3.12.10 installed (winget) and `.venv` created; `backend/requirements.txt` pinned to resolved versions.
- `backend/app/core/config.py` (pydantic-settings, absolute `backend/.env` path, faithfulness thresholds),
  `app/llm/base.py` (Protocol `complete_json` + `name`, errors), `app/llm/fake.py` (scripted FakeLLM),
  `app/llm/__init__.py` (`get_llm`), `app/schemas.py` (EvidenceItem, EvidenceBundle, Prediction), `app/api/health.py`,
  `app/main.py` (CORS for localhost:3000), package stubs with docstrings.
- Tests: `test_health.py`, `test_fake_llm.py`, `test_schemas.py`, `test_config.py`; `conftest.py` blocks network and
  ignores `.env`.
- Frontend: Next.js 16 + Tailwind 4 + shadcn (Base UI) + next-themes; Inter; blue accent; `--gain` / `--loss`
  tokens; `src/lib/api.ts` (`NEXT_PUBLIC_API_URL`), `src/components/ai-warning.tsx`, `health-card.tsx`, `theme.tsx`.
- Docs listed in the Handoff block; `.gitignore`; `backend/.env.example`; `frontend/.env.example`.

**Not done**
- No browser (visual) check; no frontend unit tests (only lint + build).
- `/permissions` check of the deny rules is for the user.
- Nothing copied from the teammate repo yet (by design; see `docs/reuse.md`).

**How checked**
- `python -m pytest` in `backend/`: 57 passed, 1 warning (D5).
- `npm run lint`: no problems. `npm run build`: compiled, TypeScript passed, `/` prerendered.
- Smoke test: started uvicorn and `npm run start`; `GET /health` returned
  `{"status":"ok","version":"0.1.0","llm_provider":"fake","live_fetch":false}`; the page returned HTTP 200 and contained
  the warning text; `/health` with `Origin: http://localhost:3000` returned `access-control-allow-origin` for it.

### Prompt 2: swappable LLM layer (2026-11-11)

**Done**
- One `LLM` interface for `fake`, `groq`, `gemini`, `openrouter`, `anthropic`, `ollama`; every call can return metadata
  (`complete_json_with_meta`). Structured output with fallbacks, one corrective retry, retry on 429/5xx with backoff and
  `Retry-After`, per-provider rate limiter, disk cache (successes only), typed readable errors, key masking, `FlakyLLM`,
  self-test CLI, `GET /model/health` (503 when unreachable) and a row on the frontend status card.
- Copied (with header and tests): `ollama.py`, `selftest.py` from the teammate repo (see `docs/reuse.md`).

**Not done**
- OpenRouter, Anthropic and Ollama were not called for real (no keys / no server here); covered by mocked-transport tests.
- `ask.py` not copied (by instruction; planned for the debate prompt).
- No browser check of the status card.

**How checked**
- `python -m pytest` in `backend/`: 132 passed (57 earlier minus 1 removed obsolete test, plus 76 new), 1 warning (D5).
- `npm run lint`: clean. `npm run build`: compiled.
- `python -m app.llm.selftest` run for real: Groq `openai/gpt-oss-120b` ok (769.8 ms, 248 prompt / 101 completion tokens,
  1 attempt); Gemini `gemini-3.5-flash` ok (3384 ms, 56 / 16 tokens); also `gemini-3.1-flash-lite` ok (3591 ms). A wrong Groq
  model name produced the readable `ModelNotFound` message with the provider's model list. `gemini-2.5-flash` produced a
  `ModelNotFound` that quotes Google's own "no longer available to new users" text (client fixed to show it).

### Follow-up to Prompt 2: token budget and model fallback (2026-11-11)

**Done**
- `LLM_TPM` token-per-minute limiter (estimate before, real usage after, waits with a log line); `LLM_TPD` daily counter per
  provider and model in `data/cache/llm_usage.json` with a readable `QuotaExhausted`; `LLM_FALLBACK_MODELS` same-provider
  fallback with `meta.model` and `meta.fallback_from`; `LLM_MAX_OUTPUT_TOKENS` on every call; `/model/health` `usage` block and
  status-card rows; docs D19-D21.

**Not done**
- No real provider call for the new code; no browser check of the card; a 503 from `/model/health` carries usage in the JSON
  but the card does not show it.
- Requests per minute are still shared per provider, not per model.

**How checked**
- `python -m pytest` in `backend/`: 157 passed (132 earlier + 25 new), 1 warning (D5). Two earlier tests had one assertion
  adjusted: the `.env.example` safe-defaults list (3 new names) and the `/model/health` key set (new `usage`).
- `npm run lint`: clean. `npm run build`: compiled.

### Prompt 3: PSX quantitative data layer (2026-11-11)

**Done**
- Copied and adapted the polite fetch core, `DpsSession`, tickers, snapshot writer/verifier and the price loader with their tests
  (`docs/reuse.md`); two `PriceSource` implementations (`psx_dps`, `psxdata`) behind one loader with a fallback policy that never
  fires after a refusal; universe of 29 stocks; indicators (returns 1/5/20, 20-day volatility, ATR(14), RSI(14), SMA20/50 and
  position, volume z-score, 20-day median traded value, 52-week distances, overnight gap, relative strength vs KSE-100, price-limit
  proximity, unadjusted-jump flags) as pure causal functions; price and indicator items; macro items with the as-of rule; snapshot
  CLI; four read-only API endpoints.
- Live comparison of the two sources on 10 tickers (see `docs/data-sources.md`): 20 of 20 fetches ok, identical rows, ENGRO stale,
  prices unadjusted, limit looks like 10 %. Primary `psx_dps`, fallback `psxdata`.
- Real build: 5 tickers (OGDC, HBL, LUCK, FFC, HUBC), 2026-09-12 to 2026-11-11: 582 items (210 price, 210 indicator, 162 macro).

**Not done**
- FRED, yfinance: built, tested with fakes, off, not called live. FRED terms forbid caching (D24).
- Frontend (nothing in Prompt 3's list). No full 29-ticker snapshot (20 tickers never fetched). No real refusal ever happened, so the stop-on-refusal path is tested only with fakes.

**How checked**
- `python -m pytest` in `backend/`: 332 passed, 1 warning (D5) (157 earlier + 175 new). Two earlier test files had one list adjusted (`test_config.py` safe defaults).
- Real runs: `python -m app.data.quant.compare_sources --live` (24 history requests, no refusal) and `python -m app.data.build_snapshot --name verify-5tickers-2026-11 ... --live`
  (582 items; manifest sha256 `01771b68...`); API smoke against that snapshot (200 / 404 / 422 / 503 paths).
- Offline reproducibility: a cache-only rebuild of the same 5 tickers under another name (no `--live`, no network) gave the same 582 items, the same `items_sha256` (`01771b68...`) and identical raw file hashes; the rebuild folder was deleted afterwards.
- Bugs found by tests and fixed: `refresh` served the cache when live was off; the page cache's glob matched its own metadata files. Found in review and fixed: the builder dropped index warnings (manifest showed none for the dropped duplicates), and index items pointed at a company page URL.

### Prompt 3 fix: official global series, verified universe, corporate-action adjustment (2026-11-11)

**Done**
- FRED replaced by Treasury (10 Yr), EIA (Brent) and Fed H.10 (broad dollar) after reading each site's terms (recorded in `docs/data-sources.md`, D27); Cboe VIX skipped
  (terms forbid storing); SBP not used (HTTP 403 to automated fetches). Frankfurter USD/PKR kept with STALE and an explicit age (items and API).
- Dated price limit (`PRICE_LIMIT_SCHEDULE`, 10 % current; older values not guessed; you confirm).
- Corporate actions: clean-ratio back-adjustment ("adjusted by inferred factor") with the raw close kept, point-in-time, and exclusion of windows that cross an
  unexplained break. LUCK 2025-04-28 (-79.51 %) -> factor 5, UBL 2025-06-23 (-50.05 %) -> factor 2.
- Universe checked live (30 symbols, 5 s apart, no refusal): all 29 trade through 2026-11-11 with matching names; ENGRO is ENGROH; 25 stocks kept (five illiquid dropped).
- Snapshot `psx-12m-2026-11`: 25 tickers x 248 price and 248 indicator items each, plus 1,739 macro items (BKTI 248, KSE100 248, OGTI 248, USDPKR 239, USD_BROAD 254, BRENT 252, US10Y 250).

**Not done**
- No fresher official USD/PKR source; yfinance never called; KSE-100 membership not recorded; the Treasury/EIA/Fed/Cboe/SBP terms were read by helper agents, not by you.

**How checked**
- `python -m pytest` in `backend/`: 379 passed, 1 warning (D5) (332 earlier: net +47 after the FRED tests were removed and new ones added: macro parsers and as-of rules for the new series,
  corporate actions on hand-made series including no-look-ahead across a split, dated limit, universe check with a refusal, API age and corporate actions, manifest).
  Earlier tests changed: `test_config.py` (setting names), `test_api_quant.py` / `test_tickers.py` (sector wording, `verified_on`), `quant_helpers.py` (fake macro client).
- Live: universe check (30 history facts and 30 company pages, no refusal); the three new series fetched once (5 requests); the snapshot build (`--live`, one new Frankfurter request).
- Offline reproducibility: a cache-only rebuild gave the same item count (14,139), the same `items_sha256` (`5b136d57cb0a62ed7851d9aaf230ef61e7cf677f4008c994062460caadae4d5d`) and the same raw file hashes.
- Bug found by a test and fixed: moving averages were left in adjusted prices on dates before a later split (now rescaled to the prices printed on that date). Bug found in the live run and fixed:
  the USD/PKR cache entry ignored the requested range.

### Prompt 4a: collect PSX qualitative evidence (2026-11-12)

**Done**
- Step 0 on its own: price-limit schedule from the PSX notice (7.5 % stepping to 10 %, D28); the cached histories fit it (52 moves at 7.5 % before 2024-05-27, 144 at 10 % since 2024-07-22).
- Terms and robots.txt of every source read first (helper agents, 2026-11-12) and recorded in `docs/data-sources.md` and D29: PSX used under D3/D7 (terms forbid robots), Dawn used with a flag, GDELT used with citation; Tribune, Business Recorder, Profit, Mettis, The News and FIPI/LIPI skipped.
- Announcements (with PSX's tab as category), results (EPS, payout, book closure, derived ex-dividend date), Dawn news, GDELT tone; alias matching with the matched alias on each item; de-duplication; as-of tests; snapshot `--qual`; three endpoints; copied `pdf_extract` and `reports` with tests.

**Not done**: see the Handoff block.

**How checked**
- `python -m pytest` in `backend/`: 512 passed (379 earlier + step 0 changes + the new tests). Earlier tests changed: `test_config.py` (price-limit default and one safe default), `test_build_snapshot.py` and `test_corporate_actions.py` (price-limit schedule), `test_schemas.py` (two new tests only).
- Live check once (5 tickers, 2026-10-13 to 2026-11-12): see `docs/data-sources.md`; GDELT 429 stopped that source; the results table needed a second attempt with a longer timeout.
- Offline reproducibility: `build_snapshot --qual` from the cache twice gave 387 items and the same `items_sha256` (`7ed23ddd3ad94f986ae4b803705d33f646a2013fdac9d7f2a7c404d5c08412d0`); a test does the same with fakes, including a build that a source partly refused. API smoke against the real snapshot: 200, 404, 422, 503 paths.
- Bugs found and fixed on the way: a refusal threw away what the source had already collected (GDELT lost four queries); announcement repeats merged different notices three days apart; the stale-feed check counted a future-dated entry as fresh; "Systems Limited" would have matched the word "systems"; the per-source counts in the manifest were taken before merging.


### Prompt 4b: qualitative scoring, event-study calibration and signal cards (2026-11-12)

**Done**
- Advisor consulted before the design (look-ahead: expected moves at read time from `calibration(as_of)`, rules-only history, effective day everywhere, closed-year backfill windows) and at the end (leak review).
- Announcement backfill for the 25 tickers by calendar year (459 requests, no refusal; 14,369 items, oldest 2012-01-02); the results table cannot be back-filled (one page, about six months).
- Event schema and deterministic classifier with stored rule ids; three scorers (numbers, lexicon, LLM rubric with budget, cache and quote check; LM and FinBERT behind off switches); context fields;
  event study with `calibration(as_of)`; signal cards; daily summary; IC report; daily collection command; three endpoints; docs.

**Not done**: see the Handoff block.

**How checked**
- `python -m pytest` in `backend/`: 592 passed (512 earlier + 80 new). Earlier test changed: `test_config.py` (new safe defaults in the list).
- Look-ahead: a test appends later events and rewrites every later price and gets an identical `calibration(as_of)`; another reads past cards from two stores (with and without later events) and gets identical cards; bundles refuse a card dated after as_of.
- Real runs: backfill (live), five builds of `sig-2026-11-12` (LLM: 6 + 2 calls, then cached answers only; 21,882 tokens in total, confirmed by `data/cache/llm_usage.json`), API smoke on the real store (200 / 404 / 422; calibration as of 2020-06-30 uses 2,450 events vs 8,179 as of 2026-11-12).
- Bugs found and fixed on the way: "UNCONSOLIDATED" contains "CONSOLIDATED" (primary filing pick); the build crashed printing a non-breaking hyphen on the Windows console; 10 of 44 LLM answers were rejected for "..."-shortened quotes (now accepted only if every fragment is in the text, in order);
  results-table cards quoted our own generated title (now no quote for that source); a cache miss of one year skipped a whole ticker in cache-only reads.
- Found by the advisor's final leak review and fixed in a follow-up commit: a later results row could make an earlier "Financial Results" announcement a repeat (forward novelty);
  LLM answers depended on the build date (items left the 45-day window and lost their cached answer); PSX's "REVOKED" / "REVISED" tags, added after posting, were inside 128 scored titles;
  event flags carried run-specific text. After the fixes, stores truncated to 2026-10-28 and 2020-06-30 give the same cards (9,724 and 2,904, ids included), summaries and calibration as the full store.


### Prompt 5: evidence store, as-of bundles, context selection (2026-11-13)

**Done**
- First, three fixes in their own commit: `reliability` (supported / weak / no_history) and `reliability_by_horizon` on every signal card, "Source: Dawn" on Dawn cards and new Dawn items, the NeurIPS 2025 reference (D31). Then the permissions record (`docs/permissions.md`, D32, README "Limits of use", registry and docs wording).
- `EvidenceIndex` / `EvidenceStore`, `build_bundle`, `select_context`, `render_context`, BM25 search, the claim matcher, two API endpoints, settings, docs (D33), reuse map.
- Advisor consulted before the design (snapshot choice, read-time derived items, truncated-store look-ahead test, rendered-line cost, reliability edge cases, matcher normalisation, housekeeping).

**Not done**: see the Handoff block.

**How checked**
- `python -m pytest` in `backend/`: 673 passed (605 earlier + 68 new). Earlier tests changed: `test_config.py` (safe-defaults list, four new names), `test_qual_news.py` (Dawn text ends with its attribution).
- Look-ahead: for five seeded random dates, bundles and renderings from the full synthetic store equal those from a store built with nothing later (cards, summary, price context, series); a calibration for another date is refused by `build_card` (a deliberate leak made the test fail). Real data: OGDC as of 2026-10-30 and 2026-10-20 have no later items and no other tickers, and every id resolves to the same item through the store.
- API tests on synthetic data (200 / 404 / 422 / 503, no look-ahead, nothing fetches or calls a model); real-data renders for OGDC as of 2026-10-30 (default snapshot) and 2025-06-30 (a 25-ticker snapshot built cache-only outside the repo): see D33.
- Bugs found on the way: a date inside a cited id was read as a claimed date; the tone series were reduced to one item instead of one per series; greedy fill can keep a short line while skipping a long, higher-priority one (documented in D33, not a bug).


### Prompt 6: the plain bull / bear / judge debate, the combined snapshot and the base rate (2026-11-13)

**Done**
- Step 0: the builder reads qualitative items from every cached copy (the window-keyed cache could not see the year-long announcement backfill); `--live` refreshes GDELT, the results table and Dawn only. Snapshot `psx-full-2026-11` built once (live, 5 s spacing for PSX), `--end 2026-11-12`, 34,084 items: 6,200 price, 6,200 indicator, 18,600 base-rate, 1,734 macro (USDPKR 238, US10Y 250, BRENT 253, USD_BROAD 249, three indices), 1,162 announcements, 88 filings, 33 news, 67 tone.
  The `psx-12m` series are all in. GDELT refused with HTTP 429 on the second query (State Bank of Pakistan) and was stopped, as the rule says; nothing else was tried. Rebuilt cache-only: same item count, same `items_sha256` (`04a2622f8b89dbf1...`), same bytes. Only the manifest is committed; `SNAPSHOT_NAME` in `.env.example` names it.
- Step 1: base-rate items (D34), tested on hand-made series (an independent `statistics` computation of the percentiles, the 250-row window, matched and unmatched breaks, no look-ahead by cutting the series, mutation-checked).
- The debate (D35): schemas, versioned prompts with hashes, orchestrator with an optional rebuttal round, the LLM layer's one corrective retry, failure handling that stores the partial run, SQLite storage, three endpoints, CLI, diagnostics, docs. Advisor consulted once before the design (sequencing the snapshot after the base rate, the structural-only validators, shaping the output for Prompt 7, resolving cited ids only inside the evidence set,
  the retry test through the real client, raw text through the cache, the output-token and TPM limits, the API test setup); all its points were followed.

**Not done**: see the Handoff block.

**How checked**
- `python -m pytest` in `backend/`: 726 passed (673 at the start of the prompt). The retry, two-invalid and 502 tests drive the real `OpenAICompatClient` over a mocked transport with a dummy key (no network, no real key), **not FakeLLM**: FakeLLM has no corrective-retry loop, so it cannot test the retry. Every other debate test uses FakeLLM only. Earlier tests changed on purpose: `test_build_snapshot.py` (indicator count now counts `-IND-` ids and checks the base rates), `test_config.py` (new safe defaults), `test_qual_collect.py` (the helper takes a window, a refresh set and a macro loader; new tests added), `test_evidence_claims.py` (a new test).
- Prompt capture (`tests/test_debate.py`): every prompt sent in a run holds only ids that resolve at as_of, of the ticker or MACRO, none of another ticker or of a later date; the judge prompt holds only the cited evidence that was shown plus the base rate and the indicator, and lists an invented later id and another ticker's id as "not in the evidence set".
- **Real run 1: OGDC as of 2026-10-30, 2 days** (run `0899c8ed...`, `groq:openai/gpt-oss-120b`): status ok; 14 of 31 bundle items shown (2,148 of 2,200 estimated tokens); bull 5 claims (confidence 0.57), bear 1 claim (0.55), judge **abstained** (scores 2 and 1), range -2.87% to +3.72% (the base rate's 10th and 90th percentiles); 24,195 tokens (prompt 15,437, completion 8,758), 193 s, 4 model answers (the bear needed the corrective retry); flags none.
  All 23 numbers in the claims match their cited items (checked after the run with `check_number` against the union of cited items, 0 unmatched), after the hyphen fix below.
- **Real run 2: DGKC as of 2026-06-15, 5 days** (thin evidence: no announcement, one daily summary, no supported card; 9 items, 1,447 tokens). Three attempts, all stored: (a) `0a253082...` **failed**: Groq answered HTTP 429 (tokens per minute) for the judge, the client fell back to gpt-oss-20b (429 again) and qwen3.8-27b, whose judge answers were invalid twice (it wrote the range as 6.47 to 8.82, dropping the minus of -6.47, so the expected move was outside it) -> 502 path,
  raw answers stored; (b) `f1ed16e1...` **failed**: the judge on gpt-oss-120b was cut off at 2,400 output tokens twice (no `rationale`); (c) `5305d734...` **ok** with `DEBATE_MAX_OUTPUT_TOKENS=4000` (bull and bear answered from the cache, the judge used 3,703 prompt + 3,536 completion tokens): the default was then raised to 4,000. Prompts were not changed between attempts. Result of (c): judge **down**, expected -2.00%, range -6.47% to +8.82%, confidence 0.55, bull 0, bear 2. 31 numbers checked, 0 unmatched.
- **Real run 3: PPL as of 2026-10-20, 5 days, at the committed defaults** (run `5f75f0ed...`, a ticker and date never debated, so no cache hit): status ok, no 429, 130 s, 21,297 tokens (prompt 12,410, completion 8,887), 3 answers; 17 of 20 items shown. Judge **abstained** (bull 8, bear 8). The judge gave verdicts for **2 of the 10 claims** (B1, B2) although told to cover every claim: `flags` = `verdicts_missing:B3,B4,B5,R1,R2,R3,R4,R5` (the one flag that fired in three runs); scores of 8 and 8 rest on two verdicts; `decisive: none` on an abstention. Bear R5 argues "up-moves occur in 51.8% of windows, so a further fall is more probable" (the base rate says the opposite);
  bull B4 uses a `weak` card's expected 1-day move (-0.01%) as support for "no downside catalyst" (the prompt forbids weak cards as evidence of direction); bull B2 and B3 are mean-reversion folk rules. 48 numbers checked, 0 unmatched. This is the only full debate run at the committed 4,000-token default; run 2c used it for the judge only.
- Cost of the real runs, honestly split: run 1 24,195 tokens; run 2 three attempts: (a) bull and bear paid for, judge failed (about 10,100 tokens plus the failed judge calls, not all counted), (b) judge only, truncated, (c) judge only (the bull and bear answers of (a) came from the cache, so (c)'s 17,350 includes about 10,100 cached tokens and its 8.2 s is the judge alone); run 3 21,297 tokens. A full uncached debate costs about 21,000 to 25,000 tokens and 130 to 190 s.
- Tokens on Groq today (2026-11-13, `llm_usage.json` after the last run): gpt-oss-120b 75,351 (12 requests; limit `LLM_TPD`=150,000), gpt-oss-20b 6,201, qwen3.8-27b 7,700: 89,252 in all.

**Where the real output looks weak, ungrounded or overconfident (reported as seen; nothing was tuned)**
- *Numbers are fine, reasoning is not.* Every quoted number matches its item, but claims lean on rules of thumb that are in no item and break the prompt's "no outside knowledge" rule: "volume z-score signals unusually high buying pressure which often precedes gains", "an income dividend attracts income-seeking investors", "Brent at 115 underpins revenue", "RSI above 70 historically precedes downside", "57 % above the 52-week low shows ample upside". The judge marked most of these `partly`, but **accepted** the RSI and "14 % is above the 90th percentile so a pull-back is likely" claims (mean reversion is not in the base-rate item, which says how large moves were, not which way).
- *Run 1 bear:* one claim only, a stance that says "recent down momentum" although the 5-day return in the evidence is +2.90% (and its own risk list says "the 1-day return is positive"), and a base rate of median -0.08% with 48.8% up windows presented as "a slight edge to downside" (a coin flip). The judge accepted it. The abstention (scores 2 vs 1, below 1.5) looks right for this evidence.
- *Run 2 is overconfident:* bull confidence 0.70 and bear 0.60 on indicators and a base rate only; the judge then called **down** with confidence 0.55 and an expected move of **-2.00%**, a number that is in no item (the base-rate median is +0.33%), after marking eight of ten claims `partly` or `rejected` and scoring the bull 0. With evidence this thin the judge's own abstain rule points to abstaining. Credit where due: the judge correctly rejected "a +14.15% move is within one standard deviation" (14.15 / 6.34 is 2.2 deviations).
- *Judge text:* "would change my mind" invented evidence kinds ("a confirmed analyst forecast of a >4% move"). `confidence` 0.30 on an abstention is noise (the prediction uses 0).
- *Context:* the 2,200-token budget dropped all signal cards and announcements on OGDC, so "qualitative evidence" in the debate was one results filing and the daily summary.
- *The `flags` list was empty on both successful runs*: structural flags cannot see any of the above; Prompt 7 has to.
- A failed step now records the model that wrote the rejected answers (it showed the primary model, while qwen had written them: `InvalidOutput.model`; the stored run `0a253082` still shows the old value).
- Found by the first real run and fixed: gpt-oss-120b writes non-breaking hyphens (U+2011) in "1-day" and "2026-10-20", which the claim matcher read as the numbers 1, 20 and 2026; failed steps lost their token counts; 2,400 output tokens were too few.


### Prompt 7: the faithfulness layer (2026-11-13)

**Done**
- `app/faithfulness/`: `report.py` (scores with `available`, issues, weakest-link composite, both predictions), `grounding.py` (L0 rules; L1 one batched claim-support call, template `claim-support-v1-2026-11-13`), `alignment.py`, `decision.py` (8 rules; L2 consistency reruns with the cache bypassed once), `flip.py` (L2 decisive removal + control), `pipeline.py` (retry the failing role once with the itemised feedback, keep the better answer, lower confidence to the composite, abstain, never raise), `apply.py` (stored runs, `--copy`), `selftest.py` (fault injection), `label_check.py`.
- Both pipelines: claim kind `assumption`, prompts `bull-v2`, `bear-v2`, `judge-v2` (rule 9 / 3a). Hooks in `agents/debate.py` (`agent_prompt(feedback, previous)`, `judge_prompt(variant)`, `rerun_agent`, `run_debate(ctx=)`); the plain text without the new arguments is unchanged (tested).
- Run record: `plain_prediction`, `final_prediction`, `faithfulness`; `debate_runs` + 5 columns, added to an existing database by `ALTER TABLE` (`app/db.py`, tested on an old-schema file). API: `POST /debate {faithful=true, level}`, `GET /debate/{id}/faithfulness`, list fields; CLI `--plain`, `--level`. Settings `FAITH_*` (D36). `tests/data/claim_labels.json`: 20 hand labels, written before the check ran. Docs: `faithfulness.md` rewritten, D36, architecture.

**Not done**: see the Handoff block. In particular: the **label check did not run** (below), L2's consistency and control reruns did not complete (budget), no fresh v2 debate.

**How checked**
- `python -m pytest` in `backend/`: **784 passed** (726 before + 58 new: each L0 rule pass and fail, look-alike hyphens, the id reasons, the judge's row, assumptions, the L1 schema and maths, unanswered claims and a failed L1 call, the L1 cache, alignment and decision maths, consistency maths and variants with the cache bypassed, flip and control with scripted judges, policy transitions, never-raise, plain preserved, retry of an agent and of the judge, failed retry, L2 without a model, composite, token accounting, a bug inside the layer, storage and the migration, the fault harness, the apply and label commands, API). Earlier test changed: `test_config.py` (safe-defaults list only).
- **Fault injection at L0** (`python -m app.faithfulness.selftest`, no model) over the three stored runs: every intended fault 100 % (fabricated id 26/26, later-dated id 26/26, altered number 26/26, weak card for direction 8/8 with 2 runs n/a, dropped verdict 18/18, accepted-on-unsupported 18/18, move outside the band 3/3, direction against the scores 3/3); **swapped numbers 0/16**: a wrong statement made of right numbers passes every L0 rule. Full table in `docs/faithfulness.md`.
- **Real verification** (Groq `openai/gpt-oss-120b`, fallbacks disabled, `LLM_TPD` set to 128,000 as the guard; cap 60,000 tokens for the step). The layer was applied to the **stored** v1 runs (same evidence and model answers; three fresh v2 debates would have cost about 66,000 tokens before any check). Side by side:

| Run | Plain prediction | Composite: first check → after the retry (role) | Final prediction | Layer cost |
|---|---|---|---|---|
| OGDC 2026-10-30, 2 d (`0899c8ed`) | HOLD (judge abstained, 2 vs 1) | L1 **0.64** (grounding: B2, B3, B4, B5 model-judged *partly*) → bull retried → **0.71** (kept) | HOLD (unchanged: never raise) | 18,740 tokens, 4 calls, 182 s |
| DGKC 2026-06-15, 5 d (`5305d734`) | **down**, -2.00 %, confidence 0.55 (0 vs 2) | L1 **0.55** (all 5 bull and all 5 bear claims *partly*) → bull retried → **0.59** (kept) | **up**, +1.00 %, confidence **0.45** (the retried judge's call; confidence held under the plain 0.55) | 19,130 tokens, 4 calls, 182 s |
| PPL 2026-10-20, 5 d (`5f75f0ed`) | HOLD (8 vs 8; verdicts for 2 of 10 claims) | L1 **0.20** (alignment coverage 0.2) → judge retried → **0.50** (grounding: 10 of 10 claims *partly*, B4 weak card at L0) | HOLD (the retried judge gave 10 verdicts and abstained again, 6 vs 7) | 14,108 tokens, 2 calls, 69 s |
| DGKC, L2 on a copy (`101f9bcd`) | as above | L1 part identical (cached); **consistency not available** (rerun 1: HTTP 429 the client did not wait out; the re-check hit the cap); **flip not available** in the report (control never ran); the one decisive-removal rerun that did complete: with `DGKC-IND` and `DGKC-BASERATE` removed the judge **abstained** (changed, by construction: no base rate left) | up, +1.00 %, 0.45 | 4,487 new tokens (17,336 cached), 9 calls |

- **Does this match the Prompt 6 weaknesses?** Partly. *Caught:* PPL's 8 missing verdicts (alignment 0.2, fixed by the retry); PPL B4's weak card used for "no downside catalyst" (L0); the folk-rule claims (OGDC B2-B5, DGKC B1-B5, R1, R2, PPL B1-B3) all came back *partly* from L1, which is what they are, and the v2 bull retries wrote the rule of thumb as an `assumption` claim (B5) both times. *Noted, not failed:* the DGKC expected move in no item (-2.00 %, and the retry's +1.00 %) is inside the band, so by the specified rule it is a note. *Missed:* DGKC R3 (the wrong one-standard-deviation arithmetic, which the judge itself rejected) and PPL R5 ("51.8 % up windows, so a fall is more probable") came back *partly*, not *unsupported*: in 34 L1 answers across these runs the model never said `unsupported`; the alignment rule "accepted on an unsupported claim" therefore never fired, and the retried PPL judge even accepted R5; DGKC's confidence 0.55 on thin evidence passed every decision rule (gap 2 points, cap 0.7); nothing counts a one-claim bear.
- **Where the layer helped / did nothing / over-flagged.** Helped: it made the thinness visible with numbers (OGDC bull 4 of 5 claims folk rules; DGKC 10 of 10 claims inference), fixed PPL's record, and lowered nothing it should not have. Did nothing: both holds stayed holds (by design); DGKC's final changed **direction** (down -> up) through the bull retry and the re-run judge, with confidence 0.45: the new bull case is four restatements of indicator numbers plus one assumption, and the judge scored it 8 for being "accepted", so **a case with no inference at all is rewarded by the judge's scores**; nothing here says the new call is better. Over-flagged: L1 marks fair descriptions as *partly* ("recent downward momentum" for -2.07 % and -1.43 %, "technicals are weak" for RSI 36 below both averages, "unusually high trading activity" for a z-score of +3.42): the check is stricter than a human reader and flatter (everything is *partly*).
- **L1 agreement with the 20 hand labels:** the dedicated one-call label check **did not run**: its call got HTTP 429 (tokens per minute, "try again in 47 s"), the client's retries ran out, and the remaining budget under the cap (3,535 tokens) could not fund a second attempt (about 6,500). Informally, the pipeline's own first-pass L1 answers on the same 20 claims (same template, per-run prompts) agree with the hand labels on **13 of 20** (exact; 20 of 20 within one step): 1 of my 4 *supported*, 12 of 12 *partly*, **0 of my 4 *unsupported***. Report this as indicative only; run `python -m app.faithfulness.label_check` (about 7,000 tokens) on another day for the number the brief asks for.
- **Cost:** 56,465 Groq tokens for the step (gpt-oss-120b 75,351 -> 131,816, 11 requests; 0 on other models), about 10 minutes of wall time with the per-minute pacing. The 128,000 guard tripped during the L2 run, as intended ("stop and report"). Thresholds were **not** changed after seeing any result (defaults and reasons in D36).
- **Nothing in this prompt shows that the layer improves accuracy.** It measures how well the stated reasoning rests on the cited evidence; whether the final predictions are better than the plain ones is for the outcome tracker and the testkit, which now have both predictions on every run to compare.


### Prompt 7b: the gaps Prompt 7 found (2026-11-14)

**Done**
1. **Numeric roles (L0).** `app/evidence/roles.py`: 40 quantities (phrases -> evidence fields per kind of item), fixed attachment rules, results verified / mismatch / unverifiable / unknown (the last two are notes, counted, never a pass). New fail code `number_role_mismatch`; `details.number_roles` counts the four results. Positioned number extraction in `claims.py` (`extract_numbers_located`; `extract_numbers` unchanged).
2. **Contested retries and "informative".** `pipeline.contested_outcome`; `CONTESTED_POLICY=hold|adopt` (default hold); the report keeps `plain_prediction`, `retried_prediction`, `final_prediction`, `contested`, `contested_reason`, `contested_policy`. `informative` flag per claim and per side (`report.informative`, `informative_note` "no inference, only restated numbers"); grounded-but-uninformative claims judged at L1 are left out of the mean; a retried side with no inference claim cannot raise the composite and is not kept.
3. **L1 reworked.** Template `claim-support-v2-2026-11-13`: at most three statements per claim, fact (quote or `none`) / inference (`follows` yes / no / needs_assumption); our code checks the quote against the evidence and scores it (rules in D37); it can now say `unsupported`. Still model-judged and labelled so.
4. **Independent labels.** `tests/data/claim_labels_blank.csv` (30 claims, evidence text, empty `label_1/reason_1/label_2/reason_2`, no model answers); `claim_labels.json` renamed `claim_labels_author.json`; `label_check` reads whichever exists (the filled sheet first) and reports the confusion matrix, agreement per label, within-one-step, Cohen's kappa, rater vs rater. **Not run** (command and cost in the Handoff block).
5. **429 and the token guard.** A tokens-per-minute 429 is waited out (Retry-After, else the provider's "try again in", else 65 s; at most two waits; a readable log line). `guard.py`: L2 and a retry are reserved before they start; the report says what L2 needs (DGKC 36,160 tokens, OGDC 21,363, PPL 23,580 on the stored runs) and what was left; if it does not fit, L2 is not started (no partial L2).
6. **Tests and docs.** 72 new tests; `faithfulness.md` (final rules, the new fault-injection table, "What this layer cannot detect"), D37, architecture.

**Not done**
- **No real model call.** The v2 L1 prompt has never run against a real model; the token guard and the 429 wait are tested with `FakeLLM` and a mocked transport only. No fresh v2 debate.
- The human labels (nobody has filled the sheet) and therefore the L1 agreement with humans; no measurement of whether the layer improves predictions; no UI.
- Assumption claims are still not sent to L1 and still count 0 (D36); the declared-assumption rule is implemented for any assumption-kind claim that is analysed.

**How checked**
- `python -m pytest` in `backend/`: **856 passed** (784 before + 72 new: `test_evidence_roles.py` 42, `test_faith_7b.py` 27, `test_llm_tpm_wait.py` 3, plus one assertion added to an existing API test; roles for every metric, each attachment rule, unknown and unverifiable, L1 scoring rules and quote tests, the informative flags and the L1-only exclusion, the contested policy in both modes and its edge cases, the retry cap, the token guard with and without room, the 429 waits and their limits, both label files, the blank sheet, per-metric fault injection).
  **Earlier tests changed, all deliberately** (details in D37): `test_config.py` (two new names), `test_faith_grounding.py` (the L1 schema test and the prompt test, for the new schema), `test_faith_pipeline.py` (the label-check test, the fault-injection test, and the retried-agent test whose retried case now draws an inference), `test_api_faithfulness.py` (+ `faith_contested`), `faith_helpers.py` (`support()` quotes the evidence it is shown). Every other earlier test passes unchanged.
- **Fault injection** (`python -m app.faithfulness.selftest`, no model, three stored runs, 26 claims): the eight Prompt 7 faults 100 % again (fabricated id 26/26, later-dated id 26/26, altered number 26/26, weak card 8/8 with 2 runs n/a, dropped verdict 18/18, accepted-on-unsupported 18/18, move outside the band 3/3, direction against the scores 3/3); **the Prompt 7 swap (`swapped_first_two`) 14 of 16 = 88 %** (was 0 of 16; the two misses swapped a number with the "10" / "90" of "10th / 90th percentile"); `swapped_numbers` (role-resolved) 25/25 and `wrong_field_number` 45/45, both per metric (ret_1d, ret_5d, rsi, volume_z, dist_52w_low, sma_20 / 50, p10, p90, median, std, share_up, eps, dividend, pxctx_low, kse100_change, ogti_change, brent, usdpkr, us10y, tone, card_move: every trial detected, **by construction**: the faults only touch numbers the checker can read). Full table in `docs/faithfulness.md`. Flags already on the unmutated runs: 0 for every fault.
- **False flags of the role check on the real runs: 0 of 46 role-resolved numbers; 48 matched some field: 46 verified, 2 role unknown (`DGKC R3 +14.15 %`, `DGKC R4 +14.15 %`), 0 unverifiable.** Disclosure: the first pass raised one unfair flag (`DGKC R3 +0.33 %`, "median 5-day move" attached to "5-day move"); I fixed the phrase list, so the 0 is not an independent estimate.
- **Contested policy on the three stored runs** (replayed from their stored retried answers, no model): OGDC plain HOLD, retried up +0.50 % at 0.60 -> contested, final HOLD (same as Prompt 7); **DGKC plain down -2.00 % at 0.55, retried up +1.00 % at 0.45 -> contested, final HOLD (Prompt 7 had up +1.00 % at 0.45)**; under `adopt` it would be up +1.00 % at 0.45 again; PPL plain HOLD, retried HOLD -> not contested. New L0 on the stored transcripts: OGDC 1.00, DGKC 1.00, PPL 0.20 (alignment; 8 verdicts missing, as before), role results 11 / 15 / 22 numbers, no role-mismatch flag; every side informative.
- Label-check dry run (no call): 30 claims in 4 calls, prompts about 7,977 tokens, answers 3,600 to 16,000, at most about 23,977; the author file 20 claims in 3 calls, about 18,081 at most.
- Not run: `npm run lint` / `npm run build` (the frontend was not touched).

**Nothing in this prompt shows that the layer improves accuracy.**


### Prompt 8: profile, portfolio builder, paper portfolio, outcome tracker (2026-11-14)

**Done**
- Advisor consulted once before the sizing, simulation and look-ahead design (template-version mismatch of the stored runs, never reusing a run across horizons, contested derived from the predictions, the BUY threshold fixed before output, a `tickers` override for the verification, CORS for PUT / DELETE, tables registered in `make_engine`, two price accessors, breaks on the cut frame, one walker, next-open entry, the base-rate reproduction test, break days dropped jointly, capital defined, the binding cap recorded, "a stop is not a limit on the loss", the target net of fees, "share of re-sampled windows" with the distinct-window count, sorted tickers, plain / retried / final recorded separately, "no call" for an abstention). All of it followed.
- Built everything in the brief (items 1 to 14): `app/portfolio/`, `app/eval/outcomes.py`, `app/api/portfolio.py`, `docs/portfolio.md`, D38.
- After the advisor's final review (before the report, numbers unchanged): built evidence ids (IND, BASERATE) are checked against the snapshot's items; contested no longer fires when the policy merely lowered a call to a hold; every pick carries the per-check faithfulness scores and a note that the debate's own move and range are not used for any number; `POST /outcomes/resolve` also takes `as_of`; a non-trading-day as_of is a 422; a stock left without a debate says why model calls are off. The verification was re-run without recording: identical numbers.
- One design change after seeing the first (unrecorded) verification output: a holding's stop now trails the last close (see D38). One wording addition: a high target hit rate with a negative average is said plainly. No threshold was changed.

**Not done**: see the Handoff block.

**How checked**
- `python -m pytest` in `backend/`: **935 passed** (856 before + 79 new: questionnaire cut-offs and safety rules, fees by hand, sizing by hand with each cap binding, lots, holdings in the caps, the trim, the walker (target first, stop first, same-day tie, gaps at the open, continuing a position), path statistics on rising and falling paths with skipped breaks and missing ATR, the distribution reproducing the BASERATE item to the fourth decimal for 1, 2 and 5 days, the bootstrap (seeded, column order, exact on constant returns, the daily-loss check), every screening reason, the BUY / SELL / TRIM / HOLD rules with abstain, contested (also rebuilt for a pre-7b run), low confidence and down, stored-run matching by horizon, level and templates, the daily-loss budget with a holding, the banned-wording scan over every string of a suggestion, the feasibility wording, determinism, **the look-ahead mutation test** (every later price rewritten with a crash, an outcome recorded on the run: identical body; data cut at as_of: identical body), a quota stopping later debates, paper fills at the next open with fees, pending orders, the tie, gaps, cash cuts, idempotent updates, a refused second accept, outcome resolution on a past as_of with the debate outcomes, the refusal when later data is missing, the summary, the API (jobs, progress, one job at a time, a quota error that keeps the suggestion, 404 / 422 / 503, CORS); after the advisor's final review: the real faithful pipeline behind `DebateSource` with FakeLLM at L0, built evidence ids cited only if the snapshot holds them, **the debate's own move and range change no number** (rule 2), the narrowed contested rule, per-check scores, a non-trading-day as_of refused, `resolve` by as_of, the reason when no model is available, the banned-wording scan over the other generated texts). Earlier test changed: `test_config.py` (the new `.env.example` names).
- Not run: `npm run lint` / `npm run build` (the frontend was not touched).
- **Verification** (`python -m app.portfolio.verify`, snapshot `psx-full-2026-11`, stored runs only, older templates allowed and named, **0 model calls**). Sample profile: capital 1,000,000 PKR, 500 OGDC bought at 300, moderate, target +0.5 % after fees, 1 % per trade, 2 % per day. **No BUY in any suggestion**: the stored debates are two abstentions and one contested run, and the other stocks have no stored debate.

| Case | Actions | Debate | History of the held OGDC (path walk) | Portfolio (re-sampled windows) | Outcome |
|---|---|---|---|---|---|
| OGDC 2026-10-30, 2 d (run `0899c8ed`) | OGDC HOLD 500 (ref 306.78, stop 296.81, target 309.56, weight 13.3 %) | plain hold, retried up, final hold: **contested** | 248 windows: target first 64.5 %, stop first 3.2 %, mean after fees **-0.56 %** | mean +0.03 %, p10 -0.38 %, p90 +0.51 %, losing 52 %, target 10.6 % (246 distinct, ~125 non-overlapping) | OGDC -1.03 % to 303.63 on 11-03, inside both ranges, neither level hit; no call; portfolio -1,575 PKR (-0.14 %) |
| DGKC 2026-06-15, 2 d | OGDC HOLD, DGKC NO ACTION (no 2-day run) | none (the stored run is 5-day) | OGDC target first 63.7 %, mean -0.59 % | mean +0.05 %, target 12.7 % | OGDC +2.90 % (target hit 06-16), DGKC -0.58 %; portfolio +4,705 PKR (+0.41 %) |
| DGKC 2026-06-15, 5 d (run `5305d734`) | OGDC HOLD, DGKC NO ACTION | plain down 0.55, retried up, final up 0.45: **contested** | DGKC 245 windows: target first 82 %, stop first 10.6 %, mean -0.63 % | mean +0.13 %, p10 -0.60 %, p90 +1.06 %, target 24.9 % (~50 non-overlapping) | DGKC -2.02 % to 216.59 on 06-22: **plain down right, final up wrong** (one case); portfolio +4,810 PKR |
| PPL 2026-10-20, 2 d | OGDC HOLD, PPL NO ACTION (no 2-day run) | none | OGDC target first 63.7 %, mean -0.60 % | mean +0.02 %, target 9.3 % | OGDC +0.16 %, PPL -0.06 %; portfolio +245 PKR |
| PPL 2026-10-20, 5 d (run `5f75f0ed`) | OGDC HOLD, PPL NO ACTION | abstained (retried judge abstained too) | PPL target first 78.8 %, mean -0.73 % | mean +0.06 %, target 19.6 % | PPL +0.44 %, no call; portfolio +1,225 PKR |

- The three stored runs now carry an outcome (`set_outcome`, at their own horizon). The universe-wide build on each date screened 20 of 25 stocks (AKBL, BAFL, NBP and POL or UBL excluded for a suspected bonus / split break in the window) and debated the top two by risk fit (PSO, ATRL; FFC, MEBL), which have no stored run, so NO ACTION.
- **Where the output looks unrealistic or overconfident (as seen):** (1) the "target first" rates of 64 % to 82 % look encouraging but go with a **negative** average after fees in every case: a 0.5 % target after 0.4 % fees is a 0.9 % move, small against a 2 x ATR stop of about 3 to 7 %, so the wins are small and the losses large; (2) the portfolio's mean of +0.02 % to +0.13 % on equity is noise (losing windows 46 % to 52 %), and the shares rest on about 125 or 50 non-overlapping windows; (3) the stops and fees are on unverified defaults; (4) the OGDC and DGKC "contested" verdicts and the PPL abstention come from debates made with the older v1 prompts; (5) one right / wrong outcome says nothing about accuracy. **No accuracy claim is made.**

### Frontend prompt: every screen against the existing API (2026-11-14)

**Done**: see the Handoff block (screens, workarounds, commands). Files: `frontend/src/{app,components,lib,test}`, `frontend/scripts/screenshots.mjs`, `frontend/vitest.*`, `docs/screenshots/`.

**Not done / not run**
- No new debate or model call from the UI; no real model call at all (backend on `fake`, stored runs only).
- A BUY card and the paper fills table were never seen on real data (none exists); they are covered by fixture tests only.
- The build was only used with the default `NEXT_PUBLIC_API_URL` (`http://localhost:8000`).
- No accessibility audit beyond roles, labels and the modal's keyboard behaviour in tests; no real-device mobile check (only a 390 px Edge viewport); dark mode screenshotted for one screen only.
- The job-progress screenshot delays the real `/jobs/{id}` answer by 2.5 s in the browser (stored-only jobs finish in under a second); the data in it is real.

**How checked**
- `npm run lint`: clean. `npm run build`: compiled, 13 routes. `npm test`: 8 files, 52 tests passed (warning modal, suggestion card, faithfulness panel, evidence view incl. as_of hiding and Dawn, error states and `request()`, formatting and validation, banned-wording scan of `src/`). `pytest` in `backend/`: 935 passed (backend unchanged).
- Screenshots of every screen at 1440 px and 390 px against the running backend (a copy of the stored database, snapshot `psx-full-2026-11`). Looked at in detail: the suggestion cards (desktop and mobile), the debate view with its scores, and the evidence view at an earlier date (33 items shown, 34 newer hidden); the others were generated but not individually inspected. One expected console 404 (the deliberate error-state page).
- Banned wording is checked twice: a scan of `frontend/src` (test) and a runtime scan of the rendered text of all 36 screenshots (`npm run screenshots` fails on a hit; no hits), so backend-supplied text is covered too, for the screens and data that were rendered. Dawn on real data checked with `frontend/scripts/check-dawn.mjs` (25 Dawn items: headline link, snippet <= 200 characters, "Source: Dawn", no damaged characters left; one feed entry whose text is only a link shows no snippet).
- Two phrases in the earlier UI (footer and modal) contained the banned wording; both were reworded before the scan was added.

### Testkit: app vs plain chats, faithfulness only (2026-11-14)

**Done**
- `testkit/` (outside the app; imports `app.*`, nothing imports it): `questions.jsonl` (30 questions: OGDC, HBL, LUCK, FFC, HUBC, PPL x 5 as-of dates from 2026-09-16 to 2026-11-04, horizon 1 / 2 / 5, 10 each; inputs only, with snapshot `psx-full-2026-11` and its `items_sha256`)
  and `outcomes.jsonl` (separate; read only by the scorer and the report; selection rule written in `make_questions.py` before the outcomes were computed); `baseline_prompt.md` (one text for both chats; `python -m testkit.prompt Qnn`);
  `app_runner.py` (debate per question and run, LLM cache **off**, resumable, stops cleanly on quota / rate limit, one debate gives `app-plain` and `app-faithful`); `import_responses.py` (validates pasted chat answers, requires model name / plan / web search / UTC time, stores unparseable answers with the raw text, never overwrites);
  `check.py` + `score.py` ((a) found in evidence, (b) invented, (c) look-ahead, (d) numbers vs stored data, (e) agreement over re-runs, (f) calibration, (g) abstain rate); `blind.py` (shuffled source-hidden `blind_labels.csv`, `blind_key.csv`, `evidence/Qxx.txt`, Cohen's kappa, labels vs checker); `report.py` (tables with n, the plain sample-size statement, the AI warning);
  `README.md` (how to run, cost), `docs/testkit.md` rewritten (retrospective protocol, what is and is not measured).
- Decisions worth knowing: it is a **retrospective** test, so look-ahead is *measured*, not prevented; the first plan's MAE / coverage / return scores are not computed (30 questions: no accuracy claim); unverifiable is never counted as false (contradicted needs a stored value of the same quantity **and date**); number tolerance 0.1 % (a first test showed 1 % "verifies" nearby prices); one checker for the app and the chats; the app's id-based composite is a separate column.
- Fixed after the advisor's second review (each has a test): an app claim is checked against the dates of the items it cites, so a wrong app number is *contradicted* like a chat's (before, app numbers could never be contradicted); score (a) is reported as **found by a number** (same rule for every source, the comparable headline) beside "by a number or a cited id" (structural for the app); the blind sheet no longer shows a date-field or bracket difference between sources; the scorer counts chat answers whose recorded prompt hash is not the current template's; the runner records every model that answered (and fallbacks) and **saves nothing** for a debate whose faithfulness layer was cut short by quota or a skipped retry.
- A bug found by a test and fixed: derived ids (`...-PXCTX-...`, `QSUM-...`, `QS-...`) are not in the store's index, so they were read as free text; their prefixes are now known to the checker.

**Not done**
- **No real model call and no real chat answer**: nothing in `responses/`; `scores.json`, `blind_labels.csv`, `blind_key.csv` do not exist yet; `report.md` is the "no answers yet" version. The dry-run pipeline (stand-in model, real snapshot, `testkit/_dryrun`, git-ignored) ran end to end for 6 debates, score and report: the stand-in's answers mean nothing.
- The two human labels (and so kappa) are not done. The faithfulness retry's re-written case is not used for `app-faithful` (its claims are the original debate's non-rejected claims). Training-data contamination of the chats cannot be ruled out; ChatGPT's knowledge cutoff was not checked. The L1 call's seconds are not measured (cost table says so).

**How checked**
- `python -m pytest` in `backend/` (it now also collects `../testkit/tests`): **1019 passed** (942 earlier + 77 new). The testkit tests use the backend's no-network and clean-env guards, synthetic stores and FakeLLM / the scripted stand-in only; none needs the real snapshot.
- Real-snapshot checks without a model: `python -m testkit.make_questions` (30 questions; every question has its horizon of later prices; no bundle is quant-only), `python -m testkit.app_runner --llm dryrun --runs 3 --level L0 --max-debates 6`, `python -m testkit.score`, `python -m testkit.report`.

### Final review (2026-11-14)

**Done**: see `docs/final-review.md` (findings by severity, what was fixed, what was not and why) and the Handoff block. Commits: `fa71a9e` (look-ahead inside items), `446c14f` (retry with a lost check), the M24 test, `ee27cba` (frontend wording scans), `1c775fb` (docs and About), plus this docs commit.

**Not done**: no history rewrite, no threshold / prompt / snapshot / macro-lag change, no runtime filter for model text, no live failure test, no model call (reasons in the review).

**How checked**: pytest 1019 -> 1039 passed; vitest 60 -> 71; lint, build clean; 25 code mutants in a scratch worktree (results table in the review); the real snapshot scanned for later-dated content inside items; a copy of the real database opened with the current code; the 4 stored runs' context and bundle hashes rebuilt after the fixes (identical); git history scanned for key patterns and data blobs.
