# Qualitative quantization (skeleton, filled in a later prompt)

Qualitative information (news, announcements, filings, social posts) is turned into numbers **before** any agent sees
it. Agents receive only **signal cards** and must cite card ids. **Public information only:** never seek, use or claim
private inside information.

## 1. Per-item fields

| Field | Range / type | Meaning | How (TBD) |
|---|---|---|---|
| `event_type` | fixed list (below) | what happened | rubric + keyword rules |
| `direction` | -1 .. +1 | good or bad for the stock | scorers below |
| `magnitude` | 1, 2, 3 | small / material / major | rubric |
| `relevance` | 0 .. 1 | about this company, not only its sector or market | ticker / name match + rubric |
| `source_credibility` | 0 .. 1 | exchange filing 1.0 … anonymous social post low | per-source table in `docs/data-sources.md` |
| `novelty` | 0 .. 1 | new vs. a repeat of earlier items | similarity to earlier items for the ticker |
| `uncertainty` | 0 .. 1 | hedged, rumoured, or disputed | hedging words + scorer disagreement |
| `time_decay` | 0 .. 1 | weight at as_of | `exp(-age_days / half_life(event_type))` |

Event types (initial list, fixed in code): `earnings_beat`, `earnings_miss`, `dividend`, `bonus_or_right_issue`,
`guidance`, `capex_or_expansion`, `contract_or_order`, `management_change`, `regulatory_action`, `legal`,
`rating_change`, `mna`, `insider_trade`, `macro_policy`, `commodity_price`, `other`.

## 2. Scorers and disagreement

- **Loughran-McDonald word lists** (positive, negative, uncertainty, litigious): dictionary tone in -1..+1.
- **FinBERT** (optional, local, free): -1..+1 with class probabilities.
- **LLM rubric** (through `app/llm`): event type, direction, magnitude, uncertainty, with a quoted span.
- Combined direction: credibility-weighted mean of available scorers. `disagreement` = standard deviation of scorer
  directions. High disagreement raises `uncertainty` and is shown on the card. TBD: thresholds.

## 3. Daily per-stock score

`S(ticker, day) = Σ direction × magnitude × relevance × credibility × novelty × time_decay × (1 - uncertainty)`
over items dated <= day. TBD: normalisation.

**Attention** = count of items (and distinct sources) in a window vs. the ticker's own baseline.
**Disagreement** across items = spread of item directions on the same day.

## 4. Event-study calibration

For each `event_type`, on our own PSX price history: abnormal return over the horizon after the event date (vs. the
KSE-100, or a market model), giving `expected_move_pct` with `n_cases` and a range. Event types with too few cases
say so (`n_cases` shown; no number invented). Calibration uses only events dated before the as_of it is applied to.

## 5. Signal card (what agents see)

```
id, ticker, market, date, event_type, summary, quote, direction, magnitude, relevance, credibility, novelty,
uncertainty, scores: {lm, finbert, llm}, disagreement, expected_move_pct, n_cases, sources: [evidence ids / urls]
```

Stored as an `EvidenceItem` with `kind="qual_score"`, `value = expected_move_pct`, `sentiment = direction`,
`credibility = credibility`, dated on the source item's date. Agents must cite card ids.

## 6. What Prompt 4a delivers to the scoring step (Prompt 4b)

Collected, dated, **not scored** items (D29). Fields the scorers can use, all on `EvidenceItem`: `kind` (`announcement`, `filing`, `news`, `tone`), `source` and its `credibility` default
(PSX results 1.0, PSX announcements 0.95, Dawn 0.7, GDELT 0.5; `docs/data-sources.md`), `published_at`, `category` (PSX tab, may be None), `details["title"]` and `details["title_class"]`, `sources`
(every report of a merged event, so **novelty** can count them), `matched_alias` (**relevance**: a ticker found by name or in capitals; MACRO items have none), and for filings the numbers in `value` / `values` (`eps`,
`profit_after_tax_mn`, `dividend_cash_pct`, `bonus_pct`) and `details` (`book_closure_start`, `ex_dividend_date` **derived**, `agm_date`). `tone` items already are numbers (GDELT average tone, article count, dated the next
trading day). Raw news carries only a headline and at most 200 characters, so LM / FinBERT / LLM scoring sees that and nothing more.

