# Qualitative quantization (Prompt 4b: final method)

Qualitative information (PSX announcements and results, news headlines, GDELT tone) is turned into numbers **before** any agent sees
it. Agents receive **signal cards** (`kind="qual_score"`) and cite their ids. **Public information only:** nothing here seeks, uses
or claims private inside information. Decisions and every assumption: D30 in `docs/decisions.md`. Results of the calibration and the
usefulness check: `docs/signal-usefulness.md`.

```
 data/cache/qual (every cached copy)  --app.data.qual.history-->  EvidenceItems (announcement, filing, news, tone)
        |  classify (rules, then LLM only for recent unclassified items and news)
        |  scorers: rules-from-numbers | lexicon (| Loughran-McDonald, off) | LLM rubric (| FinBERT, off)
        |  combine -> direction, magnitude, disagreement;  context -> relevance, credibility, novelty, uncertainty, effective day
        v
 ScoredEvent (as_of independent)  +  EventReturn (abnormal returns, window end)   -> data/cache/signals/<name>/   (app.signals.build)
        |
        |  read for an as_of:  calibration(as_of)  (only events whose window ended by as_of)  + decay(as_of) + sources dated <= as_of
        v
 SignalCard  QS-PSX-<TICKER>-<YYYYMMDD>-<n>   ->  /tickers/{t}/signals, /tickers/{t}/signal-summary, /signals/calibration
```

## 1. Event types and the deterministic classifier

Fixed list (`app/data/qual/scoring/events.py`): `results`, `dividend_or_bonus`, `rights_issue`, `guidance_or_outlook`,
`management_or_auditor_change`, `board_meeting_notice`, `insider_dealing`, `legal_or_regulatory`, `merger_or_acquisition`,
`governance_problem`, `large_contract` (includes new hydrocarbon discoveries), `macro_or_policy`, `sector_news`, `rumour_or_opinion`, `other`.
This list replaces the provisional one of the skeleton (beat and miss are now *outcomes* of `results`, computed from numbers).

- **Rules first, title first.** Ordered regular expressions on the title; the first match wins and its id is stored (`rule`). Old PSX rows
  have no category, so title rules treat history and live items alike. PSX's tab ("Financial Results", "Board Meetings") is a fallback only
  (`rule="category:<tab>"`). A results-table row is always `results` (`kind_filing`); a title that is only the company's name is `other`
  (`title_is_company_name`). Report transmissions ("Transmission of Quarterly Report ...") are `other`, not a new results event.
