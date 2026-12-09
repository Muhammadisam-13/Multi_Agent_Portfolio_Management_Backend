# Starter portfolio on real prices: one read-only check (advisor build plan task B3a2, 2026-12-09)

A read-only run of the B3a `build_starter` (rules: `advisor-starter.md`, D47) on real PSX prices. The aim was to see whether the plans are sensible
before B3b builds on them. **No code, setting or threshold was changed.** Where a rule looks too strict or gives odd results, section 5 lists
proposals with the numbers. **Everything here is an in-sample description of one data set on one date. It is not a forecast and not an accuracy
claim** (trader rule 10).

**Update.** Section 7 holds the second read-only run, made after decision D48 changed the starter, with a before / after comparison. Sections 1-6
describe the code at `f20ae01`.

**How it was run.** From `trader/backend`, once, on 2026-12-09:
`python scripts/advisor_starter_check.py --database --json <scratch file>`. The script is documented in its header and tested on synthetic
fixtures in `tests/test_advisor_starter_check.py`.
- Data: prices for 100 tickers came from `evidence.prices` (newest row 2026-12-08), and the items of `demo-v5` from `evidence.items`
  (19,754 items, checked against the stored count and sha256). The script reused `scripts/advisor_calibration.py`'s loading (`load_names`,
  `database_frames`). Both SELECTs ran on Mizan's pooled engine for the existing reader settings. The script counted the connections the engine
  opened (**1**) and set that connection read-only (`transaction_read_only` read back as `on`).
- Read times: prices 8.4 s, items 2.8 s (read and converted). Nothing was written to any database, and the JSON output stayed in a scratch folder
  outside the repo. Only counts, tickers and numbers were printed.
- Candidates and universes: the 100 KSE-100 tickers of `data/kse100_names.json`, all scored (at least 250 trading days to as_of); the debatable
  stocks are the 25 of `app/data/universe.json`. Scorebook at 2026-12-08: 100 scored, 0 not scored, built in 0.47 s.
- Requests: as_of **2026-12-08**, horizon 1-3 years, experience beginner, no top-up, no avoid list, **no debate views** (so every plan is
  `preliminary`). Runs 1-9: goal balanced, at PKR 100,000 / 1,000,000 / 5,000,000 x conservative / moderate / aggressive. Runs 10-13: PKR
  1,000,000 moderate with the goals growth, income, stability and preserve.
- Settings: the defaults on `feature/advisor` at commit `f20ae01`. These are the `ADVISOR_STARTER_*` starting values, the D45 bands, the D46
  filters and the sector-proxy threshold 0.3. Lot size is 1 share (assumed) and the fee rates are TO CONFIRM (D38).
- Every number below is **as of 2026-12-08**. The source is `evidence.prices to 2026-12-08`; evidence depth comes from `mizan:demo-v5`.

## 1. What each screen removed (of the 100 scored stocks)

