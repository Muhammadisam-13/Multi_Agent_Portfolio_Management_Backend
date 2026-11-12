# Signal usefulness and event-study calibration (Prompt 4b, computed 2026-11-12)

**Read this first.** Nothing on this page shows predictive power. It is an in-sample look at about ten years of PSX announcement *titles* for 25 stocks,
typed by keyword rules, with prices that are not adjusted for cash dividends. Many event types were tested at once, so a few intervals that exclude zero are
expected by chance alone. Accuracy claims for the app come only from the testkit (CLAUDE.md rule 10). Expected moves are averages: individual events vary
widely, and many moved the other way.

Store: `data/cache/signals/sig-2026-11-12` (git-ignored), built with
`python -m app.signals.build --name sig-2026-11-12 --tickers-file app/data/universe.json --start 2016-11-11 --end 2026-11-12 --llm`.
Inputs: 9,879 PSX announcements and 97 results-table rows (88 filings) dated 2016-11-11 to 2026-11-12, 30 Dawn headlines, 27 GDELT tone items; raw closes and the
KSE-100 from the price cache. 10,035 scored events (8,917 typed by rules, 26 by the LLM, 1,092 left `other` by default), 9,308 event rows, 9,209 with abnormal
returns (37 windows left out for a jump beyond the price limit, 62 for a missing price).

## Event study by event type (calibration as of 2026-11-12)

Event study as of 2026-11-12 (abnormal return = stock minus KSE-100, %; rule-typed primaries whose 5-day window ended by then; 8185 events). Fewer than 20 cases: not enough history, no expected move.

| Event type / bucket | All events stored | Used (window ended, prices ok) | Event days | 1d mean | 1d 90 % CI | 2d mean | 5d mean | 5d median | 5d 90 % CI | Status |
|---|---|---|---|---|---|---|---|---|---|---|
| board_meeting_notice | 1474 | 1467 | 954 | -0.02 | -0.10 to +0.06 | -0.00 | -0.06 | -0.22 | -0.21 to +0.12 | ok |
| dividend_or_bonus | 1055 | 1040 | 794 | +0.05 | -0.03 to +0.12 | +0.09 | -0.14 | -0.23 | -0.32 to +0.03 | ok |
| dividend_or_bonus:raised | 2 | 2 | 2 | - | - | - | - | - | - | not enough history |
| dividend_or_bonus:same | 5 | 5 | 3 | - | - | - | - | - | - | not enough history |
| governance_problem | 8 | 8 | 8 | - | - | - | - | - | - | not enough history |
| guidance_or_outlook | 58 | 58 | 57 | -0.07 | -0.50 to +0.37 | -0.12 | -0.28 | -0.12 | -1.03 to +0.43 | ok |
| insider_dealing | 1384 | 1368 | 1061 | +0.03 | -0.05 to +0.10 | +0.05 | +0.01 | -0.29 | -0.17 to +0.19 | ok |
| large_contract | 144 | 143 | 123 | -0.04 | -0.23 to +0.14 | +0.19 | +0.08 | -0.37 | -0.39 to +0.58 | ok |
| legal_or_regulatory | 188 | 181 | 174 | -0.03 | -0.24 to +0.17 | +0.10 | +0.28 | +0.05 | -0.19 to +0.77 | ok |
| management_or_auditor_change | 784 | 774 | 655 | -0.08 | -0.18 to +0.02 | -0.07 | -0.12 | -0.27 | -0.37 to +0.12 | ok |
| merger_or_acquisition | 47 | 47 | 44 | +0.45 | -0.07 to +1.02 | +1.17 | +0.97 | +0.80 | -0.12 to +2.18 | ok |
| other | 3088 | 2025 | 1088 | +0.04 | -0.03 to +0.10 | +0.05 | +0.05 | -0.19 | -0.09 to +0.20 | ok |
| results | 998 | 994 | 554 | -0.02 | -0.12 to +0.08 | +0.05 | +0.13 | -0.22 | -0.08 to +0.35 | ok |
| results:beat | 15 | 15 | 6 | - | - | - | - | - | - | not enough history |
| results:inline | 3 | 3 | 2 | - | - | - | - | - | - | not enough history |
| results:miss | 5 | 5 | 5 | - | - | - | - | - | - | not enough history |
| rights_issue | 32 | 32 | 31 | -0.27 | -0.91 to +0.33 | -0.14 | +0.12 | -0.16 | -0.80 to +1.06 | ok |
| rumour_or_opinion | 48 | 48 | 47 | +0.59 | +0.14 to +1.07 | +0.11 | -0.21 | -0.31 | -1.43 to +0.92 | ok |

