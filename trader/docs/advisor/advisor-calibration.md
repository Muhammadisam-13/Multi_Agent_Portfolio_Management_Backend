# Advisor calibration run on real prices (task B2b, 2026-12-09)

A read-only check of the B2 scorecard (`advisor-scorecard.md`) on real PSX prices before B3, to see what the risk bands and the stock filters
do. Script: `backend/scripts/advisor_calibration.py` (documented in its header; tests on synthetic fixtures in
`backend/tests/test_advisor_calibration.py`). Decision: **D45** in `../decisions.md`.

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

**Stock filters (proposed, NOT implemented).** The current filters exclude more than half the universe (up to 100 %), so the proposal is a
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
