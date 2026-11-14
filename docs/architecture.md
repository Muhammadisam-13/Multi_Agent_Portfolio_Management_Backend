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
                     faithfulness layer  (app/faithfulness): grounding (L0 + L1), alignment, decision rules, consistency (L2), flip (L2)
                          composite = weakest available score → retry once with feedback → lower confidence or abstain; never raise
                          one run keeps plain_prediction AND final_prediction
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
| Qualitative scoring | `app/data/qual/scoring`, `app/signals` | qual items, cached prices | signal cards (`kind="qual_score"`), daily summary, calibration | agents never see unscored qual text; expected moves from `calibration(as_of)` only |
| Debate | `app/agents` | signal cards + quant items | bull, bear, judge outputs, `Prediction` | cite only ids in the bundle |
| Faithfulness | `app/faithfulness` | a finished run + the context it saw | report: scores with `available` flags, issues, retry, both predictions | weakest-link composite; every threshold in `Settings`; never raises confidence (D36); numeric roles, a contested retry is a hold, a token guard before L2 and before a retry (D37) |
| Portfolio | `app/portfolio` | profile, holdings, prices cut at as_of, stored or new debate runs | `PortfolioSuggestion`: actions, sizes, stops, targets, history per pick, simulation, feasibility, warnings | returns from history only (D38); lots and fees to confirm; loss limits per trade and per day; sector and correlation caps; Shariah filter stored but off |
| API | `app/api` | HTTP | JSON | every number dated and sourced |
| UI | `frontend/` | API | screens | AI warning on entry and every suggestion |
| Outcome tracker | `app/eval` | stored suggestions + later prices | realised moves, ranges, first hit, direction right / wrong / no call, on the suggestion and the debate runs | refuses until as_of + horizon trading days exist; records only what happened |

Global data (oil, VIX, emerging-market indices) enters only as `MACRO` items used as context for PSX stocks, and stays
only if it is shown to be useful (testkit / ablation).

`market` is on every item, bundle and prediction (`Literal["PSX"]` today) so another exchange can be added later.

## Model layer (`app/llm`)

Agents and the faithfulness layer only see the `LLM` Protocol (`app/llm/base.py`): `complete_json(system, user, schema)`
returns a validated Pydantic object; `complete_json_with_meta` also returns `LLMMeta` (provider, model, prompt and completion
tokens, latency, attempts, cached, fallback_from). `health()` is a cheap reachability check.

```
get_llm(settings)  ──►  [CachingLLM  data/cache/llm]  ──►  [FallbackLLM]  ──►  provider client  ──►  httpx
   LLM_PROVIDER             LLM_CACHE                       LLM_FALLBACK_MODELS   StructuredClient (core.py): daily quota
   LLM_MODEL                                                (same provider only)  check, token limiter (TPM), rate limiter,
                                                                                  429/5xx retry, Pydantic validation + one
                                                                                  corrective retry, usage recording
                                                            openai_compat.py  groq | gemini | openrouter
                                                            anthropic_client.py   ollama.py   fake.py (tests)
```

| File | Role |
|---|---|
| `errors.py` | `ProviderUnreachable`, `AuthError`, `RateLimited`, `QuotaExhausted`, `ModelNotFound`, `InvalidOutput` (readable messages, secrets masked) |
| `core.py` | `StructuredClient`, `RateLimiter` (per provider), retry/backoff, JSON extraction, corrective retry |
| `budget.py` | `TokenLimiter` (tokens per minute, waits), `UsageStore` (daily tokens and requests in `data/cache/llm_usage.json`) |
| `fallback.py` | `FallbackLLM`: next model of the same provider on `QuotaExhausted`, `RateLimited`, `ModelNotFound` |
| `cache.py` | `CachingLLM`: disk cache, successes only |
| `testing.py` | `FlakyLLM`: fault injection (fail N times, timeout, invalid JSON once) |
| `selftest.py` | `python -m app.llm.selftest [--list-models]`: the only intentional real network call; never run by pytest |

