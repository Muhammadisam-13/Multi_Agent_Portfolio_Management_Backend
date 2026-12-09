# Advisor scorecard, goals and risk bands (advisor build plan B2, 2026-12-09)

Code only, no model calls, no API route yet (B3 to B5 use it). Built on B1 (`app/advisor/data.py`, `docs/advisor/advisor-data-map.md`).
Checked with synthetic price fixtures only: **no run on `demo-v5` or the central database** (B2 was a no-network prompt). Every value marked
**team to confirm** is a starting value chosen in this prompt, stored as a setting, and never tuned on test outcomes.

## 1. Files

| File | What |
|---|---|
| `backend/app/advisor/scorecard.py` | metrics per (ticker, as_of), percentiles, family and overall scores, `ScoreBook`, `<T>-SCORE-<as_of>` items, `scorecard()` and `rank()` views |
| `backend/app/advisor/sector_proxy.py` | correlation groups (a proxy for sectors) |
| `backend/app/advisor/goals.py` | goals, families, `not_scored` reasons, `goal_weights()`, `goal_filter()` |
| `backend/app/advisor/riskband.py` | `to_risk_level()` (app names to backend names), risk bands, `band_label()`, `limits_for_level()` (reuses `app/portfolio/risk.py`) |
| `backend/app/advisor/data.py` | B1, plus `AdvisorData.scorebook(as_of)` (cached in memory per as_of) |
| `backend/scripts/advisor_ic.py` | information-coefficient script, not part of the app (section 8) |
| `backend/app/core/config.py`, `backend/.env.example` | the `ADVISOR_*` settings (section 9) |

## 2. Three layers, so risk level and goal changes are cheap

1. `compute_metrics(frame, ticker, as_of, settings)`: one stock's raw metrics. Rows dated after as_of are dropped first.
2. `build_scorebook(frames, as_of, settings, price_source)`: the scoring universe (B1's rule, at least `SCORING_MIN_DAYS` = 250 trading days to
   as_of), every metric's percentile within it, family scores, the sector proxy and the evidence items. **Computed once per as_of, with no
   risk level or goal.**
3. `scorecard(book, ticker, risk_level, goal)` and `rank(book, risk_level, goal)`: weight, filter and label only. A test replaces the metric,
   percentile, family and proxy functions with counters after the book is built and calls both views for all 3 levels x 5 goals: zero calls.

Every user-facing function (`scorecard`, `rank`, `goal_weights`, `goal_filter`, `band_for`, `band_label`, `limits_for_level`) takes the risk
level and the goal. The book builders take neither on purpose (they are shared by every user and question). The scoring modules import no
debate, faithfulness, model or evidence-store code (a test reads their sources).

## 3. Metrics (prices only, nothing after as_of)

**Clean return series.** Prices are the closes PSX printed. Bonus or split breaks are found with the repo's rules (`app/data/quant/corporate_actions.py`, D27)
on the repo's dated price-limit schedule (`PRICE_LIMIT_SCHEDULE`, `app/data/quant/limits.py`, D28). A break that one clean ratio explains counts
only its residual move, and earlier volume is multiplied by the factor. A break no ratio explains is left out: its day is not a return (NaN for
volatility, VaR and limit days; "no move" for drawdowns and returns). Both kinds are flagged. Only the last 751 rows (750 returns, 3 years) are read.

Windows are in trading days: 1 year = 250, 1 month = 21, annualisation x sqrt(250). A window needs N returns (N + 1 prices); with fewer, the metric
is **missing, never zero**.

