# Advisor calibration run on real prices (task B2b, 2026-12-09)

A read-only check of the B2 scorecard (`advisor-scorecard.md`) on real PSX prices before B3, to see what the risk bands and the stock filters
do. Script: `backend/scripts/advisor_calibration.py` (documented in its header; tests on synthetic fixtures in
`backend/tests/test_advisor_calibration.py`). Decision: **D45** in `../decisions.md`. **Update (task B2c, D46): the percentile filter rule and a
market-residual sector proxy are now implemented and re-measured: section 9.** Sections 1 to 8 describe the B2b run with B2's code.

**How it was run.** `python scripts/advisor_calibration.py --database --json <scratch file>` from `trader/backend`, once, on 2026-12-09.
It made **one** read-only query on the central database through the existing reader settings (Mizan's `DbPrices.warm`, a `SELECT` on
`evidence.prices` for 100 tickers; 7.3 s). Nothing was written to any database; the JSON output stayed in a scratch folder outside the repo.
Only counts, aggregate statistics, tickers and scores were printed. Candidates: the 100 tickers of `data/kse100_names.json` (the `demo-v5`
KSE-100 list, B1); debatable: the 25 of `app/data/universe.json` (all 25 are in the 100). Prices: `evidence.prices to 2026-12-08`.
Settings used: the B2 starting values (bands 8-16 / 8-20, 12-22 / 15-30, 18-32 / 25-45; stability point 0.5; cluster correlation 0.5, overlap 120).
**Everything here is in-sample description of one data set, not a forecast and not an accuracy claim.** Survivorship: every as_of uses
today's KSE-100 members.

## 1. Scorecards

| | 2026-12-08 | 2026-10-12 | 2026-06-30 |
|---|---|---|---|
| Scored (of 100 candidates) | 100 | 100 | 100 |
| Debatable stocks scored (of 25) | 25 | 25 | 25 |
| Flag `history_short` (under 751 rows) | 1 | 1 | 1 |
| Flag `corporate_action_breaks` (in the last 3 years) | 37 | 42 | 47 |
| Flags `stale_price`, `gaps`, `halts`, `no_prices` | 0 each | 0 each | 0 each |
| Scorebook build (100 stocks, dev laptop) | 0.45 s | 0.45 s | 0.45 s |

Distribution over the scored stocks (min / p10 / p50 / p90 / max):

| Metric | 2026-12-08 | 2026-10-12 | 2026-06-30 |
|---|---|---|---|
| `vol_250`, % a year | 14.2 / 24.8 / 39.1 / 49.7 / 66.9 | 14.5 / 26.2 / 40.5 / 53.0 / 63.3 | 15.6 / 29.5 / 42.0 / 54.3 / 65.4 |
| `max_drawdown_1y`, % | 9.5 / 20.7 / 34.4 / 47.5 / 59.5 | 13.0 / 21.4 / 34.3 / 46.9 / 68.4 | 13.0 / 20.8 / 35.3 / 51.6 / 66.8 |
| `median_value_20`, PKR million | 0.0 / 2.3 / 31.4 / 355.2 / 838.8 | 0.1 / 1.9 / 29.9 / 245.9 / 606.5 | 0.1 / 2.0 / 96.2 / 659.5 / 1,830.0 |

(0.0 = under PKR 50,000 a day.) A typical KSE-100 stock had a 250-day volatility near 40 % and a worst 1-year drawdown near 35 %;
the calmest stock was at 14 to 16 % volatility. The B2 portfolio bands top out at 32 % (aggressive).

## 2. Stock filters with the B2 bands

Scored stocks passing (share of the 100):