"All events stored" counts every event row of that key, including LLM-typed and default-typed ones; "Used" is what `calibration(2026-11-12)` takes
(rule-typed primaries whose 5-day window ended by then, with prices). Means are in percent, abnormal to the KSE-100, **before fees**.

What the table says, plainly:
- **Not enough history (fewer than 20 cases, no expected move):** `governance_problem` (8), every outcome bucket (`results:beat` 15, `results:miss` 5,
  `results:inline` 3, `dividend_or_bonus:raised` 2, `dividend_or_bonus:same` 5). Beat / miss exist only for the about six months the PSX results table
  holds, and only where an earlier comparable filing is in that window. `macro_or_policy` and `sector_news` are market-level (MACRO) and have no expected move by design.
- **Every 1-day and 5-day 90 % interval includes zero except `rumour_or_opinion` at 1 day (+0.59 %, +0.14 to +1.07, n = 48, mostly "clarification of news"
  notices).** With 15 types and 3 horizons tested, one such interval is what chance produces; do not read it as an effect.
- The biggest averages, `merger_or_acquisition` (+0.97 % over 5 days, n = 47) and `rights_issue` (-0.27 % at 1 day, n = 32), have wide intervals that include zero.
- `dividend_or_bonus` averages -0.14 % over 5 days: prices are not adjusted for cash dividends, and an ex-dividend date inside the window pulls it down.
- `results` (n = 994) are mostly titles of results announcements with no numbers: their average is about zero, as expected when good and bad results are mixed.
- `other` holds report transmissions, AGMs, briefings, company-name-only titles and similar (2,025 rule-typed); 1,063 more `other` rows are not
  used: mostly unclassified titles such as "Material Information" with no LLM answer (default-typed), plus a few LLM-typed or without prices.

How many events each type has over the whole history (calibration as of 2026-11-12, used / stored): board meetings 1,467 / 1,474, insider dealing 1,368 / 1,384,
dividends 1,040 / 1,055, results 994 / 998, management 774 / 784, legal 181 / 188, contracts and discoveries 143 / 144, guidance 58, rumour 48, M&A 47, rights 32,
governance 8. The guard in practice: calibration as of 2020-06-30 uses 2,451 events, and `guidance_or_outlook` (11), `merger_or_acquisition` (18) and
`rumour_or_opinion` (9) were then still "not enough history".

## Information coefficients

### Event level, per event type (rule-typed events)