- **News** has its own rules (`news_macro_policy`, `news_sector`, `news_rumour`); every headline also goes to the LLM rubric for direction.
- **Unclassified** (`rule="unmatched"`, e.g. "Material Information"): the LLM may type it (`classified_by="llm"`); without an LLM answer it
  is `other` with `classified_by="default"`. Only items dated within `QUAL_LLM_RECENT_DAYS` (45) of the build end are sent: the 10-year
  backfill is too large for the free budget, and a model judging 2016-2025 items may know what happened next (look-ahead through the
  model's memory: Glasserman and Lin 2023; Gao, Jiang and Yan 2025). So **history is typed by rules only**. An answer once cached is read
  for that item by every later build (with or without `--llm`), so an item keeps its type, card id and calibration when the build date moves;
  the 45-day window limits only what is *sent*. Events carry a plain `llm_not_scored` flag; why (budget, history, invalid answer ...) is in the manifest.
- **PSX status tags** ("REVOKED", "REVISED": 162 and 27 cached rows) sit inside the title cell but are added by PSX after posting. The parser takes
  them out of the title, so they never reach scored text, quotes or cards (they are kept apart in `details["psx_tags_seen_at_fetch_not_at_posting"]`).

## 2. Scorers (each returns direction in -1..+1 and magnitude 1..3, or abstains)

**a. Rules from numbers** (`numbers.py`), for the PSX results table:
- PSX periods are cumulative within the fiscal year (IQ 3, HYR 6, IIIQ 9, YR 12 months; checked on the cached table). Two comparisons,
  each only against filings dated **before** this one, same basis (consolidated with consolidated; unconsolidated and "unspecified" together):
  year-ago (same period one year earlier; preferred, rarely available because the table holds about six months) and run-rate (this quarter
  alone against the average quarter of the previous cumulative figure, or the previous full year / 4 for a new year's IQ).
- EPS only (profit after tax has different units in different rows of the PSX table). No comparison across an inferred split or bonus.
- Change c -> direction: c >= +10 % -> +1, +3..10 % -> +0.5, within +-3 % -> 0, -3..-10 % -> -0.5, <= -10 % -> -1; magnitude: |c| < 10 % -> 1,
  < 30 % -> 2, else 3. Outcome `beat` / `inline` / `miss` is **against the company's own earlier figures, not analysts' expectations** (no free
  consensus source). No comparable filing: the scorer abstains (None, not 0).
- Payouts: cash per share = payout % x an **assumed** Rs 10 face value; yield = that / the last close **strictly before** the announcement day
  (magnitude: < 1 % -> 1, < 3 % -> 2, else 3); direction from the change against the previous payout of the same stage (final with final, interim
  with interim): >= +10 % raised (+1), within +-10 % same (0), <= -10 % cut (-1); no earlier payout: no direction. Bonus shares: magnitude from the
  percentage (<= 10 -> 1, <= 25 -> 2, else 3), no direction. The payout ratio (cash per share / the filing's EPS) is stored as a number.
  A results filing with a payout gives two events: `results` and `dividend_or_bonus`.

**b. Lexicon** (`lexicon.py`, written for this project, short so every word can be checked):
- positive phrases: interim / final / cash dividend, bonus shares, bonus issue, record high, all-time high, upper circuit, profit(s) up, earnings up,
  higher profit, net inflow, rate cut, cuts policy rate, new / gas / oil discovery; positive words: profit, growth, record, surge, rise, gain, jump,
  higher, increase, improve, strong, beat, boost, rally, bullish, upgrade, expansion, discovery, award, win, recovery, rebound, surplus, inflow,
  outperform, robust, upbeat, optimism, eases, approval (and inflections);
- negative phrases: lower circuit, circuit breaker, profit(s) down, earnings down, lower profit, net outflow, rate hike, raises policy rate, sell-off,
  trading halt, loss per share, circular debt; negative words: loss, decline, fall, drop, lower, decrease, weak, miss, cut, plunge, slump, bearish,
  downgrade, default, deficit, outflow, shortage, crisis, slowdown, pressure, halt, suspended, shutdown, strike, penalty, fine, ban, curb,
  devaluation, slide, tumble, worst, concern, fear, crash, underperform, pessimism;
- **neutral PSX phrases** (removed before scoring): book closure, closed / close period, board meeting, general meeting, corporate briefing;
- hedging: may, might, could, uncertain, likely, expected, possible, reportedly, considering, proposed, plans, mulls, tentative, volatile, unclear,
  risk, speculation, rumour, sources, unconfirmed, if; litigation: court, lawsuit, litigation, petition, tribunal, appeal, verdict, judgment,
  injunction, arbitration, contempt, prosecution, show-cause, stay.
- direction = (pos - neg) / (pos + neg); a sentiment word within two tokens after not / no / never / without counts the other way; no
  sentiment word: abstain. magnitude = hits, capped at 3. uncertainty = min(1, 0.3 x hedges).
- **Loughran-McDonald** (Loughran and McDonald 2011) behind `QUAL_LM_PATH` (off): the user's own downloaded CSV, never copied here. Its page
  (sraf.nd.edu, read 2026-11-12): "free for use in academic research. For commercial licenses, please contact us". Only positive years
  count (a negative year marks a removed word).

**c. LLM rubric** (`llm_rubric.py`, through `app/llm`, Groq `openai/gpt-oss-120b` in this build): one fixed prompt (`rubric-v1-2026-11-12`)
asking for event type, direction, magnitude, relevance to the named ticker, uncertainty, a quote and a one-sentence reason; strict JSON schema;
temperature 0.2; batches of 8; **per-item cache** (`data/cache/qual_scores/llm/`); hard per-run budget (`QUAL_LLM_MAX_CALLS` 10,
`QUAL_LLM_MAX_TOKENS` 40,000) checked **before** each call with the token limiter's estimate; the quote must occur in the text sent or the answer
is rejected; quota or availability errors stop the run. The model sees the stored headline and at most 200 characters, nothing else.
**FinBERT** is optional and off (`QUAL_FINBERT`): the `TextScorer` interface is open; turning it on without an implementation fails loudly.

**Combination.** direction = weighted mean of the scorers that answered (rules 1.0, LLM 0.8, FinBERT 0.6, lexicon 0.5, LM 0.5);
`disagreement` = (max - min) / 2 of the answering directions (0 with fewer than two; >= 0.5 flags `scorers_disagree`); magnitude from the first
answering scorer in the order rules, LLM, FinBERT, lexicon, LM, else a per-type default. Disagreement lowers the weight (below).

## 3. Context fields

| Field | Rule |
|---|---|
| `effective_day` | first PSX close at which the item could have been traded on: published before `QUAL_CLOSE_CUTOFF_PKT` (13:00 Pakistan time) on a trading day -> that day; otherwise, or with no known time -> the next trading day |
| `relevance` | own PSX filing or announcement 1.0; news linked by the ticker in capitals 0.9, by name or alias 0.8; averaged with the LLM's relevance when there is one; MACRO items: the LLM's relevance (to Pakistani stocks), else 0.5 |
| `credibility` | psx_results 1.0, psx_announcements 0.9, dawn_business (major newspaper) 0.7, gdelt_tone 0.5, social 0.2 (`QUAL_CREDIBILITY`) |
| `novelty` | news: an earlier headline of the same ticker and type with title overlap >= 0.8 within 10 days -> 0 (counts once), >= 0.5 within 5 days -> 0.5 (titles of at least 3 tokens). Results: the table row, its consolidated twin and PSX's "Financial Results" announcement within one day are **one** event: the primary is dated on the group's first day (the standalone filing if it is on that day), the others get 0. A later member never lowers an earlier one's novelty (that would be look-ahead). PSX notices are otherwise new: each has its own document, and identical generic titles are different notices. Repeated postings were already merged in 4a (`dedupe.py`) |
| `uncertainty` | max(lexicon hedging, LLM uncertainty) |
| `decay` | `exp(-ln 2 x age_days / half_life(event_type))`, age from the item date to as_of. Half-lives (calendar days, assumptions): results 10, dividend_or_bonus 10, rights_issue 15, guidance 15, management 10, board meeting 3, insider dealing 5, legal 15, M&A 20, governance 20, contract 10, macro 5, sector 5, rumour 2, other 5 |
| `weight` | relevance x credibility x novelty x (1 - 0.5 x disagreement) x decay |

## 4. Event study and calibration(as_of)

- **Data:** PSX announcements back-filled for the 25 tickers (calendar-year windows from 2012, see `docs/data-sources.md`), the results table
  (about six months), raw daily closes and the KSE-100 from the price cache (from 2016-11-11; older events have no prices).
- **Abnormal return** over k = 1, 2, 5 PSX trading days: `(close[t0+k]/close[t0] - 1) - (KSE100[t0+k]/KSE100[t0] - 1)` in %, t0 = effective day.
  A window with a one-day move beyond the price limit + 1 point (split, bonus or large ex-dividend drop) or a missing price is left out.
  Dividend windows can still cross an ex-dividend date smaller than the limit (prices are not adjusted for cash dividends), which biases dividend
  events downwards.
- **Events:** one per (ticker, effective day, type, outcome bucket); repeats (novelty 0) and MACRO items are not events.
- **Look-ahead guard:** `calibration(as_of)` uses only events whose whole 5-day window ended on or before as_of, only rule-typed events, never
  MACRO. Each event's return uses only prices inside its own window, so calibration is a filter plus aggregation; a test appends later events and
  rewrites every later price and checks the result is identical (`tests/test_signals_event_study.py`), and another reads cards for a past date
  from two stores, one with later events (`tests/test_signals_cards.py`, `tests/test_signals_leaks.py`). On the real data, stores built to 2026-10-28 and to
  2020-06-30 gave the same cards (ids included), summaries and calibration as the full store (`docs/signal-usefulness.md`). LLM-typed cards use the rule-typed calibration of their type.
- **Statistics:** n, number of event days, mean, median, share above zero, 90 % bootstrap interval of the mean resampling **event days** (several
  companies often report the same day), seeded. Fewer than 20 cases (`SIGNALS_MIN_CASES`): "not enough history", no expected move.

## 5. Signal card (what agents see)

`SignalCard` (`app/signals/cards.py`): id `QS-PSX-<TICKER>-<YYYYMMDD>-<n>` (stable: an append-only map), ticker, date, effective_day, event_type,
rule, classified_by, outcome, summary (our own words, one line), quote (at most 200 characters of the stored text, only for sources whose
registry entry allows it: PSX and Dawn, under the same open terms decision as D29; GDELT none), direction, magnitude, relevance, credibility,
novelty, uncertainty, disagreement, decay, weight, scores per scorer (None = abstained) with their details, `expected_move_pct` for 1d / 2d / 5d
(mean, median, 90 % interval, n_cases) from `calibration(as_of)` or null, `calibration_key`, `calibration_status`, `calibration_as_of`, sources
(name, url, published, fetched; only reports dated <= as_of), source_item_id, linked_to, flags. `card_to_item` gives the `EvidenceItem` (kind
`qual_score`, `value` = expected 1-day move, all numbers in `values` (D25), `sentiment` = direction) that an `EvidenceBundle` accepts.

## 6. Daily per-stock summary

`qual_score` = sum over the ticker's own cards in the last 90 days of direction x magnitude x weight (weight includes decay and the
disagreement factor); `attention_count` = own items whose effective day is as_of, `attention_z` against the previous 60 trading days (null with
fewer than 20 or no variation), `attention_flag` above 2; `disagreement` (weighted mean), `direction_spread` of the day's cards; GDELT tone for
"Pakistan economy" (newest item <= as_of); MACRO cards reported apart (`market_cards`, `market_score`), not in `qual_score`; top five cards by weight.
`summary_to_item` gives the citable item `QSUM-PSX-<TICKER>-<YYYYMMDD>` (kind `qual_score`, dated as_of, numbers in `values`, the top card ids in details).

## 7. Usefulness

`app/signals/usefulness.py`: Spearman IC of event-level signals (per type) and of the daily score against the next 1- and 5-day abnormal
returns, with n and a bootstrap interval over event days. In-sample, small, many types at once: **not evidence of predictive power**.
Report: `docs/signal-usefulness.md`.

## References

Bibliographic details checked by web search on 2026-11-12 (arXiv / journal records); the papers' contents were not re-read in full.

- Lopez-Lira, A. and Tang, Y. (2023, latest version 2025). *Can ChatGPT Forecast Stock Price Movements? Return Predictability and Large Language Models.* arXiv:2304.07619.
  (LLM headline scoring; our rubric asks the same direction question.)
- Li, G., Qiao, D. and Zheng, M. (2025). *Structured Event Representation and Stock Return Predictability.* arXiv:2512.19484. (Events as
  structured records validated after extraction; our fixed event schema and post-hoc quote check.)
- Wang, H., Xiao, W., Han, S. and Huang, H. (2025). *StockMem: An Event-Reflection Memory Framework for Stock Forecasting.* arXiv:2512.02720.
  (Event taxonomy and memory of past event-price outcomes; our calibration of each type on its own past.)
- Zhang, Wang, Kong and Shang (2025). *Structuring News, Shaping Alpha: RL-Enhanced LLMs in a Hybrid Framework for Event Driven Financial Forecasting.* NeurIPS 2025
  workshop paper, https://neurips.cc/virtual/2025/132539. Added on the team lead's instruction (2026-11-13) and cited as given: the paper has not been read by us,
  and nothing in this project's method is claimed to follow from it.
- On look-ahead through a model's memory (why history is typed by rules, not by the LLM): Glasserman, P. and Lin, C. (2023), *Assessing Look-Ahead Bias in Stock
  Return Predictions Generated by GPT Sentiment Analysis*, arXiv:2309.17322, and Gao, Jiang and Yan (2025), *Detecting Lookahead Bias in LLM Forecasts*, arXiv:2512.23847.
- StockTwits attention study: most likely Cookson, J. A., Lu, R., Mullins, W. and Niessner, M. (2024), *The social signal*, Journal of Financial
  Economics 158, 103870, doi:10.1016/j.jfineco.2024.103870 (StockTwits, Twitter and Seeking Alpha, 2012-2021; attention, measured as message counts, predicts next-day returns negatively; sentiment positively). Our attention z-score follows
  the idea of attention as item counts against the stock's own baseline. That this is the study the brief means is our reading.
- Xiao, Y., Sun, E., Luo, D. and Wang, W. (2024, revised 2025). *TradingAgents: Multi-Agents LLM Financial Trading Framework.* arXiv:2412.20138. (Agents that
  read analyst reports; here they read scored cards instead of raw text.)
- Loughran, T. and McDonald, B. (2011). *When Is a Liability Not a Liability? Textual Analysis, Dictionaries, and 10-Ks.* Journal of Finance 66(1).
- MacKinlay, A. C. (1997). *Event Studies in Economics and Finance.* Journal of Economic Literature 35(1). (Market-adjusted abnormal returns.)