| Filter (B2 rule) | conservative | moderate | aggressive |
|---|---|---|---|
| Stability, `vol_250` <= cap (12 / 17 / 25 %), 2026-12-08 | 0 (0 %) | 2 (2 %) | 11 (11 %) |
| Stability, 2026-10-12 | 0 (0 %) | 2 (2 %) | 9 (9 %) |
| Stability, 2026-06-30 | 0 (0 %) | 1 (1 %) | 6 (6 %) |
| Preserve, `max_drawdown_1y` <= band top (20 / 30 / 45 %), 2026-12-08 | 9 (9 %) | 35 (35 %) | 87 (87 %) |
| Preserve, 2026-10-12 | 8 (8 %) | 33 (33 %) | 86 (86 %) |
| Preserve, 2026-06-30 | 5 (5 %) | 30 (30 %) | 78 (78 %) |

No stock was excluded as "cannot be checked". **Stability excludes 89 to 100 % of the universe at every level and date; Preserve excludes
91 to 95 % at conservative and 65 to 70 % at moderate.** As the B2 caveat expected, comparing one stock with a portfolio band removes nearly
everything at the careful levels.

The 25 debatable stocks, scored and passing per goal x risk level (conservative / moderate / aggressive), B2 bands:

| Goal | 2026-12-08 | 2026-10-12 | 2026-06-30 |
|---|---|---|---|
| preserve | 2 / 11 / 24 | 2 / 11 / 24 | 1 / 10 / 23 |
| income (filter skipped: no dividend record) | 25 / 25 / 25 | 25 / 25 / 25 | 25 / 25 / 25 |
| growth (no filter) | 25 / 25 / 25 | 25 / 25 / 25 | 25 / 25 / 25 |
| stability | 0 / 0 / 1 | 0 / 0 / 1 | 0 / 0 / 1 |
| balanced (no filter) | 25 / 25 / 25 | 25 / 25 / 25 | 25 / 25 / 25 |

So a Stability question could never be answered with a debatable pick, and a conservative Preserve question would have 1 or 2.

## 3. Reference portfolios

Daily rebalanced to their weights; clean returns as in the scorecard (a missing day counts as no move). Members fixed at as_of; in each
window a member needs a return on at least 80 % of the window's days; (c) and (d) are weighted from that window's own returns
(in-sample: this measures what risk is achievable, not what an investor would have earned). Rolling windows: 250 trading days, one every
21 trading days back from as_of to the start of the data (first window ends in October or November 2017). 2026-12-08's 10 most liquid stocks:
MLCF, ENGROH, DGKC, LUCK, FFC, HUBC, MARI, UBL, OGDC, FCCL.

Last 250 trading days to as_of (annual volatility % / worst drawdown %):

| Portfolio | 2026-12-08 | 2026-10-12 | 2026-06-30 |
|---|---|---|---|
| (a) equal weight, all 100 scored | 25.4 / 24.6 | 26.0 / 24.6 | 24.9 / 24.6 |
| (b) equal weight, 10 most liquid | 32.3 / 26.2 | 31.8 / 26.3 | 31.2 / 27.3 |
| (c) minimum variance, 25 debatable, 15 % cap | 21.6 / 18.3 | 22.8 / 18.8 | 22.8 / 19.0 |
| (d) inverse volatility, 25 debatable | 27.1 / 22.4 | 28.2 / 22.6 | 27.4 / 22.7 |

Rolling 250-day windows up to 2026-12-08 (108 windows; min / p10 / p50 / p90 / max):

| Portfolio | Volatility % | Worst drawdown % | Members |
|---|---|---|---|
| (a) | 15.1 / 16.4 / 18.8 / 25.6 / 28.2 | 7.4 / 10.8 / 24.6 / 33.7 / 45.1 | 76 to 100 |
| (b) | 16.1 / 18.3 / 22.5 / 32.0 / 34.1 | 10.1 / 12.7 / 25.9 / 37.0 / 39.7 | 10 |
| (c) | 9.4 / 10.8 / 15.2 / 21.7 / 25.9 | 6.3 / 7.4 / 11.8 / 26.0 / 31.7 | 25 |
| (d) | 13.4 / 15.2 / 19.2 / 27.3 / 30.4 | 8.6 / 9.1 / 16.1 / 34.4 / 38.4 | 25 |

