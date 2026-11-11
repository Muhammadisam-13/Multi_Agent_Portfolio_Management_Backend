# Architecture

```
            free public sources (PSX DPS, psxdata, SBP, FRED, news, social ...)   LIVE_FETCH switch, polite, cached
                                         │
                                         ▼
 ┌───────────────────────── data layer  (app/data/quant, app/data/qual) ─────────────────────────┐
 │ quant: prices, indicators, fundamentals, global context (oil, VIX, EM indices)                 │
 │ qual:  announcements, filings, news, social posts  (raw text, dated, sourced)                  │
 └────────────────────────────────────────────┬───────────────────────────────────────────────────┘
                                              ▼
                     evidence store  (app/evidence: EvidenceItems, frozen snapshots)
                                              │  as_of, ticker
                                              ▼
                     as-of bundle  (EvidenceBundle: items dated <= as_of; own ticker + MACRO only)
                                              │
                                              ▼
                     qualitative scoring  (docs/qual-quantization.md) → signal cards (numbers, ids, n_cases)
                                              │
                                              ▼
                     debate  (app/agents): bull ⇄ bear (rebuttals) → judge → Prediction per ticker
                                              │
                                              ▼
                     faithfulness layer  (app/faithfulness): grounding, flip, alignment, consistency
                          below thresholds → retry once with feedback → lower confidence or abstain
                                              │
                                              ▼
                     portfolio builder  (app/portfolio): user profile + predictions →
                          BUY / SELL / HOLD, quantities in PSX lots, entry / stop / target,
                          portfolio average return with range and worst case, fees included
                                              │
                                              ▼
                     API  (app/api, FastAPI)  ──►  UI  (frontend/, Next.js)
                                              │
                                              ▼
                     outcome tracker  (app/eval): after the period, record what the market actually did
```

## Layers

| Layer | Package | In | Out | Key rule |
|---|---|---|---|---|
| Data | `app/data/quant`, `app/data/qual` | public sources or `data/cache` | `EvidenceItem`s | polite fetching, `LIVE_FETCH=false` by default |
| Evidence store | `app/evidence` | items | verified snapshots in `data/snapshots` | snapshots never overwritten |
| As-of bundle | `app/evidence` | ticker, as_of | `EvidenceBundle` | no look-ahead, ticker isolation (enforced in `app/schemas.py`) |
| Qualitative scoring | `app/evidence` (scorers) | qual items | signal cards (`kind="qual_score"`) | agents never see unscored qual text |
| Debate | `app/agents` | signal cards + quant items | bull, bear, judge outputs, `Prediction` | cite only ids in the bundle |
| Faithfulness | `app/faithfulness` | debate transcript + bundle | four scores, flags | thresholds in `Settings` |
| Portfolio | `app/portfolio` | user profile, holdings, predictions | orders and portfolio forecast | PSX lots, fees, max loss per trade / day, Shariah and sector filters |
| API | `app/api` | HTTP | JSON | every number dated and sourced |
| UI | `frontend/` | API | screens | AI warning on entry and every suggestion |
| Outcome tracker | `app/eval` | stored suggestions + later prices | realised moves | records only what happened |

Global data (oil, VIX, emerging-market indices) enters only as `MACRO` items used as context for PSX stocks, and stays
only if it is shown to be useful (testkit / ablation).

`market` is on every item, bundle and prediction (`Literal["PSX"]` today) so another exchange can be added later.

## Separate testkit (not part of the app)

`testkit/` compares the app's suggestions with plain chat models (Claude, ChatGPT) given the same holdings, money and
horizon, after the fact. It imports `app.schemas.Prediction` so all answers are scored the same way, and it obeys the
same no-look-ahead rule. See `docs/testkit.md`.