`GET /model/health` (`app/api/model.py`) reports `{provider, model, reachable, message, checked_at, usage}`, where `usage` is today's (UTC) tokens and
requests of the active model plus the configured limits, fallback models and reset time (never cached, never a
secret); 503 with a readable
message when unreachable or the model name is wrong; healthy answers are cached 30 s. The frontend status card shows it
next to `/health`. Decisions: D14 to D21 in `docs/decisions.md`.

## Quantitative data layer (`app/data/fetch`, `app/data/quant`, `app/evidence`)

```
 dps.psx.com.pk /historical (token X-Req-Id)         api.frankfurter.dev (SBP)    FRED (off, D24)   yfinance (off)
        │                                                    │                        │                  │
  PriceSource: psx_dps (primary)  │  psxdata (fallback)      │ MacroLoader: each source optional, availability reported
        │   never after a refusal (D22)                      │
        ▼                                                    ▼
  PriceLoader  live switch · Throttle · validate · per-source cache   PageCache  data/cache/macro/*.json
  PriceService primary → fallback policy                              as-of rule: overseas value for D dated next PSX day (D23)
        │  full histories                                            │
        ├─► indicators.py (pure, causal) ─► items.py: kind "indicator", value + values{}      
        ├─► prices_to_items: kind "price", one per ticker per trading day
        └─► index_items / observations_to_items: kind "macro", ticker MACRO
                               │
                               ▼
  build_snapshot (python -m app.data.build_snapshot ...; cache-only unless --live; stops on a refusal)
                               │   items.jsonl + manifest.json (sha256) + raw/prices/*.csv      only the manifest is committed
                               ▼
  SnapshotReader (no source object, verifies the hash) ─► /tickers, /tickers/{t}/prices, /tickers/{t}/indicators, /market/context
```

| File | Role |
|---|---|
| `data/fetch/{errors,client,cache,base,dps_session}.py` | copied polite-fetch core: typed errors, `Throttle`, `PoliteClient` (httpx, project User-Agent), page cache, token session |
| `data/tickers.py`, `data/universe.json` | universe: 29 liquid KSE-100 names with sector, plus KSE100, BKTI, OGTI |
| `data/quant/sources.py` | `PriceSource` interface, `PsxDpsSource`, `PsxdataSource` (project User-Agent, no proxy), table parser |
| `data/quant/prices.py` | validation, `PriceCache`, `PriceLoader`, `PriceService` (fallback policy), price items |
| `data/quant/calendar.py` | trading calendar from cached dates, `next_trading_day_after` |
| `data/quant/indicators.py`, `items.py` | pure indicator functions; one indicator item per ticker per day |
| `data/quant/macro.py` | USD/PKR (SBP), FRED, yfinance, as-of rules, partial failure |
| `data/quant/compare_sources.py` | the one-off live comparison of the two price sources (not part of the app) |
| `data/build_snapshot.py`, `evidence/snapshot.py`, `evidence/reader.py` | snapshot CLI, writer and verifier (copied), read-only reader |
| `api/quant.py` | the four endpoints; 404 / 422 / 503 as in D26 |

## Qualitative data layer (`app/data/qual`, D29)

```
 PSX dps /announcements (token) + /company/<T> tabs   psx.com.pk results table   Dawn business RSS    GDELT DOC 2.0 (tone, counts)
        │ category = PSX tab                                │ UCS / CS rows, payout, closure      │ headline, link, date,    │ 10 s gap, 3-month window,
        │                                                   │ derived ex-date                      │ <=200 chars              │ one-day lag, citation
        ▼                                                   ▼                                      ▼                          ▼
  SourceGuard (registry.py): disallowed / switched-off / operator-refused sources are never called; every source runs on its own
        │
        ▼   per source: live switch -> PageCache (every copy kept, git-ignored) -> parse -> EvidenceItem
  collect_qual: ticker isolation (only the run's tickers + MACRO) -> aliases.py (news -> tickers) -> dedupe.py (one event, all sources)
        │
        ▼
  build_snapshot --qual (manifest: per-source status and counts, no text)  ->  SnapshotReader  ->  /tickers/{t}/news, /announcements, /market/flows
```