The ranges up to 2026-10-12 (107 windows) and 2026-06-30 (103 windows) are within about 1 point of these, except (b), whose members change
with the as_of (2026-10-12: volatility 20.0 / 22.8 / 25.5 / 32.7 / 37.0, drawdown 12.8 / 16.2 / 30.0 / 40.4 / 51.4). Full rows in the JSON
output of the script.

**What this says.** The last year was one of the most volatile in the data: even the minimum-variance portfolio (21.6 %) sits at its own
90th percentile, and nothing all-stock reached the B2 conservative band (8-16 %) in the last year. Over 2017-2026, the lowest-risk construction
ranged 9 to 26 % and the riskiest 16 to 34 %.

## 4. Sector proxy (correlation groups: a PROXY, not sectors)

| | 2026-12-08 | 2026-10-12 | 2026-06-30 |
|---|---|---|---|
| Groups | 35 | 36 | 53 |
| Largest sizes | 62, 2, 2, 2, 2 | 63, 2, 2, 1, 1 | 26, 12, 6, 3, 2 |
| Stocks alone (singletons) | 30 | 33 | 45 |

Stability (on the 100 stocks scored at both dates): 2026-12-08 vs 2026-10-12 adjusted Rand index **0.92** (same-group pairs 1,895 and 1,955,
1,832 in both, Jaccard 0.91); 2026-12-08 vs 2026-06-30 **0.22** (1,895 vs 413 pairs, 379 in both, Jaccard 0.20); 2026-10-12 vs 2026-06-30 0.22.

Five largest groups at **2026-12-08** (proxy: a correlation group from 1-year daily returns, not a sector):
- P1 (62): ABL, ABOT, AGP, AHCL, AIRLINK, AKBL, BAFL, BAHL, BOP, BWCL, CHCC, CPHL, DGKC, EFERT, ENGROH, FABL, FATIMA, FCCL, FFC, FFL, GAL, GHGL,
  GHNI, GLAXO, HALEON, HBL, HMB, HUBC, ILP, IMAGE, INDU, INIL, ISL, JVDC, KOHC, KTML, LCI, LUCK, MARI, MCB, MEBL, MLCF, NATF, NBP, NCPL, NML,
  NPL, OGDC, PAEL, PIBTL, PKGS, POWER, PPL, PSO, PSX, PTC, SEARL, SNGP, SSGC, SYS, TGL, UBL
- P2: ATLH, THALL. P3: ATRL, CNERGY. P4: HINOON, PIOC. P5: KEL, SAZEW.

For comparison, at **2026-06-30** (same proxy, same threshold): P1 (26): CHCC, CPHL, DGKC, FATIMA, FCCL, FFL, GAL, GHNI, HUBC, INIL, ISL, KOHC,
LUCK, MARI, MLCF, NML, OGDC, PAEL, PIBTL, POWER, PPL, PSO, SAZEW, SEARL, SNGP, SYS; P2 (12): ABL, AKBL, BAFL, BAHL, BOP, FABL, HBL, HMB, MCB, MEBL,
NBP, UBL; P3 (6): ABOT, AGP, GLAXO, HALEON, HINOON, SHFA; P4 (3): EFERT, ENGROH, FFC; P5 (2): AHCL, PKGS.

**What this says.** In mid-2026 the proxy found sector-like groups (the banks, the pharmaceutical companies, the fertiliser makers). Over the year to
October and December 2026 the market moved together so strongly that average linkage at 0.5 put 62 of 100 stocks in one group. The groups are
stable over two months (0.92) but not over five (0.22). As it stands, B3's rule "at most one or two stocks per correlation group" would allow
only one or two stocks from 62 of the 100. **Not changed here** (not asked, and it needs a team choice): options are clustering on returns
with the market's equal-weight return removed, a higher `ADVISOR_CLUSTER_MIN_CORR`, or real sector tags.