Counts are by the **first** rule that removed a stock (the plan's `exclusions`). Brackets show every stock the rule would have removed, where that
differs. "Debatable" counts only the 25 stocks of `universe.json`.

| Run | Amount PKR | Level | Goal | Avoid | Stale | Limit | Bonus / split | Liquidity | Order size | Fees | Goal filter | Not debatable | **Candidates** | Correlation skips | Group-cap skips | Target n | Dropped at lots | **Picks** |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 100,000 | conservative | balanced | 0 | 0 | 1 | 11 (12) | 66 (74) | 0 | 0 (2) | 0 | 3 | **19** | 5 | 0 | 3 | 0 | **3** |
| 2 | 100,000 | moderate | balanced | 0 | 0 | 1 | 11 (12) | 53 (60) | 0 | 0 (2) | 0 | 14 | **21** | 0 | 0 | 3 | 0 | **3** |
| 3 | 100,000 | aggressive | balanced | 0 | 0 | 1 | 11 (12) | 39 (42) | 0 | 0 (2) | 0 | 28 | **21** | 0 | 0 | 3 | 0 | **3** |
| 4 | 1,000,000 | conservative | balanced | 0 | 0 | 1 | 11 (12) | 66 (74) | 0 | 0 (2) | 0 | 3 | **19** | 12 | 0 | 5 | 0 | **5** |
| 5 | 1,000,000 | moderate | balanced | 0 | 0 | 1 | 11 (12) | 53 (60) | 0 | 0 (2) | 0 | 14 | **21** | 5 | 0 | 8 | 1 | **7** |
| 6 | 1,000,000 | aggressive | balanced | 0 | 0 | 1 | 11 (12) | 39 (42) | 0 | 0 (2) | 0 | 28 | **21** | 0 | 0 | 10 | 4 | **6** |
| 7 | 5,000,000 | conservative | balanced | 0 | 0 | 1 | 11 (12) | 66 (74) | 0 | 0 (2) | 0 | 3 | **19** | 12 | 0 | 5 | 0 | **5** |
| 8 | 5,000,000 | moderate | balanced | 0 | 0 | 1 | 11 (12) | 53 (60) | 0 | 0 (2) | 0 | 14 | **21** | 5 | 0 | 8 | 1 | **7** |
| 9 | 5,000,000 | aggressive | balanced | 0 | 0 | 1 | 11 (12) | 39 (42) | 1 | 0 (2) | 0 | 27 | **21** | 0 | 0 | 10 | 4 | **6** |
| 10 | 1,000,000 | moderate | growth | 0 | 0 | 1 | 11 (12) | 53 (60) | 0 | 0 (2) | 0 | 14 | **21** | 6 | 0 | 8 | 1 | **7** |
| 11 | 1,000,000 | moderate | income | 0 | 0 | 1 | 11 (12) | 53 (60) | 0 | 0 (2) | 0 | 14 | **21** | 7 | 0 | 8 | 2 | **6** |
| 12 | 1,000,000 | moderate | stability | 0 | 0 | 1 | 11 (12) | 53 (60) | 0 | 0 (2) | 20 | 1 | **14** | 6 | 0 | 8 | 1 | **7** |
| 13 | 1,000,000 | moderate | preserve | 0 | 0 | 1 | 11 (12) | 53 (60) | 0 | 0 (2) | 20 | 1 | **14** | 6 | 0 | 8 | 0 | **8** |

How to read the table:
- **Debatable stocks removed:**
  - Bonus / split removed **AKBL, BAFL, NBP and POL** in every run. POL has the highest fit score for every goal (`advisor-calibration.md`
    section 5).
  - Liquidity removed **MCB and TRG** at conservative only (minimum PKR 100 million).
  - The goal filter removed 7 debatable stocks for stability (ATRL, DGKC, FATIMA, FCCL, MLCF, TRG, UBL) and 7 for preserve (DGKC, FCCL, MLCF,
    PSO, SYS, TRG, UBL). No other screen removed a debatable stock.
- **The candidates** are what is left of the 25 debatable stocks: 19 at conservative, 21 at moderate and aggressive, 14 for stability and
  preserve.
- **The walk's skips (correlation and group cap)** stop once the target number is reached, so they count only the candidates it visited.
- **The group cap never bound.** It skipped 0 stocks in all 13 runs, and in every plan each pick is in a different proxy group. The pairwise
  correlation limit (0.6 / 0.7 / 0.8) did all the diversifying. At conservative it skipped 12 of the first 17 candidates (FFC, MEBL, ENGROH,
  HUBC, OGDC, PSO, HBL, LUCK, FCCL, PPL, MLCF, DGKC). The picks were ranks 1, 2, 8, 16 and 17.
- **"Dropped at lots"** means the weights gave a pick so little money that it could not buy one share. Section 5, P1 explains why: minimum
  variance gave these picks a weight of zero.
- **No stale prices.** The limit screen removed 1 stock (not debatable); the order-size screen removed 1 (not debatable, at PKR 5,000,000
  aggressive). The fee screen was never the first rule: the 2 stocks it would have removed were already removed by liquidity.

## 2. The picks

Columns: lots (1 share each, assumed), weight (% of the amount), cost (value plus buy fees, PKR) and evidence depth in `demo-v5`. The prices are
the closes of 2026-12-08. **Every plan is preliminary: no pick has been debated.**

**Runs 1-3, PKR 100,000 (target 3 stocks).** The amount, not the level, sets 3 stocks: investable / 25,000 = 3.2 / 3.6 / 3.8. Every pick sits
at the level's weight cap.
- Run 1, conservative: EFERT 45 lots, 9.80 %, 9,824.08, titles_only. MARI 14 lots, 9.77 %, 9,792.77, titles_only. FATIMA 65 lots, 9.95 %,
  9,972.65, titles_only.
- Run 2, moderate: EFERT 68 lots, 14.81 %, 14,845.28, titles_only. MARI 21 lots, 14.66 %, 14,689.15, titles_only. FFC 25 lots, 14.44 %,
  14,468.43, full_text.
- Run 3, aggressive: EFERT 114 lots, 24.83 %, 24,887.67, titles_only. MARI 35 lots, 24.43 %, 24,481.91, titles_only. FFC 43 lots, 24.83 %,
  24,885.70, full_text.

**Runs 4 and 7, conservative, PKR 1,000,000 and 5,000,000 (target 5).** The same five picks, each at the 10 % cap:

| Ticker | Rank | Depth | Run 4 lots / weight / cost | Run 7 lots / weight / cost |
|---|---|---|---|---|
| EFERT | 1 | titles_only | 458 / 9.98 % / 99,987.32 | 2,290 / 9.98 % / 499,936.61 |
| MARI | 2 | titles_only | 142 / 9.91 % / 99,326.62 | 714 / 9.97 % / 499,431.04 |
| FATIMA | 8 | titles_only | 651 / 9.97 % / 99,879.89 | 3,258 / 9.98 % / 499,859.75 |
| ATRL | 16 | titles_only | 112 / 9.97 % / 99,904.17 | 560 / 9.97 % / 499,520.83 |
| SYS | 17 | full_text | 853 / 9.98 % / 99,961.79 | 4,266 / 9.98 % / 499,926.13 |

**Runs 5 and 8, moderate, PKR 1,000,000 and 5,000,000 (target 8, 7 picks).** FCCL (rank 11) was dropped at lots: its minimum-variance weight
was 0.

| Ticker | Rank | Depth | Run 5 lots / weight / cost | Run 8 lots / weight / cost |
|---|---|---|---|---|
| EFERT | 1 | titles_only | 687 / 14.97 % / 149,980.98 | 3,435 / 14.97 % / 749,904.92 |
| MARI | 2 | titles_only | 214 / 14.94 % / 149,689.42 | 1,072 / 14.97 % / 749,846.04 |
| FFC | 3 | full_text | 259 / 14.96 % / 149,892.94 | 1,295 / 14.96 % / 749,464.69 |
| MEBL | 4 | full_text | 275 / 14.96 % / 149,879.32 | 1,376 / 14.97 % / 749,941.61 |
| ENGROH | 5 | full_text | 251 / 7.55 % / 75,668.79 | 1,256 / 7.56 % / 378,645.40 |
| FATIMA | 9 | titles_only | 483 / 7.39 % / 74,104.44 | 2,419 / 7.41 % / 371,135.89 |
| PSO | 10 | titles_only | 426 / 14.97 % / 149,976.08 | 2,130 / 14.97 % / 749,880.42 |

**Runs 6 and 9, aggressive, PKR 1,000,000 and 5,000,000 (target 10, 6 picks).** ENGROH, HUBC, FATIMA and PSO were dropped at lots, each with a
minimum-variance weight of 0.

| Ticker | Rank | Depth | Run 6 lots / weight / cost | Run 9 lots / weight / cost |
|---|---|---|---|---|
| EFERT | 1 | titles_only | 1,145 / 24.94 % / 249,968.31 | 5,725 / 24.94 % / 1,249,841.53 |
| MARI | 2 | titles_only | 357 / 24.92 % / 249,715.52 | 1,787 / 24.95 % / 1,249,976.57 |
| FFC | 3 | full_text | 118 / 6.81 % / 68,290.99 | 592 / 6.84 % / 342,612.43 |
| MEBL | 4 | full_text | 54 / 2.94 % / 29,430.85 | 274 / 2.98 % / 149,334.30 |
| OGDC | 7 | full_text | 344 / 10.10 % / 101,247.49 | 1,723 / 10.12 % / 507,120.45 |
| MCB | 8 | titles_only | 651 / 24.94 % / 249,954.17 | 3,255 / 24.94 % / 1,249,770.83 |

**Runs 10-13, PKR 1,000,000 moderate, other goals (target 8).**
- **Run 10, growth.** The same 7 stocks as run 5, with identical lots, weights and costs; only the rank order differs: EFERT 1, ENGROH 2,
  MARI 3, FFC 4, MEBL 5, FATIMA 7, PSO 14. FCCL was dropped at lots.
- **Run 11, income: 6 picks.** ENGROH and SNGP were dropped at lots.
  - OGDC: 509 lots, 14.95 %, 149,810.97, full_text.
  - EFERT: 687 lots, 14.97 %, 149,980.98, titles_only.
  - MEBL: 275 lots, 14.96 %, 149,879.32, full_text.
  - FFC: 259 lots, 14.96 %, 149,892.94, full_text.
  - SYS: 1,279 lots, 14.96 %, 149,884.09, full_text.
  - ATRL: 168 lots, 14.95 %, 149,856.25, titles_only.
- **Run 12, stability: 7 picks.** ENGROH was dropped at lots. SNGP is the only position below the PKR 25,000 minimum position in runs 4-13.
  - EFERT: 687 lots, 14.97 %, 149,980.98, titles_only.
  - FFC: 259 lots, 14.96 %, 149,892.94, full_text.
  - MARI: 214 lots, 14.94 %, 149,689.42, titles_only.
  - MEBL: 275 lots, 14.96 %, 149,879.32, full_text.
  - PSO: 426 lots, 14.97 %, 149,976.08, titles_only.
  - SYS: 1,171 lots, 13.69 %, 137,227.73, full_text.
  - SNGP: 145 lots, **1.26 %, 12,653.43**, full_text.
- **Run 13, preserve: 8 picks.** Nothing was dropped.
  - OGDC: 509 lots, 14.95 %, 149,810.97, full_text.
  - EFERT: 687 lots, 14.97 %, 149,980.98, titles_only.
  - MCB: 390 lots, 14.94 %, 149,742.13, titles_only.
  - FFC: 259 lots, 14.96 %, 149,892.94, full_text.
  - ENGROH: 174 lots, 5.23 %, 52,455.65, full_text.
  - SNGP: 757 lots, 6.59 %, 66,059.64, full_text.
  - ATRL: 168 lots, 14.95 %, 149,856.25, titles_only.
  - FATIMA: 203 lots, 3.11 %, 31,145.34, titles_only.

**Evidence depth.** Across all 13 plans, 12 different stocks were picked:
- titles_only (6): EFERT, MARI, FATIMA, PSO, MCB, ATRL.
- full_text (6): FFC, MEBL, ENGROH, OGDC, SYS, SNGP.

The two picks with the highest fit score in every balanced, growth and stability plan, EFERT and MARI, are **titles_only**. Their debates would see
announcement titles and results rows, but no document text.

## 3. Money, risk and the range of outcomes

Cash left is split into the reserve, what the weight caps could not place, and lot rounding. Volatility and worst drawdown are those of the plan's
weights (cash at 0 %) over the 250 joint trading days from 2025-12-05 to 2026-12-08. The band label is `band_label` for the level and goal (D45
bands). The 80 % range, median and loss share come from the block bootstrap: 2,000 draws, 250 trading days simulated (1-3 years asks for 250),
P&L of the whole amount after buy and sell fees, capital-gains tax not included. Time is one `build_starter` call, including its two variants.

| Run | Request | Invested PKR | Fees PKR | Cash left PKR (reserve / caps / rounding) | Vol % / drawdown % | Band | 80 % range % | Median % | Draws with a loss | Seconds |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 100k cons. | 29,526.75 | 62.75 | 70,410.50 (20,000 / 50,000 / 410.50) | 7.84 / 7.52 | below | -7.06 to 9.99 | 0.55 | 46.3 % | 10.57 |
| 2 | 100k mod. | 43,909.55 | 93.31 | 55,997.14 (10,000 / 45,000 / 997.14) | 10.72 / 11.18 | below | -9.53 to 12.90 | 0.50 | 47.6 % | 10.52 |
| 3 | 100k aggr. | 74,097.83 | 157.45 | 25,744.72 (5,000 / 20,000 / 744.72) | 18.12 / 18.27 | below | -16.07 to 21.81 | 0.80 | 47.7 % | 10.16 |
| 4 | 1m cons. | 498,001.54 | 1,058.25 | 500,940.21 (200,000 / 300,000 / 940.21) | 12.76 / 11.84 | fits | -10.23 to 17.87 | 2.58 | 40.9 % | 10.57 |
| 5 | 1m mod. | 897,285.23 | 1,906.74 | 100,808.03 (100,000 / 0 / 808.03) | 23.35 / 19.74 | fits | -16.85 to 30.65 | 4.24 | 40.5 % | 10.98 |
| 6 | 1m aggr. | 946,595.81 | 2,011.52 | 51,392.67 (50,000 / 0 / 1,392.67) | 21.97 / 20.34 | below | -16.92 to 32.75 | 4.92 | 39.8 % | 10.77 |
| 7 | 5m cons. | 2,493,375.94 | 5,298.42 | 2,501,325.64 (1,000,000 / 1,500,000 / 1,325.64) | 12.77 / 11.86 | fits | -10.23 to 17.89 | 2.58 | 40.9 % | 10.44 |
| 8 | 5m mod. | 4,489,279.24 | 9,539.73 | 501,181.03 (500,000 / 0 / 1,181.03) | 23.36 / 19.75 | fits | -16.85 to 30.67 | 4.25 | 40.5 % | 11.03 |
| 9 | 5m aggr. | 4,738,586.61 | 10,069.50 | 251,343.89 (250,000 / 0 / 1,343.89) | 21.99 / 20.36 | below | -16.93 to 32.80 | 4.93 | 39.8 % | 10.69 |
| 10 | 1m mod. growth | 897,285.23 | 1,906.74 | 100,808.03 (100,000 / 0 / 808.03) | 23.35 / 19.74 | fits | -16.85 to 30.65 | 4.24 | 40.5 % | 11.06 |
| 11 | 1m mod. income | 897,397.58 | 1,906.97 | 100,695.45 (100,000 / 0 / 695.45) | 22.95 / 19.65 | fits | -13.58 to 37.00 | 8.43 | 31.4 % | 10.96 |
| 12 | 1m mod. stability | 897,392.94 | 1,906.96 | 100,700.10 (100,000 / 0 / 700.10) | 22.78 / 21.04 | **above** | -21.37 to 20.27 | -2.90 | 56.2 % | 10.94 |
| 13 | 1m mod. preserve | 897,037.70 | 1,906.20 | 101,056.10 (100,000 / 0 / 1,056.10) | 22.80 / 18.90 | fits | -12.38 to 41.84 | 10.09 | 29.3 % | 11.00 |

Variants (same rules, one level each side; picks, band label, volatility %):
- Runs 1 and 4: riskier moderate, 3 / 7 picks.
- Run 2: safer conservative 3 below 7.84; riskier aggressive 3 below 18.12.
- Runs 5 and 10: safer conservative 5 fits 12.76; riskier aggressive 6 below 21.97.
- Run 11: safer conservative 4 picks, fits, 10.97; riskier aggressive 7 picks, below, 21.94.
- Run 12: safer conservative **2 picks**, below, 4.68; riskier aggressive 6 picks.
- Run 13: safer conservative 3 picks, below, 7.97.
- Every aggressive plan and variant is **below** its band (21.9 to 22.0 % against 23.5 to 29 %).

How to read this table:
- The bootstrap resamples the one year from 2025-12-05 to 2026-12-08. That year was one of the most volatile in the data
  (`advisor-calibration.md` section 3), so the ranges describe that year resampled, not the future. The loss shares of 29 to 56 % say plainly
  that a one-year holding lost money in many resampled paths.
- The median and the loss share differ by goal (run 12: median -2.90 %, run 13: +10.09 %) only because the picks differ. Nothing was tuned on
  returns.

## 4. Empty or one-stock plans

**None of the 13 runs gave an empty or a one-stock plan.** The smallest plans have 3 stocks (runs 1-3). That number comes from rule 3, not from a
screen: PKR 100,000 x (1 - reserve) / PKR 25,000 = 3.2 / 3.6 / 3.8, rounded down to 3, and at least 19 candidates were available.

One variant came close: the conservative variant of run 12 (stability) has **2 picks**. The script kept only the variants' counts, so which
screens or skips caused it was not recorded. From the numbers that were recorded, these rules applied at conservative:
- the stability filter keeps 34 of 100 stocks and 10 of the 25 debatable (B2c, at 2026-12-08);
- the liquidity minimum of PKR 100 million removes MCB and TRG;
- the bonus / split screen removes AKBL, BAFL, NBP and POL;
- the correlation limit is 0.6.

Which of these left only 2 was not measured. A later run can call `build_starter` at conservative / stability directly.

## 5. Proposals (none implemented; each needs the team's choice)

**P1. Minimum variance gives some picks zero weight, and the plan blames the lot size.**
- What happened: in 7 of the 13 runs (5, 6, 8, 9, 10, 11, 12), 1 to 4 picks got a minimum-variance weight of 0. The other picks' target weights
  add up to exactly the invested share (90 % moderate, 95 % aggressive). R4_LOTS then drops each of them and the note says "one lot does not fit
  the share the weights gave it". The real cause is the optimiser's corner solution.
- Effect at aggressive: 4 of the 10 picks the walk took are dropped. The plan holds 6 stocks, three of them at the 25 % cap (EFERT, MARI, MCB:
  75 % of the amount), plus MEBL at 2.9 %. Small positions also appear: SNGP 1.26 % (PKR 12,653, under the PKR 25,000 minimum position) in
  run 12, FATIMA 3.11 % in run 13.
- Options:
  - (a) name the cause in the skip ("minimum variance gave it no weight");
  - (b) after weighting, remove any pick whose budget is under `ADVISOR_STARTER_MIN_POSITION_PKR` and walk on to the next candidate, then
    re-weight;
  - (c) give every pick a weight floor;
  - (d) use inverse volatility, a risk parity, at aggressive.

  (a) and (b) keep the method. (c) and (d) change it.

**P2. The risk levels are inverted.** Moderate plans (23.35 % volatility) are riskier than aggressive ones (21.97 %), and every aggressive plan is
labelled **below** its band (23.5 to 29 %). This follows from P1: with a 25 % cap, minimum variance concentrates in the three calmest picks.
Moderate keeps 7 stocks, 5 of them at the 15 % cap. Fixing P1 (b) or (d) would probably raise aggressive risk; this was not measured. The band
label already tells the user the result, so this is a quality problem, not a safety one.

**P3. Conservative invests half the amount at most, at every size.** 5 stocks x the 10 % cap = 50 %. The 20 % reserve stays in cash, and so does
**30 % "unallocated by the caps"**: PKR 300,000 of 1,000,000 and PKR 1,500,000 of 5,000,000. The conservative plans "fit" their band (12.76 %)
only because half the money is cash. At PKR 100,000 the caps leave 50,000 / 45,000 / 20,000 unallocated, and every position (PKR 9,800 to
24,900) is below the PKR 25,000 minimum position (the plan's own note says so at conservative and moderate). D47 chose "caps never relaxed" on purpose. Options:
- (a) keep it, and show the unallocated cash prominently;
- (b) for the starter only, a conservative max_stocks of 8 (8 x 10 % = 80 % = the investable part);
- (c) relax the cap to investable / n when the amount limits n.

None was measured.

**P4. The bonus / split screen removes POL and three banks.**
- What it removed: 11 of 100 stocks (12 would be hit), including AKBL, BAFL, NBP and POL. POL is the top fit score for every goal.
- How the screen works: it flags a close-to-close move beyond the day's price limit plus 1 point (`JUMP_TOLERANCE_PCT`) in the last 250 trading
  days.
- What is not known: the reason texts (the label and date of each break) were not kept in this run's output. The script now records them (added
  after the run). So it is not known whether these are real bonus or split events or, for example, large ex-dividend drops.
- Proposal: in the next read-only run, print the four labels and check them against the `demo-v5` announcements before changing anything.

**P5. Time: about 10 s per plan.** A `build_starter` call with its two variants took **10.2 to 11.1 s** on these prices (all in memory; database
time not included). B3a measured 1.9 s on 800-day synthetic stocks, but the real histories are up to 2,479 rows (10 years).
- Profiled on a synthetic fixture of the same shape (100 stocks x 2,479 days, no database): 3.2 s per call, about 86 % of it in
  `AsOfView.state` -> `compute_indicators` over each stock's full history. That runs once per level (3 per call), because `build_starter`
  makes a new `AsOfView` on every call.
- Not explained: the rest of the gap between 3.2 s (synthetic) and 10.5 s (real). Real data was not profiled.
- Proposals for B3b, which wants a route: keep one `AsOfView` per as_of in `AdvisorData` (as the `ScoreBook` is), or compute the screens'
  indicators on the last `HISTORY_LOOKBACK_DAYS` rows plus warm-up only. Then measure again.

**P6. The stability plan is "above" its own band.** Run 12's volatility of 22.78 % is above the stability cap at moderate (17.5 + 0.5 x 6 =
20.5 %). The stability filter is a per-stock percentile, but the portfolio of the 7 picks is still more volatile than the goal's cap. It has the
lowest median (-2.90 %) and the highest loss share (56.2 %) of the 13 runs. Options:
- (a) keep it: the label is honest;
- (b) for stability and preserve, try the safer variant first when the plan is "above";
- (c) a tighter correlation limit for stability.