| File | Role |
|---|---|
| `registry.py` | every source with allowed / skipped, reason, date read, credibility, snippet length; `SourceGuard` |
| `psx_announcements.py` | (copied) list parser, company-page tabs, items of kind `announcement`, optional PDF facts |
| `psx_results.py` | (copied) results table to `filing` items (EPS, payout, book closure, derived ex-date) and notices to `announcement` |
| `news_rss.py` | RSS 2.0 parser (DOCTYPE refused), snippet cut, freshness check, history from every cached copy, items of kind `news` |
| `aliases.py` | company name / ticker / alias matching, the matched alias stored on the item |
| `dedupe.py` | title normalisation, token-overlap clusters, repeated announcements, `sources` list |
| `gdelt.py` | daily tone and article counts to `tone` items, dated the next trading day, GDELT cited |
| `collect.py` | runs the sources behind the guard; CLI `python -m app.data.qual.collect --tickers OGDC,HBL --days 30 [--live]` |
| `pdf_extract.py`, `reports.py` | (copied) PDF text; narrative chunks of long reports (not wired in) |
| `api/qual.py` | the three endpoints |

As-of semantics everywhere: `as_of = D` means after the PSX close on D (Pakistan time). Nothing in the API or the reader can fetch live.

## Qualitative scoring and signals (`app/data/qual/scoring`, `app/signals`, D30)

```
 data/cache/qual (every cached copy)  ->  history.py (union by stable ids; never fetches)
        -> events.classify (rules; LLM only for recent unclassified items and news)
        -> numbers.py | lexicon.py (| LM) | llm_rubric.py (budget, per-item cache, quote check) (| finbert: off)
        -> context.py (combine, effective day, relevance, credibility, novelty, decay)   -> ScoredEvent
        -> event_study.event_returns (abnormal returns vs KSE-100, own window only)       -> EventReturn
  app.signals.build  ->  data/cache/signals/<name>/ (events, returns, tone, calendar, card ids, manifest with hashes)
  SignalStore (no source, no model)  ->  cards(t, as_of) / summary(t, as_of) / calibration(as_of)
        ->  /tickers/{t}/signals, /tickers/{t}/signal-summary, /signals/calibration
```

| File | Role |
|---|---|
| `data/qual/backfill.py` | PSX announcements by calendar year back to 2012 (closed years cached once), stop on refusal |
| `data/qual/history.py` | every cached copy of every qualitative source, merged; GDELT earliest complete copy per day |
| `data/qual/collect_daily.py` | the daily live run (not scheduled), dated log in `data/cache/logs/` |
| `data/qual/scoring/events.py` | fixed event types, ordered title rules, rule id stored |
| `data/qual/scoring/numbers.py` | EPS run-rate / year-ago comparisons, payout yield and change |
| `data/qual/scoring/lexicon.py` | own finance lexicon; optional Loughran-McDonald loader (off) |
| `data/qual/scoring/llm_rubric.py` | rubric prompt, strict schema, batches, per-run budget, per-item cache, quote check |
| `data/qual/scoring/context.py`, `pipeline.py`, `models.py` | combination, context fields, novelty; `ScoredEvent` |
| `signals/event_study.py` | abnormal returns, `calibration(as_of)` (look-ahead guard), bootstrap over event days |
| `signals/cards.py`, `store.py` | `SignalCard` at read time, `card_to_item`, daily summary, attention; the store |
| `signals/usefulness.py`, `build.py` | IC report; the build CLI |
| `api/signals.py` | the three endpoints |

## Evidence store, as-of bundles and context (`app/evidence`, D33)