| Metric | Family | Better | Definition |
|---|---|---|---|
| `vol_20`, `vol_60`, `vol_250` | risk | lower | sample std (ddof 1) of the last N daily returns x sqrt(250), % a year |
| `downside_dev_250` | risk | lower | sqrt(mean(min(r, 0)^2)) over the last 250 returns x sqrt(250), % a year |
| `max_drawdown_1y`, `max_drawdown_3y` | risk | lower | largest fall from a running peak of the growth index over the last 250 / 750 returns, % |
| `var_95`, `cvar_95` | risk | lower | one-day historical: -5th percentile of the last 250 returns (numpy linear interpolation), and -mean of the returns at or below it, % a day |
| `median_value_20` | liquidity | higher | median of printed close x printed volume over the last 20 rows, PKR |
| `low_volume_share` | liquidity | lower | share of the last 250 rows whose volume (in today's share units) is 0 or below `ADVISOR_LOW_VOLUME_FRACTION` (0.2) x their median, % |
| `limit_days_250` | liquidity | lower | days among the last 250 returns with abs(move) >= `PRICE_LIMIT_NEAR_FRACTION` (0.9) x that day's limit |
| `days_since_last_trade` | liquidity | lower | calendar days from the last row with volume > 0 to as_of |
| `ret_1m`, `ret_3m`, `ret_6m`, `ret_12m` | trend | higher | growth index now / 21, 63, 126, 250 rows ago - 1, % |
| `mom_12_1` | trend | higher | growth index 21 rows ago / 250 rows ago - 1, % |
| `px_vs_sma50`, `px_vs_sma200` | trend | higher | growth index now / its mean over the last 50 / 200 rows - 1, % |

The plan v1 mentioned a 5-day VaR; the B2 prompt asked for daily returns, so it is one-day. "Order size vs daily value" is a portfolio-fit
metric (it depends on the order) and is left to B3.

**Data-quality flags** (`{"code", "detail"}`, each detail with its dates): `history_short` (under 751 rows; lists the metrics not computed),
`stale_price` (last price more than `ADVISOR_STALE_DAYS` = 5 calendar days before as_of), `gaps` (consecutive rows more than `ADVISOR_GAP_DAYS` = 10
calendar days apart in the last year), `halts` (rows with zero volume in the last 250), `corporate_action_breaks` (every break in the window with
the repo's label: adjusted by an inferred factor, or left out), `no_prices`.

## 4. From metrics to scores

- **Percentile** of each metric within the scoring universe at that as_of, oriented so 100 = best for the investor:
  100 x (values worse + half of the other equal values) / (n - 1); a single value gets 50; a missing value gets no percentile.
- **Family score** = mean of the stock's metric percentiles in the family. A family with no computable metric is missing for that stock
  (reason: history too short).
- **Overall fit score** (0 to 100) = the goal's weights over the families the stock HAS, renormalised to sum to 1. If the goal weights none of
  them, the score is None (not 0). It is a **fit score, not a return forecast** (said in every item).
- **Not scored** (always listed, with the goal's weight and the reason): beta (no KSE-100 series in the database), income (no dividend record),
  quality (results table about 6 months), value (no book value or shares outstanding), sector (no tags; a proxy is shown), shariah (no KMI list).

## 5. Goals (setting `ADVISOR_GOAL_WEIGHTS`, team to confirm)

| Goal | Configured weights (plan v1 section 2, v2) | Used today (renormalised over risk, liquidity, trend) | Filter |
|---|---|---|---|
| preserve | risk 40, liquidity 20, quality 20, income 20 | risk 0.667, liquidity 0.333 | keeps the lowest third / half / two thirds of the scoring universe by `max_drawdown_1y` (D46) |
| income | income 40, quality 25, risk 20, liquidity 15 | risk 0.571, liquidity 0.429 | needs a dividend record: **skipped** (no data), said in `skipped_filters` |
| growth | trend 30, quality 30, value 15, risk 15, liquidity 10 | trend 0.545, risk 0.273, liquidity 0.182 | none |
| stability | risk 50, liquidity 25, trend 25 | as configured | keeps the lowest third / half / two thirds of the scoring universe by `vol_250` (D46) |
| balanced | equal (1 each) over risk, liquidity, trend, income, quality, value | 1/3 each | none |

"Balanced: equal weights" in the plan named no family list; the six families above were chosen (team to confirm). A filter whose metric is
missing excludes the stock with "cannot be checked". `rank()` puts stocks that pass first, then by overall score, then by ticker.

**Filter rule (task B2c, D46; until then the filters compared one stock with the portfolio band, which excluded 89 to 100 % of the KSE-100).**
The shares kept are the setting `ADVISOR_FILTER_KEEP_SHARE` (conservative 1/3, moderate 1/2, aggressive 2/3 for both goals; team to confirm). A
stock passes when its percentile on the metric within the scored stocks at as_of (100 = lowest; the formula of section 4, ties count half) is at
least 100 x (1 - share): of 100 distinct values, 34 / 50 / 67 pass. The universe's sorted values are built once per as_of
(`ScoreBook.filter_universe`), so a goal or level change still recomputes nothing. The reason names the percentile, the universe size, the share
and the cut-off value at that share's quantile. Measured on real prices: `advisor-calibration.md` section 9.

## 6. Risk levels and bands (setting `ADVISOR_RISK_BANDS`, team to confirm)

`to_risk_level`: Conservative -> conservative, Balanced -> moderate, Growth -> aggressive (backend names pass through). The per-level limits
(max weight, stocks, cash reserve, minimum liquidity ...) stay in `app/portfolio/risk.py`; `limits_for_level` returns them.

Bands are for a **portfolio**: annual volatility and worst drawdown over the last year, %. **Update 2026-12-09 (D45): the defaults were
recalibrated on real prices to conservative 12-17.5 / 8-17.5, moderate 17.5-23.5 / 17.5-27.5, aggressive 23.5-29 / 27.5-37.5
(`advisor-calibration.md`); the table below is B2's original starting values.**

| Level | Volatility band | Worst-drawdown band | Stability cap (`ADVISOR_STABILITY_BAND_POINT` 0.5) |
|---|---|---|---|
| conservative | 8 to 16 | 8 to 20 | 12 |
| moderate | 12 to 22 | 15 to 30 | 17 |
| aggressive | 18 to 32 | 25 to 45 | 25 |

`band_label(volatility, drawdown, risk_level, goal)`: **above** if volatility is above the upper edge or the drawdown is above its upper edge
(either is enough); **below** if both are below their lower edges; otherwise **fits**. Edges count as inside. For the goal stability the
upper volatility edge is the stability cap.

**Caveat, resolved by D46 (task B2c): the stock filters no longer use the bands (section 5).** The text below is kept as the B2 record. (Measured
2026-12-09 in `advisor-calibration.md`: Stability excluded 89 to 100 % of the KSE-100 at every level.) The stability and preserve filters compared a
single stock's own volatility or drawdown with a portfolio band, as the plan says. One stock usually swings more than a diversified portfolio, so on real PSX data these filters may
exclude many stocks, especially at conservative. Not measured (no real data in B2); measure on `demo-v5` before relying on them.

## 7. Sector proxy (`sector_proxy.py`; changed in task B2c, D46)

Clean daily returns over each stock's last 250 return days up to as_of. **Market move removed (D46):** each day the equal-weight mean return of the
scored stocks that have a return that day is subtracted from every stock's return (the mean includes the stock itself; meant for a broad
universe). Pairwise Pearson correlation of these residuals on common days; fewer than `ADVISOR_CLUSTER_MIN_OVERLAP` (120) common days, or a
constant series, counts as 0. Average-linkage agglomerative clustering merges the two groups with the highest average correlation while it is >=
`ADVISOR_CLUSTER_MIN_CORR` (0.3 since the D46 follow-up of 2026-12-09, 0.5 before; team to confirm). Ties are broken by the groups' first ticker, so it is fully deterministic. The plan said
"seeded", but this method has no random start, so no seed is needed.

**Size cap (D46):** no group may hold more than `ADVISOR_CLUSTER_MAX_SHARE` (0.2) of the scored stocks (floor of share x n, at least 1). If one
would, the threshold is raised to min_corr + k x `ADVISOR_CLUSTER_CAP_STEP` (0.01), k = 1, 2 ..., until none does. The merge order does not
depend on the threshold, so it is computed once and each threshold is a prefix of it (a test checks this equals re-clustering at that threshold).
The threshold used is `SectorProxy.used_corr` and `sector_proxy_threshold` in each scorecard item. Above the highest merge average nothing merges,
so the loop always ends.

Labels P1, P2 ... by size, then by first ticker. Every label shown reads "Pn (proxy: a correlation group from 1-year daily returns with the
market's move removed, not a sector)". Returns dated after as_of are refused (AssertionError); a test changes every price after as_of and gets the
same groups. Before D46 the proxy used raw returns with no cap and put 62 of 100 stocks in one group at 2026-12-08; on residuals the largest group
is 3 to 5 stocks and only 11 to 16 of 100 are grouped at 0.5 (`advisor-calibration.md` section 9.2, with proposals).

## 8. Scorecard items and where they are kept

One `EvidenceItem` per scored stock: id `<TICKER>-SCORE-<as_of>` (for example `OGDC-SCORE-2026-12-08`), `kind` `indicator` (computed from
prices, so B1's evidence depth ignores it), `date` = as_of, `source` = `computed from <price source>` (`computed from evidence.prices to
2026-12-08` in database mode, the snapshot name in file mode). `values` holds every raw metric, every percentile (`pct_*`), the family scores
(`family_*`) and the overall score for each of the five goals (`score_*`), so a code check can verify any number an explanation quotes. The
text states the as_of date, the source, the last price and its date, every metric with its window, the scores, the not-scored families, the
proxy group and the flags. `details` repeats the date, price source, flags and proxy.

**Where:** in memory only, in `ScoreBook.items`, and `AdvisorData.scorebook(as_of)` keeps one book per as_of for the life of that
`AdvisorData` object. Nothing is written to the trader's SQLite, the debate evidence store or the central database. B3 decides whether the
explanation check reads them from the book (simplest) or whether they are persisted.

## 9. Settings added (all starting values, team to confirm)

`ADVISOR_GOAL_WEIGHTS` and `ADVISOR_RISK_BANDS` (JSON; defaults in `config.py`, validated: exactly the five goals and three levels, known families,
weights >= 0, at least one scored family per goal, low <= high), `ADVISOR_FILTER_KEEP_SHARE` (JSON, D46: stability and preserve x three levels,
0 < share <= 1, non-decreasing with risk), `ADVISOR_STABILITY_BAND_POINT` 0.5 (now only narrows the portfolio band of a stability question),
`ADVISOR_CLUSTER_MAX_SHARE` 0.2 and `ADVISOR_CLUSTER_CAP_STEP` 0.01 (D46), `ADVISOR_CLUSTER_MIN_CORR` 0.3 (D46 follow-up; was 0.5),
`ADVISOR_CLUSTER_MIN_OVERLAP` 120, `ADVISOR_LOW_VOLUME_FRACTION` 0.2, `ADVISOR_STALE_DAYS` 5, `ADVISOR_GAP_DAYS` 10.
Also chosen in code: 1 year = 250 trading days, 1 month = 21, annualisation sqrt(250), VaR/CVaR one-day at 95 %.

## 10. Measured

- **100-stock scorebook (synthetic, dev laptop, 2026-12-09):** build plus `rank` for all five goals, 5 runs: **0.34 s** median with 800 days per
  stock, **0.42 s** with 2,479 days (the length of the 10-year history in `evidence.prices`). 500 re-ranks (other goal or level, same book): 0.30 s.
  The test asserts under 5 s. Not measured on `demo-v5` (no database in B2; B1 measured the price read itself: 8.6 s first, 1.1 s from memory).
- **IC script on a synthetic fixture only** (`python scripts/advisor_ic.py --synthetic 30 --days 900`, goal balanced): 29 months, n = 30 stocks
  each, mean IC 0.0048, sd 0.1955, t 0.13. The fixture is random prices, so an IC near 0 is the expected result: this only shows the script
  runs. **No IC on real data exists**; the B2 prompt forbids running it on the live database. Next: run it on an export of `evidence.prices` (CSV
  folder, `--csv-dir`) when the team agrees, and report it as it comes out, with n.

- **On real prices (2026-12-09, task B2b):** see `advisor-calibration.md`: 100 stocks scored at each of 3 dates, scorebook 0.45 s, the
  filters' effect, reference portfolios, proxy groups and the IC on `evidence.prices` (one read-only query).

## 11. Tests (fixtures only)

`tests/test_advisor_scorecard.py` (23): each metric against a hand computation in plain Python, a matched split (residual only), an unexplained
break (left out), stale price and gap flags, too-short history (missing, never zero), percentiles by hand, family means, renormalisation,
not_scored reasons, a stock missing a family, determinism (also with input order reversed), as_of slicing (every price after as_of changed:
identical book), item id, date, source and numbers, no recomputation on goal or level change, one book per as_of, Preserve ranks a calm
stock above a volatile one of equal traded value, goal filters, the 100-stock time, no debate or model imports.
`tests/test_advisor_goals_bands.py` (16): name mapping, limits from `risk.py`, band labels (6 cases), stability cap, band order, invalid inputs,
settings override and validation, the plan's weights, renormalised weights, the filters.
`tests/test_advisor_sector_proxy.py` (12): two correlated blocks plus a loner, determinism, threshold, overlap, returns after as_of refused, no
future leakage through the scorebook; B2c: a strong market factor plus two real clusters splits into those two (raw returns give one group of 30),
the daily mean subtraction by hand, the cap raises the threshold to the first step that meets it (equal to re-clustering there), the cap ends in
singletons when it must, determinism under three input orders, the scorebook records the threshold.
`tests/test_advisor_filters.py` (13, B2c): each level on universes of 30, 31 and 100 (10/15/20, 11/16/21, 34/50/67 pass), each goal, a debatable
subset counted within the whole universe (and on a scorebook), the filter percentile equals the scorebook's, ties, the cut-off and reason, the
setting and its validation, no dependence on the portfolio bands. `tests/test_advisor_ic.py` (5): month ends, Spearman by hand, IC on a fixture (n per month, as_of cut), the CLI.

## 12. Left out of B2

- No route, no explanation, no portfolio construction (B3 to B5). Beta, income, quality, value, Shariah and real sectors (no data).
- No run on `demo-v5` or the central database: the metrics, the filters' effect, the proxy groups and the IC on real prices are unmeasured.
- Scorecard items are not persisted (section 8). Survivorship: the scoring universe in database mode is today's KSE-100 (B1).