Not measured.

**P7. Kept as they are, by the numbers:**
- The group cap never bound; correlation does the work. The proxy at 0.3 still puts each pick in its own group.
- The fee screen never acted first.
- The conservative PKR 100 million liquidity minimum removes 66 of 100 stocks but only 2 debatable ones, so the open question in
  `advisor-starter.md` section 7 ("may leave few candidates") is answered: **19 candidates** at conservative.

## 6. Limits of this check

- **Scope:** one as_of, one data set, one machine (dev laptop), in-sample, no model, no debate views, so every plan is preliminary.
- **Survivorship:** the candidates are today's KSE-100.
- **Assumptions:** lot size is assumed to be 1 share; fees are TO CONFIRM; capital-gains tax is not modelled.
- **Only one year is simulated:** the horizon is 1-3 years, but only 250 days are simulated (the plan's note says so).
- **Not kept:** the variants' screen counts, and the reason texts of the exclusions (P4); the script now records the latter for later runs.
- **The script is a check, not part of the app.** It imports Mizan's private `_engine` and `_pooled_query` so that both reads share one
  connection.

## 7. After D48 (second read-only run, 2026-12-09)

Decision D48 (`trader/docs/decisions.md`) changed the starter, and the check was run once more on the same data. It used the same as_of
(2026-12-08), prices from `evidence.prices` to 2026-12-08 and `demo-v5` items (19,754, hash checked). The read used one database connection,
with the session read-only (`on`). Nothing was written to any database, and no URL or setting value was printed.

The run had 15 requests: the 13 of sections 1-3, plus PKR 500,000 and 10,000,000 balanced at moderate. Sections 1-6 above describe the
**before** state and are left as they were.

What changed in the code (all tested with synthetic prices first):
- **P1.** After weighting, a pick whose budget is under the PKR 25,000 minimum position (or under the level's cap of the amount, if that is
  smaller) is dropped. The plan names the cause (for example "minimum variance gave it no weight"), takes the next candidate and re-weights.
- **P2, then its fallback.** The decided P2 (inverse volatility at aggressive) was coded first. Once P3 gave conservative 8 stocks, all at the
  10 % cap, the ordering test failed on the realistic synthetic fixture: conservative came out riskier than moderate.
  - In a sweep of 5 seeds x 4 amounts x 3 goals, P2 alone ordered 44 of 60 cases and the blend 56 of 60.
  - So D48's fallback is now the default at every level: minimum variance blended with fit-score-tilted near-equal weights, at 100 / 50 / 0 %
    minimum variance.
- **P3.** The starter's conservative `max_stocks` is now 8 (setting `ADVISOR_STARTER_MAX_STOCKS`). When cash stays uninvested beyond the reserve,
  a note with the amount and the reason comes first in the plan.
- **P5.** One `AsOfView` is kept per as_of.
- **P6.** For stability and preserve, a plan above its band is replaced by the plan one level safer, if that plan fits the requested band.

### 7.1 Before and after, per run

Invested / reserve / unallocated are % of the amount. Lot rounding and fees make up the rest; fees are 0.06 to 0.20 %. Band: `band_label` for
the requested level and goal (D45 bands). Seconds: one `build_starter` call with its variants.

| Run | Request | Picks before → after | Invested / reserve / unallocated % before → after | Vol % / drawdown %, band before → after | Seconds before → after |
|---|---|---|---|---|---|
| 1 | 100k cons. | 3 → 3 (same) | 29.5 / 20 / 50 → same | 7.84 / 7.52 below → same | 10.57 → 10.38 (first call) |
| 2 | 100k mod. | 3 → 3 (same) | 43.9 / 10 / 45 → same | 10.72 / 11.18 below → same | 10.52 → 0.22 |
| 3 | 100k aggr. | 3 → 3 (same) | 74.1 / 5 / 20 → same | 18.12 / 18.27 below → same | 10.16 → 0.13 |
| 4 | 1m cons. | 5 → 6 (+UBL) | 49.8 / 20 / 30 → 59.8 / 20 / 20 | 12.76 / 11.84 fits → 15.85 / 14.01 fits | 10.57 → 0.47 |
| 5 | 1m mod. | 7 → 8 (+FCCL) | 89.7 / 10 / 0 → 89.7 / 10 / 0 | 23.35 / 19.74 fits → **24.02 / 19.56 above** | 10.98 → 0.74 |
| 6 | 1m aggr. | 6 → 10 | 94.7 / 5 / 0 → 94.5 / 5 / 0 | 21.97 / 20.34 below → **24.88 / 19.22 fits** | 10.77 → 0.59 |
| 7 | 5m cons. | 5 → 6 (+UBL) | 49.9 / 20 / 30 → 59.8 / 20 / 20 | 12.77 / 11.86 fits → 15.87 / 14.03 fits | 10.44 → 0.47 |
| 8 | 5m mod. | 7 → 8 (+FCCL) | 89.8 / 10 / 0 → 89.8 / 10 / 0 | 23.36 / 19.75 fits → **24.04 / 19.58 above** | 11.03 → 0.76 |
| 9 | 5m aggr. | 6 → 10 | 94.8 / 5 / 0 → 94.8 / 5 / 0 | 21.99 / 20.36 below → **24.94 / 19.26 fits** | 10.69 → 0.57 |
| 10 | 1m mod. growth | 7 → 8 (+FCCL) | 89.7 / 10 / 0 → same | 23.35 / 19.74 fits → **24.09 / 19.55 above** | 11.06 → 0.85 |
| 11 | 1m mod. income | 6 → 8 (+ENGROH, SNGP) | 89.7 / 10 / 0 → 89.6 / 10 / 0 | 22.95 / 19.65 fits → 23.27 / 19.03 fits | 10.96 → 0.71 |
| 12 | 1m mod. stability | 7 → 8 (+ENGROH) | 89.7 / 10 / 0 → same | 22.78 / 21.04 above → 23.12 / 20.18 **above** (no swap, 7.4) | 10.94 → 0.66 |
| 13 | 1m mod. preserve | 8 → 8 (same tickers) | 89.7 / 10 / 0 → same | 22.80 / 18.90 fits → 23.15 / 18.65 fits | 11.00 → 0.62 |
| 14 | 500k mod. (new) | – → 8 | – → 89.5 / 10 / 0 | – → 22.79 / 19.71 fits | – → 0.88 |
| 15 | 10m mod. (new) | – → 8 | – → 89.8 / 10 / 0 | – → 24.05 / 19.58 above | – → 0.78 |

Picks after D48 (ticker, weight % of the amount):
- **Runs 4 and 7, conservative.**
  - Picks: EFERT, MARI, FATIMA, ATRL, SYS, UBL, each at 10 %.
  - Target 8, but the conservative correlation limit (0.6) skipped 13 candidates. 6 x 10 % = 60 % is invested, and 20 % of the amount stays
    unallocated.
  - The plan's first note now says so: "Cash not invested: PKR 200,000.00 (20% of the amount) ... only 6 of the 8 stocks the amount allows
    passed every rule ...".
- **Runs 5, 8 and 15, moderate.**
  - Picks: EFERT 13.9, MARI 13.7, FFC 13.5, MEBL 13.3, PSO 12.3, ENGROH 9.6, FATIMA 8.7, FCCL 4.8 (PKR 47,674 at 1m).
  - Before: four picks at the 15 % cap, and FCCL dropped with weight 0.
- **Runs 6 and 9, aggressive.**
  - Picks: EFERT 10.8, MARI 10.4, FFC 10.1, MEBL 9.8, ENGROH 9.8, HUBC 9.7, OGDC 8.9, MCB 8.7, FATIMA 8.3, PSO 8.0.
  - Before: 6 picks, from 2.9 to 24.9 %.
- **Run 10, growth.** The same 8 stocks as run 5 (rank order differs).
- **Run 11, income.** OGDC 14.0, EFERT 13.9, MEBL 13.7, FFC 13.6, SYS 12.6, ATRL 12.1, ENGROH 4.9, SNGP 4.8.
- **Run 12, stability.**
  - Picks: EFERT 14.2, FFC 13.9, MARI 13.8, MEBL 13.7, PSO 12.5, SYS 11.3, ENGROH 5.7, SNGP 4.6.
  - SNGP is now PKR 46,250; it was PKR 12,653, under the minimum position.
- **Run 13, preserve.** OGDC 14.2, EFERT 14.1, MCB 14.0, FFC 13.9, ATRL 12.1, SNGP 8.1, ENGROH 7.5, FATIMA 5.9.
- **Run 14, 500k moderate.**
  - Picks: EFERT 14.0, MARI 13.7, FFC 13.5, MEBL 13.4, ATRL 11.8, PSO 10.8, FATIMA 6.5, ENGROH 5.9.
  - P1 dropped FCCL, MLCF and DGKC. The blend gave each less than PKR 25,000, so ATRL (rank 17) came in.

### 7.2 Volatility against the band, per level (balanced)

| Level (band vol / drawdown %) | PKR 100,000 | PKR 1,000,000 | PKR 5,000,000 |
|---|---|---|---|
| conservative (12-17.5 / 8-17.5) | 7.84 below | 15.85 fits | 15.87 fits |
| moderate (17.5-23.5 / 17.5-27.5) | 10.72 below | 24.02 **above** (0.52 points over) | 24.04 **above** |
| aggressive (23.5-29 / 27.5-37.5) | 18.12 below | 24.88 fits | 24.94 fits |

- **Ordering.** Volatility is now ordered conservative < moderate < aggressive at every amount. Before D48, aggressive (21.97) was below moderate
  (23.35).
- **New problem.** Moderate is now above its band, by 0.52 points at 1m.
- **P2 as first decided, on the same data.** The script also built the three 1m balanced plans with P2's first setting (minimum variance,
  minimum variance, inverse volatility), in memory, with no new read:

  | Level | Vol % | Drawdown % | Band | Picks |
  |---|---|---|---|---|
  | conservative | 15.85 | 14.01 | fits | 6 |
  | moderate | 22.04 | 19.94 | fits | 6 |
  | aggressive | 24.54 | 19.50 | fits | 10 |

  - On real prices, P2 alone was also ordered, and all three plans fit.
  - Its moderate plan has only 6 picks: P1 dropped 10 candidates in turn, 7 of them because minimum variance gave them no weight. The 6 sit at
    the 15 % cap.
  - So the blend was chosen on the synthetic fixture, and on this one real date P2 alone does better on the band. **This needs your choice**
    (7.6). Nothing was tuned on it.