## 5. Top 10 per goal at 2026-12-08 (overall fit score, which does not depend on the risk level; names only, no claim)

Filter columns: passes the goal's filter at conservative / moderate / aggressive with the B2 bands (Y / n); D = debatable.

| # | preserve | income | growth | stability | balanced |
|---|---|---|---|---|---|
| 1 | POL 90.5 D YYY | POL 88.5 D | POL 81.4 D | POL 86.6 D nnY | POL 83.0 D |
| 2 | DCR 88.0 YYY | DCR 85.2 | MTL 79.9 | MTL 83.6 nnY | MTL 81.0 |
| 3 | MTL 86.3 YYY | MTL 84.8 | EFERT 79.7 D | DCR 81.4 nnY | EFERT 78.6 D |
| 4 | NESTLE 84.8 YYY | NESTLE 81.3 | ENGROH 77.7 D | COLG 79.5 nYY | DCR 76.0 |
| 5 | COLG 81.9 YYY | COLG 78.9 | MARI 76.1 D | EFERT 78.1 D nnn | MARI 75.9 D |
| 6 | INDU 80.1 nYY | OGDC 77.8 D | COLG 75.6 | APL 76.5 nnn | COLG 75.2 |
| 7 | APL 78.8 YYY | INDU 77.0 | FFC 75.0 D | FFC 75.0 D nnn | FFC 73.9 D |
| 8 | OGDC 77.8 D nYY | EFERT 76.8 D | APL 72.9 | MARI 74.6 D nnn | APL 72.3 |
| 9 | ABL 77.4 nYY | APL 75.8 | DCR 72.7 | NESTLE 73.5 nYY | MEBL 71.6 D |
| 10 | EFERT 76.8 D nYY | MARI 74.4 D | PAKT 71.8 | MEBL 73.1 D nnn | ENGROH 71.5 D |

Names: POL Pakistan Oilfields, DCR Dolmen City REIT, MTL Millat Tractors, NESTLE Nestle Pakistan, COLG Colgate-Palmolive (Pakistan), INDU Indus
Motor, APL Attock Petroleum, OGDC Oil & Gas Development, ABL Allied Bank, EFERT Engro Fertilizers, ENGROH Engro Holdings, MARI Mari Energies, FFC
Fauji Fertilizer, PAKT Pakistan Tobacco, MEBL Meezan Bank (from `data/kse100_names.json`). Income and preserve differ only in weights (both are
risk + liquidity today), so their lists are nearly the same; the same few calm, liquid stocks top every goal. 6 of the 10 balanced names and 3 of
the 10 preserve names are debatable; DCR, MTL, NESTLE, COLG, APL, INDU, ABL, PAKT cannot be picked (not in `universe.json`).

## 6. Information coefficient (reported as it came out; nothing tuned on it)

Monthly Spearman IC of each goal's overall score at a month-end vs the clean return to the next month-end, 2017-10-31 to 2026-10-30
(score dates), one scorebook per month-end (50.8 s for all goals).

| Goal | Months | Mean IC | SD | t | Months with IC > 0 | Stocks per month (min / p10 / p50 / p90 / max) |
|---|---|---|---|---|---|---|
| preserve | 109 | 0.061 | 0.221 | 2.86 | 65 % | 6 / 80 / 88 / 100 / 100 |
| income | 109 | 0.061 | 0.201 | 3.19 | 63 % | same |
| growth | 109 | 0.064 | 0.203 | 3.27 | 64 % | same |
| stability | 109 | 0.071 | 0.221 | 3.34 | 64 % | same |
| balanced | 109 | 0.064 | 0.204 | 3.26 | 66 % | same |