| Signal | Horizon (days) | n events | n event days | IC (Spearman) | 90 % interval | Note |
|---|---|---|---|---|---|---|
| board_meeting_notice | 1 | 1467 | 954 | +0.005 | -0.040 to +0.048 |  |
| board_meeting_notice | 5 | 1467 | 954 | +0.006 | -0.034 to +0.048 |  |
| dividend_or_bonus | 1 | 1040 | 794 | +0.046 | -0.003 to +0.096 |  |
| dividend_or_bonus | 5 | 1040 | 794 | +0.032 | -0.018 to +0.085 |  |
| governance_problem | 1 | 8 | 8 | -0.252 | -0.784 to +0.513 | too small to trust |
| governance_problem | 5 | 8 | 8 | -0.378 | -0.861 to +0.258 | too small to trust |
| guidance_or_outlook | 1 | 58 | 57 | -0.266 | -0.445 to -0.061 | small: treat as a hint, not evidence |
| guidance_or_outlook | 5 | 58 | 57 | +0.001 | -0.294 to +0.312 | small: treat as a hint, not evidence |
| insider_dealing | 1 | 1368 | 1061 | - | - | the signal has fewer than two distinct values (no ranking to test) |
| insider_dealing | 5 | 1368 | 1061 | - | - | the signal has fewer than two distinct values (no ranking to test) |
| large_contract | 1 | 143 | 123 | +0.005 | -0.134 to +0.141 | small: treat as a hint, not evidence |
| large_contract | 5 | 143 | 123 | -0.031 | -0.172 to +0.111 | small: treat as a hint, not evidence |
| legal_or_regulatory | 1 | 181 | 174 | +0.086 | -0.032 to +0.196 | small: treat as a hint, not evidence |
| legal_or_regulatory | 5 | 181 | 174 | +0.073 | -0.037 to +0.181 | small: treat as a hint, not evidence |
| management_or_auditor_change | 1 | 774 | 655 | - | - | the signal has fewer than two distinct values (no ranking to test) |
| management_or_auditor_change | 5 | 774 | 655 | - | - | the signal has fewer than two distinct values (no ranking to test) |
| merger_or_acquisition | 1 | 47 | 44 | -0.101 | -0.327 to +0.136 | too small to trust |
| merger_or_acquisition | 5 | 47 | 44 | -0.210 | -0.370 to -0.066 | too small to trust |
| other | 1 | 2025 | 1088 | -0.016 | -0.051 to +0.021 |  |
| other | 5 | 2025 | 1088 | -0.027 | -0.064 to +0.012 |  |
| results | 1 | 994 | 554 | -0.033 | -0.070 to +0.006 |  |
| results | 5 | 994 | 554 | +0.015 | -0.036 to +0.066 |  |
| rights_issue | 1 | 32 | 31 | +0.224 | +0.107 to +0.394 | too small to trust |
| rights_issue | 5 | 32 | 31 | +0.266 | +0.088 to +0.436 | too small to trust |
| rumour_or_opinion | 1 | 48 | 47 | +0.121 | -0.082 to +0.305 | too small to trust |
| rumour_or_opinion | 5 | 48 | 47 | +0.165 | -0.037 to +0.330 | too small to trust |

### Daily tradable score (all event types together)

| Signal | Horizon (days) | n events | n event days | IC (Spearman) | 90 % interval | Note |
|---|---|---|---|---|---|---|
| daily qualitative score | 1 | 32277 | 2469 | -0.006 | -0.015 to +0.003 |  |
| daily qualitative score | 5 | 32277 | 2469 | -0.017 | -0.026 to -0.009 |  |

Reading the IC tables:
- **`insider_dealing` and `management_or_auditor_change` have no IC:** their titles carry no sentiment words and no numbers, so every event has the same signal (0).
  The rule types say *what* happened, not whether it is good; only the calibration (average move of the type) is informative for them.
- Event-level ICs are all within about +-0.05 for the large types, with intervals including zero. `guidance_or_outlook` at 1 day (-0.27, n = 58), `rights_issue`
  (+0.22 / +0.27, n = 32) and `merger_or_acquisition` at 5 days (-0.21, n = 47) have intervals that exclude zero, on small samples among 26 tests: **too small to trust**.
- The daily score's 5-day IC is -0.017 with an interval of -0.026 to -0.009 over 32,277 ticker-days. Neighbouring days' 5-day windows overlap and one stock's
  score persists for weeks, so the points are far from independent and that interval is too narrow. It is a tiny, negative, in-sample number: no evidence the
  score helps; if anything it says the title-based score does not predict 5-day moves.
- News and GDELT have about one day of history (all collected 2026-11-12): **no IC can be computed for news yet.** The daily collection
  (`python -m app.data.qual.collect_daily --live`) has to run for months before it can.

## LLM use in this build

Groq `openai/gpt-oss-120b`, temperature 0.2, rubric `rubric-v1-2026-11-12`: 44 items sent (30 Dawn headlines and 14 unclassified PSX announcements of the last
45 days), **8 calls, 21,882 tokens** (first build: 6 calls, 7,335 prompt + 9,013 completion tokens; second build after the quote fix: 2 calls, 2,325 + 3,209;
third build: 0 calls, all from the per-item cache). 42 of 44 scored; 1 answer rejected because its shortened quote did not match the headline, 1 item got no answer.
In the first build 10 answers were rejected because the model shortened quotes with "..."; such a quote is now accepted only if every fragment occurs in the
headline in order.