```
 frozen snapshot (SnapshotReader, hash checked)        signal store (SignalStore: events, returns, card ids)
        |  prices, indicators, macro, announcements, filings, news, tone       |  cards / summary / calibration are built FOR an as_of
        v                                                                      v
  EvidenceIndex  (id, ticker and date indexes; duplicate ids = error)   +   card ids, QSUM-... and ...-PXCTX-... ids (derived on request)
        \______________________  EvidenceStore.get(id, as_of) / exists(id)  ______________________/
                                   |
  build_bundle(store, ticker, as_of, window_days=30, price_days=20)  ->  EvidenceBundle (refuses later dates and other tickers)
        latest indicator | 20-day price context (one item) | announcements, filings, news of the window | KSE-100, sector index, USD/PKR, global series
        (each with its lag and age) | latest tone per series | cards of the window | daily qualitative summary
                                   |
  select_context(bundle, budget_tokens=3500, question=None)  ->  ContextSelection (used tokens, every dropped item with its reason)
        priority: indicator, price context, market, summary, supported cards, then the rest (BM25 to the question, weight, recency)
                                   |
  render_context(items)  ->  one line per item:  [id] date | kind | source | text   (+ named numbers, reliability label, "Source: Dawn")
```

| File | Role |
|---|---|
| `evidence/index.py` | `EvidenceIndex`: `get`, `exists`, `numeric_fields`, `date`, `text_numbers`, `dates_of`, ticker and date lookups; wraps a bundle for the grounding checks (`from_bundle`) |
| `evidence/store.py` | `EvidenceStore` (snapshot + signal store, `fingerprint`, `get(id, as_of)`); `EvidenceStoreError` (becomes the API's 503 text) |
| `evidence/bundle.py` | `build_bundle`, `price_context_item`, the sector-index map |
| `evidence/context.py` | `select_context`, `render_line`, `render_context`, `line_cost` |
| `evidence/search.py` | BM25 (`rank_bm25`), copied and adapted |
| `evidence/claims.py` | numbers and dates in a claim against the cited item (written now, used by Prompt 7) |
| `evidence/attribution.py` | attribution lines a source's permission asks for ("Source: Dawn") |
| `api/evidence.py` | `GET /tickers/{t}/bundle?as_of=&budget=&question=`, `GET /evidence/{id}?as_of=`: 404 unknown ticker or id, 422 bad date or budget, 503 snapshot or signal store not usable |

## The plain debate (`app/agents`, `app/api/debate.py`, `app/db.py`, D35)

```
 EvidenceStore (psx-full-2026-11 + signal store) -> build_bundle(as_of) -> select_context(DEBATE_CONTEXT_BUDGET, horizon)      = DebateContext (hashes, ids)
        |  base rate of the horizon + latest indicator first (group 0), then price context, market, summary, cards, the rest
        v
  bull  --\                       (same text, independent calls)           [DEBATE_ROUNDS=2: each side answers the other's claims by id]
  bear  --/--> judge (sees: claims, full text of cited ids that were shown, BASERATE, latest indicator, one line of other ids) -> JudgeDecision -> Prediction
        |   every call: StepRunner -> app.llm (cache, fallback, token and daily budgets, ONE corrective retry on schema-invalid output)
        v
  DebateRun (prompts + template hashes, raw and parsed outputs, tokens, latency, attempts, cache hits, flags, outcome=None)  -> table debate_runs (SQLite)
        |                                                                     ^ outcome set later by the outcome tracker (app/eval)
        v  POST /debate, GET /debate/{id}, GET /debates, python -m app.agents.run_debate
```

| File | Role |
|---|---|
| `agents/schemas.py` | `Claim`, `QuotedNumber`, `AgentArgument`, `ClaimVerdict`, `JudgeDecision` (structural validators only), `prediction_from`, the run record (`DebateRun`, `PromptRecord`, `StepRecord`) |
| `agents/prompts/{bull,bear,judge}.md`, `agents/templates.py` | versioned prompt files (front matter `version:`), loaded and sha256-hashed (line endings normalised) |
| `agents/debate.py` | `build_debate_context`, `agent_prompt`, `judge_prompt` (cited ids resolved only inside the evidence set shown), `StepRunner`, `rerun_judge` (the hook of Prompt 7), `run_debate` |
| `agents/diagnostics.py` | flags computed after the fact (missing verdicts, range narrower than the base rate, ids not in the context ...); never block a run |
| `agents/storage.py`, `db.py` | SQLModel table `debate_runs` (whole run as JSON plus queryable columns, `outcome_json`), `DebateRepository`; the engine (SQLite file `data/faithful_trader.db`, `DATABASE_URL` overrides) |
| `agents/run_debate.py` | the CLI report |
| `api/debate.py` | the three endpoints; 404 / 422 / 503 / 502 as in the module docstring |
| `data/quant/baserate.py` | the base-rate items (built by the snapshot builder, D34) |

Failures never raise out of `run_debate`: the run comes back (and is stored) with `status="failed"`, `error`, `error_kind` (`quota_exhausted`, `rate_limited`, `provider_unreachable`, `auth_error`,
`model_not_found`, `invalid_output`, `unavailable`, `internal_error`), `failed_step` and the steps that finished. `LLMMeta` and `InvalidOutput` now carry the raw model text so a stored run can show it.

## The faithfulness layer (`app/faithfulness`, D36, `docs/faithfulness.md`)

```
 DebateRun (status ok) + DebateContext (the exact ids shown)
        |
        v   level L0 | L1 | L2  (FAITH_LEVEL, or per request)
  grounding.py   L0: every cited id in the shown set (reason named via the store), numbers and dates match (app/evidence/claims.py), numbers_used, weak cards not for a
                     direction, assumptions = 0, the judge's move and range against the base-rate band        L1: ONE batched claim-support call (prompts/claim_support.md)
  alignment.py   L0: coverage (one verdict per claim) x consistency (verdict ids, accepted-on-unsupported, decisive ids raised by a side, rebuttal targets)
  decision.py    L0: 8 rules on the decision                                     L2: k judge reruns (rerun 1 identical with the cache bypassed; then shuffled + paraphrased)
  flip.py        L2: remove the decisive ids (+ claims resting only on them), re-select, re-run the judge; control removes as many uncited tokens
        |
        v   report.py: CheckResult {score | None, available, method, definition, issues(code, role, claim id, evidence id, reason, severity), details, tokens}
  composite = min(available scores)  ->  pipeline.py: < FAITH_RETRY_THRESHOLD: retry the failing role once with the itemised feedback (rerun_agent / rerun_judge),
        re-check, keep the better answer; still below: confidence = min(confidence, composite); < FAITH_ABSTAIN_THRESHOLD: hold; never above the plain confidence
        |
        v   run.plain_prediction (= run.prediction, untouched), run.final_prediction, run.faithfulness (FaithfulnessReport: checks, composite, weakest, retry, actions, calls, tokens, notes, error)
  POST /debate {faithful, level}  ·  GET /debate/{id}/faithfulness  ·  python -m app.agents.run_debate [--plain] [--level]  ·  python -m app.faithfulness.apply --run-id (stored runs, --copy)
  python -m app.faithfulness.selftest (fault injection at L0)  ·  python -m app.faithfulness.label_check (20 hand-labelled claims vs L1, one real call)
```

| File | Role |
|---|---|
| `faithfulness/report.py` | `Issue`, `GroundingRow`, `CallRecord`, `CheckResult`, `RetryRecord`, `FaithfulnessReport`, `composite_of` (weakest link), `render_report`; depends on `app.schemas` only |
| `faithfulness/grounding.py` | L0 claim statuses and the judge's row; L1 `ClaimSupportBatch` schema, prompt, batched call with an in-run cache |
| `faithfulness/alignment.py`, `decision.py`, `flip.py` | the other checks; `without_cache`, `consistency_score`, `reduced_context`, `reduced_arguments`, `changed` |
| `faithfulness/pipeline.py` | `run_checks`, `failing_role`, `feedback_for`, `apply_policy`, `apply_layer` (any ok run + its context), `run_faithful_debate`, `context_matches` |
| `faithfulness/apply.py`, `selftest.py`, `label_check.py` | the three commands above |
| `faithfulness/prompts/claim_support.md` | the versioned L1 template (`claim-support-v1-2026-11-13`), hashed like the debate prompts |
| `agents/debate.py` (hooks) | `agent_prompt(feedback, previous)`, `judge_prompt(variant)`, `rerun_judge(variant)`, `rerun_agent`, `scratch_run`, `run_debate(ctx=...)`; the plain text is unchanged without these arguments |
| `agents/schemas.py`, `agents/storage.py`, `db.py` | `ClaimKind` + `assumption`; `plain_prediction`, `final_prediction`, `faithfulness` on the run; five columns, added to an existing database by `add_missing_columns` |

## Portfolio builder, paper portfolio, outcome tracker (`app/portfolio`, `app/eval`, D38, `docs/portfolio.md`)

```
 SnapshotReader raw prices -> MarketData --as_of(d)--> AsOfView (frames cut at d: indicators, breaks, joint returns)      DebateRepository (stored runs)
        |                                                                                                                |  DebateSource: a stored run (ticker, as_of, horizon,
        |                                                                                                                |  level, templates), else the faithful debate if a
        v                                                                                                                v  model is allowed
  Builder: screen -> risk-fit rank -> debates (held first, MAX_DEBATES) -> BUY / SELL / TRIM / HOLD / NO ACTION -> size_buy (caps, lots) -> history per pick
           (baserate_distribution = the BASERATE item; path_stats with paths.walk) -> simulate (block bootstrap) -> feasibility + warnings -> PortfolioSuggestion
        |  POST /suggest -> JobManager (one worker thread) -> table suggestions
        v
  PaperBook.accept / update: orders at the next open that exists (fees), stops and targets with paths.walk       outcomes.resolve (once as_of + h trading days exist)
  tables paper_portfolios, paper_positions, paper_trades                                                          -> suggestion outcome + DebateRepository.set_outcome
```

| File | Role |
|---|---|
| `portfolio/risk.py` | the eight questions, scoring, the two safety rules, the level table (`RiskParams`) |
| `portfolio/market.py` | `MarketData` (full frames; `bars_after`, `frame_through` for paper and outcomes only), `AsOfView` (cut frames; `state`, `breaks`, `daily_returns`) |
| `portfolio/fees.py`, `sizing.py` | fees per side; `size_buy` (risk per trade, daily loss, weight, liquidity, cash, sector, correlation; lots), `trim_to_cap` |
| `portfolio/paths.py` | `walk` (the one stop / target walker), `baserate_distribution`, `path_stats` |
| `portfolio/simulate.py` | block bootstrap of joint daily returns, the daily-loss check |
| `portfolio/debates.py` | `DebateSource` (stored first, model if allowed, stop on a model failure), `is_contested`, `retried_prediction`, `summarize` |
| `portfolio/builder.py`, `wording.py`, `schemas.py` | the build; the banned-phrase scan and the feasibility paragraph; `Profile`, `Action`, `PortfolioSuggestion` |
| `portfolio/tables.py`, `paper.py`, `jobs.py` | SQLModel tables and `PortfolioRepository`; the paper book; the job manager |
| `eval/outcomes.py` | `resolve`, `summary` |
| `portfolio/verify.py` | `python -m app.portfolio.verify`: the sample profile on the stored runs, resolved (no model) |
| `api/portfolio.py` | profile, holdings, questionnaire, suggest, jobs, suggestions, paper, outcomes |

## Separate testkit (not part of the app)

`testkit/` compares the app's suggestions with plain chat models (Claude, ChatGPT) given the same holdings, money and
horizon, after the fact. It imports `app.schemas.Prediction` so all answers are scored the same way, and it obeys the
same no-look-ahead rule. See `docs/testkit.md`.