**Read with care.** The candidates are today's KSE-100 members at every month (survivorship bias: stocks that later fell out of the index are
missing, which can inflate a score that favours calm, liquid stocks); the five goals share the same three families, so the five rows are not
independent; one data set, in-sample, no transaction costs. This is not an accuracy claim (trader rule 10: accuracy claims come only from the
testkit). **No weight, threshold or band was changed because of these numbers** (D45).

## 7. Proposal and what was implemented

**Risk bands (implemented as the new defaults of `ADVISOR_RISK_BANDS`, a settings change only).** Rule, fixed before looking at which
stocks it favours and using risk only (never returns or the IC): pool the rolling 250-day windows up to 2026-12-08 of the four reference
portfolios (432 windows); the 5th to 95th percentile is the achievable range; conservative = its lowest third, moderate = the middle third,
aggressive = the top third; rounded to 0.5. Volatility range 11.92 to 29.12 %, drawdown range 7.89 to 37.41 %.

| Level | Volatility band (B2 -> D45) | Worst-drawdown band (B2 -> D45) | Stability cap (point 0.5) |
|---|---|---|---|
| conservative | 8-16 -> **12-17.5** | 8-20 -> **8-17.5** | 12 -> 14.75 |
| moderate | 12-22 -> **17.5-23.5** | 15-30 -> **17.5-27.5** | 17 -> 20.5 |
| aggressive | 18-32 -> **23.5-29** | 25-45 -> **27.5-37.5** | 25 -> 26.25 |

The bands no longer overlap (edges are shared and count as inside). With them, the last-year portfolios label as follows (`band_label`, goal
balanced): (c) minimum variance 21.6 / 18.3 fits moderate (above conservative); (a) equal weight 25.4 / 24.6 and (d) inverse volatility
27.1 / 22.4 fit aggressive; (b) the 10 most liquid, 32.3 %, is above aggressive. Arithmetic, not measured: a constant 20 % cash reserve
(conservative in `risk.py`) scales a daily-rebalanced portfolio's volatility by 0.8, so (c) with that reserve would be about 17.3 %, inside the
conservative band.

**Stock filters (proposed here, NOT implemented in B2b; implemented in B2c, section 9).** The current filters exclude more than half the universe (up to 100 %), so the proposal is a
percentile rule within the scoring universe at as_of: Stability keeps the stocks whose `vol_250` is in the lowest third / half / two thirds
of the scored universe at conservative / moderate / aggressive; Preserve does the same with `max_drawdown_1y`. The thresholds this would give:

| | conservative | moderate | aggressive |
|---|---|---|---|
| Stability, `vol_250` at or below, 2026-12-08 / 10-12 / 06-30 | 33.7 / 34.3 / 36.7 % | 39.1 / 40.5 / 42.0 % | 43.5 / 45.2 / 45.8 % |
| Preserve, `max_drawdown_1y` at or below | 29.8 / 30.6 / 30.7 % | 34.4 / 34.3 / 35.3 % | 39.5 / 38.5 / 39.6 % |

This is not a settings change: `goal_filter` compares a stock's raw number with the band and does not see the universe's percentiles (the
book holds them as `pct_vol_250` and `pct_max_drawdown_1y`), so it needs a code change in `app/advisor/goals.py` and the `rank` call. The code is
left as is. Under the new D45 bands the current filters still exclude most stocks (scored stocks passing, 2026-12-08 / 10-12 / 06-30):
Stability conservative 1 / 1 / 0, moderate 4 / 4 / 2, aggressive 14 / 10 / 6; Preserve conservative 6 / 5 / 2, moderate 28 / 27 / 25,
aggressive 61 / 62 / 57. (The debatable-stock counts in section 2 were measured with the B2 bands only; they were not re-measured with
the D45 bands, which would need another database read.) **B3 should not rely on the Stability and Preserve stock filters** until the team
picks the percentile rule or another one.

## 8. Not done / limits