- **Small amounts.** At PKR 100,000 every level is below its band. The amount allows 3 stocks at the cap, and 45 to 50 % of the amount stays in
  cash at conservative and moderate. The note says so first (P3).

### 7.3 Minimum position (P1)

- No pick in any of the 15 plans is under PKR 25,000, or under the level's cap where the cap is smaller (the 100k plans).
- The rule acted only in run 14, where it dropped 3 candidates.
- Before D48, 7 runs held picks with zero weight. Those picks were dropped at lots, with the message "one lot does not fit".

### 7.4 Band swap (P6)

- **Run 12, stability at moderate, is still above its band.** Volatility is 23.12 % against the stability cap of 20.50 %.
  - The conservative stability plan was tried. It has only 2 picks and 4.68 % volatility, which is **below** the moderate band. So it was not
    used, and the plan keeps its "above" label.
  - The trace says exactly this.
- **Run 13, preserve, fits.** No swap was tried.
- No plan in this run was swapped. The swap itself is tested only on synthetic prices.

### 7.5 Time per plan (P5)

- **Calls after the first:** 0.13 to 0.88 s (mean 0.60 s) with variants, against 10.2 to 11.1 s before. That meets the target ("well under
  3 s per plan with variants").
- **The first call at an as_of still took 10.38 s.** It computes the indicators of 100 stocks over histories of about 10 years, and the view
  then keeps them.
- **So the target is not met for the first plan of each as_of.** Options, not implemented:
  - warm the view once per as_of when the trader starts or the data is refreshed;
  - compute the indicators on the last few years only. This would change indicator values, so it needs a check.

### 7.6 Bonus / split breaks of POL, AKBL, BAFL and NBP (P4, investigation only)

- **Window.** These are the breaks `find_events` reports in the last 250 trading days (from 2025-12-05) to 2026-12-08, as the screen sees them.
- **Matching.** Each break was matched against the ticker's `demo-v5` items (not prices) within 15 calendar days. Only the first 18 words of
  each item were printed.
- **Paraphrase only.** The items' wording is not copied here.

| Ticker | Break date | Move as printed | Detector | Items within 15 days in `demo-v5` |
|---|---|---|---|---|
| POL | 2026-10-12 | -11.94 % | not adjusted (ratio 1.136, no clean ratio) | 9 items (detail below) |
| AKBL | 2026-03-09 | -11.90 % | not adjusted (ratio 1.135, no clean ratio) | none: the date is before `demo-v5`'s window (from 2026-04-13) |
| BAFL | 2026-04-20 | -48.39 % | adjusted, factor 2 (residual +3.22 %) | 8 items (detail below) |
| NBP | 2026-03-17 | -16.82 % | adjusted, factor 1.25 (residual +3.98 %) | none: before the window |

Items near POL's break:
- AGM notice (2026-09-28) and annual report sent to shareholders (09-29);
- directors' disclosures of interest (10-07, 10-08) and a board meeting and closed-period notice (10-09);
- the AGM's resolutions (10-19);
- first-quarter results (10-20).

Items near BAFL's break:
- a board meeting notice (04-14);
- first-quarter results and a material-information disclosure (04-23);
- a newspaper notice of an interim cash dividend and book closure (04-27);
- a quarterly report (04-30) and a notice about financial statements (05-04).

**Finding: the data do not show that these breaks are dividends, so no fix is proposed (D48 P4), and the screen is unchanged.**
- **POL.** The fall is the size of a large cash dividend. It came a week before the AGM, with an AGM notice in the window, so a final dividend's
  ex-date is possible. But no item within 15 days names a dividend or a book closure in its first words.
- **BAFL.** A halving is not the size of a dividend. The detector read it as a factor-2 split. The interim-dividend notice is dated a week
  after the break, and no nearby item names a bonus or split in its first words.
- **AKBL and NBP.** These cannot be checked with `demo-v5`: both breaks are before its first date.
- **What would settle it:** PSX's book-closure / payout announcements for January to October 2026, or the full text of the POL and BAFL items.
  The items are in the database only on this machine (the local `demo-v5` folder holds only its manifest), and this task allowed one read.

### 7.7 What was checked and what was not

- **Checked:** the 15 plans above, read-only, one connection, on 2026-12-08 data; the P2 comparison in memory; the P4 break report. Both test
  suites (synthetic prices only) before every commit.
- **Not checked:**
  - other as_of dates;
  - any debate views (all plans are preliminary);
  - the band swap on real prices (no real plan triggered it);
  - whether the blend or P2 alone is better on dates other than 2026-12-08;
  - the cause of the four breaks;
  - the first-call time on the lab machine.
- **Open choice for the team:** keep the blend (ordered on 56 of 60 synthetic cases; moderate 0.52 points above its band on 2026-12-08), or go
  back to P2 alone (ordered on 44 of 60 synthetic cases; all three levels fit on 2026-12-08). Both are settings:
  - `ADVISOR_STARTER_WEIGHTS`;
  - `ADVISOR_STARTER_MV_SHARE`.

## 8. After B3b and D49 (third read-only run, B3c, 2026-12-09)

One run of `python scripts/advisor_starter_check.py --database --snapshot demo-v5 --warm --advice` (from `trader/backend`), at as_of 2026-12-08. No
model call; no code, setting or threshold changed.

- **Data.** Prices from `evidence.prices` to 2026-12-08 (100 tickers, 7.9 s) and the `demo-v5` items (19,754, hash checked, 2.9 s), on **one** database
  connection set read-only. Nothing was written. Only counts, tickers and numbers were printed; the full output stayed in a scratch folder.
- **What ran.** The 15 requests of section 7 (the 13 usual plus PKR 500,000 and 10,000,000 balanced moderate). For each, `build_starter` with its
  variants (timed as `POST /advise/starter` times its first answer), then `run_debates_and_explain` unchanged, with the debate stage stubbed: a
  repository with no stored runs, no model, no new debate (`new_debates` 0, `stored_debates` 0 in all 15), and the template explanation.
  `--advice` is new in the script (one test).

### 8.1 Time

| What | Seconds |
|---|---|
| Warm-up (scorebook 0.52 s, then the indicators of 100 stocks) | 11.11 |
| First plan after the warm-up (PKR 100,000 conservative) | 0.16 |
| Later plans (with variants), 14 plans | 0.14 to 1.17, mean 0.84 |
| Longest plan: PKR 10,000,000 moderate | 1.17 |
| The job's stage 2 (rebuild with no views, template) | 0.14 to 1.18; the template itself about 0.001 |

- No plan took over 3 s after the warm-up. The first plan after the warm-up was fast; that request is a small one (3 picks), so it says little about
  the first big plan. The first big plan (PKR 1,000,000 conservative, run 4) took 0.76 s, also after the warm-up and with the indicators in place.
- The warm-up (11.1 s) is longer than the 3.1 s measured on synthetic prices (section 5 of `advisor-starter-api.md`). It runs in the background at
  startup; a request waits at most `ADVISOR_WARM_WAIT_S` = 120 s.

### 8.2 Plans above their band: the retry

- **No requested plan was above its band after the retry, and none was above its band without being retried.** 14 plans fit or were below
  their band on the first build; 1 was above and was retried.
- **Run 12, PKR 1,000,000 moderate stability: retried, fits afterwards.** Volatility 22.79 % was above the stability limit; the same picks at scale
  0.8546 gave 19.47 % volatility and 18.23 % drawdown, which fits. 13.08 % of the amount is held in cash for volatility (and said so). It is recommended,
  and there was no promotion of a safer plan, because none was needed. **Not recommended: 0 plans. Safer plan promoted: 0 plans.**
- **Runs 1 to 3, PKR 100,000, are below their band** (7.84, 10.72, 18.12 % volatility; 3 picks each). Below the band is not retried and not flagged;
  the amount allows three positions at the cap (section 7.2).
- The retry's "not recommended" and promotion paths therefore **did not occur** on this date; they are still tested on synthetic prices only.

### 8.3 `left_plan`

- **Empty for all 15 plans.** This is expected here and should not be read as a check of the rule: with no debate views the plan built again is the
  same plan (same picks in all 15), so no pick can leave it without a swap. The `left_plan` logic on real data needs a run with views (it needs
  stored or new debates), which this task did not allow.

### 8.4 Money: invested, reserve, unallocated (% of the amount)

| Run | Request | Picks | Invested | Reserve | Unallocated | Held for vol. | Vol % / band |
|---|---|---|---|---|---|---|---|
| 1 | 100k conservative | 3 | 29.53 | 20.0 | 50.0 | 0 | 7.84 below |
| 2 | 100k moderate | 3 | 43.91 | 10.0 | 45.0 | 0 | 10.72 below |
| 3 | 100k aggressive | 3 | 74.10 | 5.0 | 20.0 | 0 | 18.12 below |
| 4 | 1m conservative | 6 | 59.76 | 20.0 | 20.0 | 0 | 15.85 fits |
| 5 | 1m moderate | 6 | 89.73 | 10.0 | 0.0 | 0 | 22.04 fits |
| 6 | 1m aggressive | 10 | 94.64 | 5.0 | 0.0 | 0 | 24.54 fits |
| 7 | 5m conservative | 6 | 59.84 | 20.0 | 20.0 | 0 | 15.87 fits |
| 8 | 5m moderate | 7 | 89.78 | 10.0 | 0.0 | 0 | 22.05 fits |
| 9 | 5m aggressive | 10 | 94.76 | 5.0 | 0.0 | 0 | 24.57 fits |
| 10 | 1m moderate growth | 6 | 89.73 | 10.0 | 0.0 | 0 | 22.04 fits |
| 11 | 1m moderate income | 6 | 89.74 | 10.0 | 0.0 | 0 | 22.95 fits |
| 12 | 1m moderate stability | 6 | 76.67 | 10.0 | 0.0 | 13.08 | 19.47 fits (after retry) |
| 13 | 1m moderate preserve | 8 | 89.70 | 10.0 | 0.0 | 0 | 22.80 fits |
| 14 | 500k moderate | 6 | 89.58 | 10.0 | 0.0 | 0 | 22.00 fits |
| 15 | 10m moderate | 7 | 89.79 | 10.0 | 0.0 | 0 | 22.05 fits |

Invested includes the lots' cost only; fees are 0.06 to 0.20 % and lot rounding 0.02 to 1.0 %, which make up the rest of each row to 100 %.
- **Conservative** invests about 60 % at PKR 1m and 5m (reserve 20 %, unallocated 20 %: 6 stocks at the 10 % cap); **moderate** about 90 %; **aggressive**
  about 95 %. At PKR 100,000 the cash share is large at every level (section 7.2).
- Volatility is ordered by level at every amount (1m: 15.85 / 22.04 / 24.54 %).
- With the debate stage stubbed, the explanation is the template in all 15 runs, and it passes the code's check in all 15.
- The blend (D48), on the same data and in memory: conservative 15.85 %, moderate 22.32 % (8 picks), aggressive 24.88 %, all fit. Not used.

### 8.5 Something clearly wrong?

No: nothing above its band without a retry, no stock dropped without a reason (`left_plan` empty, and `exclusions` / `skips` carry the reasons), no
time over 3 s after the warm-up. So nothing was changed beyond the check script's `--advice` option.

### 8.6 What was checked and what was not

- **Checked:** the 15 requests above on 2026-12-08 data, read-only, with the debate stage stubbed; the route's code stage and the job's stage 2 as
  functions (the same ones the route calls), the template explanation and its check; time after a warm-up. Both full suites once, before the code
  commit (synthetic prices and fakes only): `trader/backend` 1,381 passed, 7 skipped, 4 xfailed; root 550 passed, 2 skipped.
- **Not checked:**
  - the HTTP route itself and the job manager on real data (the functions were called directly);
  - any debate views, so the swaps, `left_plan` with real content, the promotion of a safer plan and the "not recommended" path on real prices;
  - a model's explanation or a model debate;
  - other as_of dates; the warm-up on the lab machine; the Flutter app against the route.