- One run, one machine, one data set; no model; nothing written to any database. The per-stock metrics of this run are not kept (only the
  aggregates in the scratch JSON, not committed).
- Survivorship (today's KSE-100 at every date); rolling windows overlap (one every 21 days, 250 long), so the 108 windows are not independent.
- The sector proxy's single large group (section 4) is unresolved; the cluster settings were not changed.
- Team to confirm: the D45 bands (still starting values), the percentile filter rule, the proxy method.

## 9. Task B2c (2026-12-09): percentile stock filters and the market-residual proxy, implemented and re-measured (D46)

**What changed in the code** (commit `de743ed`, decided by Shahzeb; details in `advisor-scorecard.md` sections 5 to 7 and 9):
- `goal_filter` (`app/advisor/goals.py`): Stability keeps the stocks whose `vol_250` is in the lowest third / half / two thirds of the scoring
  universe at as_of (conservative / moderate / aggressive), Preserve the same on `max_drawdown_1y`. Rule: the stock's percentile on the metric
  within the scored stocks (100 = lowest, the scorecard's own formula; ties count half) must be at least 100 x (1 - share). With n distinct values
  the stock at ascending position i (0-based) passes exactly when i <= share x (n - 1): of 100 stocks, 34 / 50 / 67 pass. The shares are the setting
  `ADVISOR_FILTER_KEEP_SHARE` (validated: both goals, all three levels, 0 < share <= 1, a riskier level never keeps fewer). The universe's
  distribution is built once per as_of in the `ScoreBook` (`filter_universe`); the filters no longer read the portfolio bands.
- Sector proxy (`app/advisor/sector_proxy.py`): each day, the equal-weight mean return of the scored stocks is subtracted from every stock's return;
  the residuals are correlated (same 250-day window, same 120-day overlap rule) and clustered by the same deterministic average linkage at
  `ADVISOR_CLUSTER_MIN_CORR` 0.5. New cap: no group may hold more than `ADVISOR_CLUSTER_MAX_SHARE` = 0.2 of the scored stocks (floor, so 20 of
  100). If one would, the threshold is raised in steps of `ADVISOR_CLUSTER_CAP_STEP` = 0.01 until none does; the threshold used is recorded
  (`SectorProxy.used_corr`, and `sector_proxy_threshold` in each scorecard item). Why 0.2: it is above the largest sector-like family the
  company names suggest (14 of the 100 names in `data/kse100_names.json` contain "Bank", 10 contain "Cement"), so the cap should only stop a
  market-wide group, not a real one. Team to confirm.

**How it was run.** `python scripts/advisor_calibration.py --database --no-ic --json <scratch file>` from `trader/backend`, once, on 2026-12-09,
after the code commit. **One** read-only query on `evidence.prices` through the existing reader settings, as in B2b (the query's duration was not
kept: the printout was cut to its last lines). Nothing was written to any database; the JSON stayed in a scratch folder outside the repo. No IC was
computed (`--no-ic`) and nothing was chosen from returns. Bands: the D45 defaults. Same candidates (100 KSE-100 stocks; debatable: the 25 of
`universe.json`), same three dates. Scorebook build 0.45 to 0.50 s per date (now including the proxy's residuals and the cap check).

### 9.1 Filters under the percentile rule

| | conservative | moderate | aggressive |
|---|---|---|---|
| Stability or Preserve, scored stocks passing (each date, each goal) | 34 of 100 | 50 of 100 | 67 of 100 |
| Stability cut-off, `vol_250` %, 2026-12-08 / 10-12 / 06-30 | 33.73 / 34.26 / 36.70 | 39.13 / 40.49 / 41.97 | 43.51 / 45.20 / 45.79 |
| Preserve cut-off, `max_drawdown_1y` %, same dates | 29.77 / 30.56 / 30.70 | 34.39 / 34.34 / 35.33 | 39.46 / 38.46 / 39.61 |

(The cut-off is the value at the share's linear quantile, shown in each filter reason; the decision uses the percentile.) No stock was "cannot
be checked". The 25 debatable stocks, passing (counted on their percentile within the 100, not within the 25):

| Goal | 2026-12-08 (cons / mod / aggr) | 2026-10-12 | 2026-06-30 |
|---|---|---|---|
| stability | 10 / 16 / 19 | 9 / 17 / 20 | 10 / 18 / 19 |
| preserve | 10 / 17 / 22 | 11 / 17 / 21 | 11 / 18 / 22 |
| income (filter skipped: no dividend record), growth, balanced (no filter) | 25 / 25 / 25 | 25 / 25 / 25 | 25 / 25 / 25 |

**At least 9 debatable stocks pass every goal at every level and date**, so the "fewer than 3" case did not occur and no fallback is needed
on this data. (B2: Stability 0 / 0 / 1 and Preserve 2 / 11 / 24.) The debatable stocks are calmer than the universe: 9 to 11 of the 25 (36 to 44 %)
are in the universe's lowest third. If a future universe ever leaves fewer than 3, the proposal (not implemented) is: widen the share one level at a
time (a third -> a half -> two thirds) for that question only and say so in the trace; if still fewer than 3, drop the filter and rank by the goal's
fit score alone, with the reason shown.

### 9.2 Sector proxy on residual returns (a PROXY, not sectors)

| | 2026-12-08 | 2026-10-12 | 2026-06-30 |
|---|---|---|---|
| Groups (B2's raw method in brackets) | 89 (35) | 90 (36) | 94 (53) |
| Largest sizes | 5, 4, 3, 2, 2 (62, 2, 2, 2, 2) | 5, 4, 2, 2, 2 (63, 2, 2, 1, 1) | 3, 2, 2, 2, 2 (26, 12, 6, 3, 2) |
| Stocks in a group of 2 or more | 16 (70) | 15 (67) | 11 (55) |
| Singletons | 84 (30) | 85 (33) | 89 (45) |
| Threshold used (cap 20 stocks) | 0.50, cap not reached | 0.50, cap not reached | 0.50, cap not reached |
| Pairwise residual correlation, min / p10 / p50 / p90 / max | -0.48 / -0.18 / -0.01 / 0.17 / 0.89 | -0.46 / -0.17 / -0.01 / 0.16 / 0.87 | -0.38 / -0.14 / -0.02 / 0.13 / 0.87 |
| Pairwise raw correlation, same | -0.07 / 0.21 / 0.45 / 0.63 / 0.93 | -0.03 / 0.22 / 0.44 / 0.62 / 0.92 | -0.04 / 0.17 / 0.38 / 0.53 / 0.91 |

Five largest groups (names from `data/kse100_names.json`; a proxy, not a sector claim):
- **2026-12-08:** P1 (5) CHCC, DGKC, FCCL, KOHC, MLCF (Cherat, D.G. Khan, Fauji, Kohat, Maple Leaf Cement); P2 (4) COLG, DCR, NESTLE, POL;
  P3 (3) NCPL, NML, NPL (Nishat Chunian Power, Nishat Mills, Nishat Power); P4 ATRL, CNERGY (Attock Refinery, Cnergyico); P5 OGDC, PPL.
- **2026-10-12:** P1 (5) COLG, DCR, JDWS, NESTLE, UPFL; P2 (4) CHCC, DGKC, FCCL, MLCF; P3 ATRL, CNERGY; P4 NCPL, NPL; P5 OGDC, PPL.
- **2026-06-30:** P1 (3) DGKC, FCCL, MLCF; P2 COLG, DCR; P3 GAL, GHNI (Ghandhara Automobiles, Ghandhara Industries); P4 NCPL, NPL; P5 OGDC, PPL.

Stability across the dates (on the 100 stocks scored at both): 2026-12-08 vs 2026-10-12 adjusted Rand index **0.60** (same-group pairs 21 and 19,
12 in both, Jaccard 0.43); 2026-12-08 vs 2026-06-30 **0.43** (21 and 7 pairs, 6 in both, Jaccard 0.27); 2026-10-12 vs 2026-06-30 0.46 (Jaccard
0.30). B2's raw method gave 0.92 and 0.22. Pairs in all three dates: DGKC-FCCL-MLCF, OGDC-PPL, NCPL-NPL, COLG-DCR. (With so few grouped
pairs, these indices rest on few pairs.)

Sensitivity (information only; nothing was chosen from it): residual clustering with the cap, groups / stocks in groups of 2+ / largest three:

| Threshold | 2026-12-08 | 2026-10-12 | 2026-06-30 |
|---|---|---|---|
| 0.3 | 70 / 44 / 10, 6, 3 | 70 / 45 / 10, 6, 3 | 70 / 45 / 7, 6, 4 |
| 0.4 | 81 / 27 / 8, 6, 3 | 81 / 28 / 7, 6, 3 | 85 / 23 / 6, 4, 3 |
| 0.5 (configured) | 89 / 16 / 5, 4, 3 | 90 / 15 / 5, 4, 2 | 94 / 11 / 3, 2, 2 |
| 0.6 | 94 / 10 / 3, 3, 2 | 95 / 9 / 3, 2, 2 | 98 / 4 / 2, 2, 1 |

**What this says.**
- The market-wide group is gone: the largest group is 3 to 5 stocks, and the cap (20) was never needed on this data (it is a guard).
- What remains is sector-like and repeats across dates: cement makers, the two large exploration companies, two refineries, the Nishat group
  companies. The banks, which formed a 12-stock group in B2's raw clustering at 2026-06-30, do **not** form a group at 0.5 on residuals.
- At 0.5 the proxy now groups only 11 to 16 of 100 stocks, because residual correlations are much lower than raw ones (median about 0;
  90th percentile 0.13 to 0.17). So B3's rule "at most one or two stocks per group" would bind on few stocks: it guards against concentration in
  cement or E&P, not in banks. B3 can also use the per-level pairwise limit that already exists (`max_correlation` 0.6 / 0.7 / 0.8 in
  `app/portfolio/risk.py`).
- P2 at 2026-12-08 (COLG, DCR, NESTLE, POL) and P1 at 2026-10-12 hold the calmest stocks of the universe (all four are in the top 5 Preserve
  scores of section 5). A likely reason, not tested: subtracting the equal-weight mean assumes every stock moves one-for-one with the market, so stocks that
  move less than the market share a leftover negative market component and look correlated with each other.

**Proposals (not implemented; team to choose, from correlation and risk only):**
1. A lower `ADVISOR_CLUSTER_MIN_CORR` for the residual method: at 0.3, 44 to 45 stocks are in groups and the largest is 7 to 10 (under the cap).
   **Adopted 2026-12-09 as a settings change (D46 follow-up): the default is now 0.3. Not re-measured; the row above is the only run at 0.3.**
   The setting can be changed without code. It was left at 0.5 because the prompt kept the method's threshold, and choosing it would need a rule
   fixed in advance, for example a significance level of the residual correlation.
2. Remove the market by regression (each stock's residual after its own beta to the equal-weight market) instead of subtraction. This would
   address the low-volatility group above. It needs a code change.
3. Real sector tags (PSX sector field), which would make the proxy unnecessary.

### 9.3 Not done / limits of this run
- One run, one machine, one data set, in-sample; no model; nothing written to any database; per-stock numbers not kept (only the aggregates in
  the scratch JSON, not committed). Survivorship as before (today's KSE-100 at every date).
- The reference portfolios and the band rule were recomputed by the same script: the numbers match section 3 and the D45 bands exactly. No
  IC this time.
- The duration of the database query was not recorded (see "How it was run").
