# Reuse map

**Update 2026-12-01 (D40):** this repo now sits inside the source repo itself, under `trader/`. Nothing below was re-copied; instead
`app/bridge/mizan.py` imports the repo root's `mizan/` package directly (`mizan.retrieval.store.SnapshotStore`, `mizan.retrieval.lexical`,
`mizan.schemas`) to read Mizan snapshots and rank with Mizan's BM25. The copies listed below stay as they are; merging them back into one
copy is planned after the FYP demo.

What we will copy from the teammate's backend (`../Multi_Agent_Portfolio_Management_Backend`, package `mizan/`) and
what we only take ideas from in our earlier Flutter app (`../Multi-Agent-Portfolio-Management`). **Copied so far (Prompt 2):**
`llm/ollama.py` and `llm/selftest.py` (adapted; commit `ac2b73f` of the source repo), with the cases of `test_llm_chat.py`. **Prompt 3:** `fetcher/{errors,client,cache,base,dps_session}.py`, `data/{prices,tickers,snapshot,build_snapshot}.py` and their tests (rows below). **Prompt 5 (2026-11-13):** `retrieval/{bundle,store,context,bm25}.py` and their tests (rows below). **Prompt 4a (2026-11-12):** `fetcher/announcements.py`, `fetcher/results_table.py`, `data/pdf_extract.py`, `data/reports.py` and their tests; `dps_session.py` was already copied in Prompt 3. The prompt numbers below are provisional until the prompt list is fixed;
update this table when a file is actually copied.

## Rules for copying

1. Every copied file starts with a header comment naming the source repo and file and what changed, e.g.

   ```python
   # Copied from Multi_Agent_Portfolio_Management_Backend/mizan/fetcher/client.py (commit <sha>),
   # adapted: requests -> httpx, FetchConfig -> app.core.config.Settings.
   ```

2. The file's tests are copied with it (same header), adapted, and must pass before the commit.
3. Imports change from `mizan.*` to `app.*`; `mizan.schemas.EvidenceItem` (dataclass: `type`, `date`, `text`) becomes our
   Pydantic `app.schemas.EvidenceItem` (`kind` from a fixed list, plus `market`, `source_url`, `value`, `sentiment`,
   `credibility`). `MACRO` keeps its meaning (market-level items).
4. `requests` becomes `httpx`. `FetchConfig` becomes fields on `app.core.config.Settings` (`LIVE_FETCH` is the master
   switch). Paths come from `Settings.data_dir` (`data/cache`, `data/snapshots`).
5. Never copy anything from the teammate's `data/` folder (raw PSX pages, PDFs, snapshots). Tests use our own fixtures.
6. Mark the row "copied" with the date and commit in the table below.

## Backend modules

| Source (`mizan/...`) | Target (`backend/app/...`) | What changes | Prompt | Tests copied with it |
|---|---|---|---|---|
| `schemas.py` | `schemas.py` | **Already re-implemented (not copied)** in Prompt 1 as Pydantic v2, based on its EvidenceItem / EvidenceBundle; rules now enforced in the `EvidenceBundle` validator | P1 (done) | `tests/test_bundle.py` ideas → `tests/test_schemas.py` |
| `llm/base.py` | `llm/base.py` | **Re-implemented** in P1 (P2 added `LLMMeta`, `LLMResult`, `ProviderHealth`, `complete_json_with_meta`, `health()`; typed errors in `llm/errors.py`): Protocol is `complete_json(system, user, schema: type[BaseModel])` + `name`, not `chat(messages, schema: dict)`. Kept error split `LLMUnavailable` / `BadOutput`; P2 adds `ModelMissing` and a `health()` per provider | P1 / P2 | `test_llm.py` (adapt) |
| `llm/fake.py` | `llm/fake.py` | **Re-implemented** in P1: scripted BaseModel / dict / JSON / exception responses validated with Pydantic | P1 (done) | `test_llm_fake_chat.py` ideas → `tests/test_fake_llm.py` |
| `llm/ollama.py` | `llm/ollama.py` | **Copied and adapted 2026-11-11 (P2, source commit `ac2b73f`)**: requests → httpx; returns a Pydantic-validated object via `llm/core.py` (`StructuredClient`); JSON-schema `format` from `schema.model_json_schema()`; kept `<think>` stripping, `think:false`, num_ctx/num_predict/keep_alive, 404 → model not pulled with the `ollama pull` hint, token counts, one corrective retry (now in `core.py`). Dropped: seed, timing fields, `/api/ps` (health reduced to reachable + model pulled) | P2 (done) | `tests/test_llm_ollama.py` (adapted from `test_llm_chat.py`: body, think block, counts, retry, cut-off, model missing); `test_llm.py` and `test_llm_live.py` not copied (health report type and live Ollama test do not exist here) |
| `llm/schema_check.py` | not copied | Pydantic validation replaces it | — | — |
| `llm/selftest.py` | `llm/selftest.py` | **Copied and adapted 2026-11-11 (P2)**: provider-neutral, Pydantic schema, CLI `python -m app.llm.selftest [--list-models]` | P2 (done) | `tests/test_model_health.py` (selftest cases, FakeLLM only) |
| `llm/ask.py` | `agents/` (pattern only) | prompt layout (ids in brackets, cite-only-shown-ids rule, one corrective retry, reject unknown ids) reused by bull / bear / judge | P6 (debate) | `test_ask.py` cases adapted |
| `fetcher/errors.py` | `data/fetch/errors.py` | **Copied 2026-11-11 (P3, commit `ac2b73f`)**: header and the pointer to D22 only | P3 (done) | via `tests/test_fetch_core.py` |
| `fetcher/config.py` | `core/config.py` (fields) | **Done 2026-11-11 (P3)**: `FETCH_MIN_INTERVAL_S`, `FETCH_TIMEOUT_S`, `FETCH_MAX_RETRIES`, `FETCH_BACKOFF_S`, `FETCH_MAX_AGE_HOURS` on `Settings`; the User-Agent is built in `data/fetch/client.py` (`FaithfulTrader/0.1 ...`, `CONTACT_EMAIL` only if set) | P3 (done) | `test_fetch_core.py` (User-Agent cases) |
| `fetcher/client.py` | `data/fetch/client.py` | **Copied and adapted 2026-11-11 (P3)**: requests → httpx (`httpx.TimeoutException`, `httpx.HTTPError`), `FetchConfig` → `Settings`, `live` argument, `params` support; kept throttle, fixed UA (callers cannot override), no retry on 401/403, backoff on 429/5xx | P3 (done) | `tests/test_fetch_core.py` (every client case, plus tests for params and CONTACT_EMAIL) |
| `fetcher/cache.py` | `data/fetch/cache.py` | **Copied and adapted 2026-11-11 (P3)**: `Settings` and an explicit `live` flag instead of `FetchConfig`, page suffix is a parameter (`.json` for API answers), metadata file is `<stamp>.meta.json`; fixed a bug found by a test (the `.json` glob also matched the metadata files); `load_page` dropped (not needed) | P3 (done) | `tests/test_fetch_core.py` (every cache case, adapted to the new signature) |
| `fetcher/base.py` | `data/fetch/base.py` | **Copied 2026-11-11 (P3)**: `FetchResult` with our EvidenceItem. Not used yet (prices and macro have their own result types) | P3 (done) | — |
| `fetcher/dps_session.py` | `data/fetch/dps_session.py` (was planned as `data/qual/`) | **Copied and adapted 2026-11-11 (P3, moved up from P4)**: token page and Referer are constructor arguments (prices use `/`), message points to D22; used by `PsxDpsSource`. Same hard limits (no CAPTCHA, no proxies, stop on second refusal) | P3 (done), P4 reuses | `tests/test_dps_session.py` (every case, plus one for the configurable token page) |
| `fetcher/announcements.py` | `data/qual/psx_announcements.py` | **Copied and adapted 2026-11-12 (P4a, source commit `ac2b73f`)**: `FetchConfig` -> `Settings` + live flag; `EvidenceItem(type=)` -> `kind="announcement"` with `published_at`, `category` (PSX company-page tab), `details`, `source_url` = PDF link; document text no longer goes into the item (D29); a failing ticker or a refusal returns what was collected; the PDF step is off by default. Kept: table parser and its structure checks, token session use, paging, id = document id | P4a (done) | `tests/test_qual_psx.py` (parser, structure change, unreadable rows, window, cache-first, refusal; the teammate's PDF-status cases are replaced by the optional PDF path, which is not tested without a PDF fixture) with hand-written `fixtures/qual/announcements_*.html` |
| `fetcher/results_table.py` | `data/qual/psx_results.py` (not `quant/`: the items are filings with text) | **Copied and adapted 2026-11-12 (P4a)**: names matched exactly against the universe file's `names` (no `ticker_names.json`); `kind="filing"` with `value` = EPS, `values`, `details`; rows without figures become `announcement`; new: payout parsing (assumed legend), book closure, AGM date, derived ex-dividend date, per-request 90 s timeout. Kept: header check, date headers, repeated-posting drop, UCS/CS labelling | P4a (done) | `tests/test_qual_psx.py` (rows, repeats, loss in parentheses, unmatched names, payout, closure, ex-date) with `fixtures/qual/results_page.html` |
| `fetcher/cli.py` | not copied | replaced by `python -m app.data.build_snapshot` and `python -m app.data.quant.compare_sources` | — | — |
| `data/prices.py` | `data/quant/prices.py` + `data/quant/sources.py` | **Adapted 2026-11-11 (P3)**: `PriceLoader`, `PriceCache`, `validate_history`, `prices_to_items` come from it; the loader takes any `PriceSource` (psxdata is one of two), cache per source, Pydantic items (`kind="price"`, `value` = close, `source_url`), `is_anomaly` computed for every source, unfinished-day row dropped, staleness reported, identical duplicate rows dropped, fallback policy (`PriceService`) added. `psxdata==1.2.0` pinned in `requirements.txt` (a test checks it). `cached_price_rows` not copied: the API reads snapshots | P3 (done) | `tests/test_prices.py` (from `test_prices.py` and `test_price_loader.py`; `test_price_rows.py` not copied) |
| `data/tickers.py` | `data/tickers.py` + `data/universe.json` | **Adapted 2026-11-11 (P3)**: the file is now the universe config (29 stocks with names and sector, plus KSE100, BKTI, OGTI); `TickerInfo.sector`; tickers file reader for the CLI. The Shariah flag is **not** added (no verified list yet) | P3 (done) | `tests/test_tickers.py` (ticker part of `test_store_and_tickers.py`; the store part stays for P5) |
| `data/snapshot.py` | `evidence/snapshot.py` | **Copied and adapted 2026-11-11 (P3, moved up from P5)**: `model_dump(mode="json")`, `kind`, optional raw files with their own hashes, sorted keys; kept bytes writing (CRLF-safe hash) | P3 (done) | `tests/test_snapshot.py` (every case from `test_snapshot.py` and `test_snapshot_verify.py`, plus raw-file hashing and the byte hash) |
| `data/build_snapshot.py` | `data/build_snapshot.py` (path set by the Prompt 3 CLI spec) | **Adapted 2026-11-11 (P3)**: prices, indicators, indices, macro; cache-only unless `--live`, lists every missing item, stops on a refusal, trims to `--end`; announcements and reports options left for P4 | P3 (done) | `tests/test_build_snapshot.py` (new; the source had no tests) |
| `data/pdf_extract.py` | `data/qual/pdf_extract.py` | **Copied 2026-11-12 (P4a)**: header only. `pymupdf==1.28.2` added (AGPL-3.0 or commercial licence) | P4a (done) | `tests/test_pdf_extract.py` (all four cases) |
| `data/reports.py` | `data/qual/reports.py` | **Copied 2026-11-12 (P4a), not wired in**: imports, `kind="filing"` with `details["section"]`; its chunks are document text, which D29 does not store, so the snapshot builder does not call it (`is_periodic_report` is used by the announcement items) | P4a (copied) | `tests/test_reports.py` (all cases; the two item tests check `kind` and `details`) |
| `retrieval/bundle.py` | `evidence/bundle.py` | **Adapted 2026-11-13 (P5, source commit `ac2b73f`)**: `build_bundle(store, ticker, as_of, window_days, price_days)` assembles the defaults (latest indicator, compact price context, window of announcements and cards, market context) from the evidence store and returns our validated `EvidenceBundle`; kept: ticker upper-casing, blank-ticker and datetime `as_of` refusal, duplicate-id error, (date, id) order. `load_items` not copied (`SnapshotReader` loads and verifies) | P5 (done) | `tests/test_evidence_bundle.py` (look-ahead, isolation, all-eligible, as_of boundary, unknown / blank ticker, datetime, duplicates, determinism; the fixture file is replaced by `tests/evidence_helpers.py`) |
| `retrieval/store.py` | `evidence/store.py` + `evidence/index.py` | **Adapted 2026-11-13 (P5)**: `EvidenceIndex` (id, ticker and date indexes, duplicate-id error) and `EvidenceStore` (snapshot + signal store; `get(id, as_of)` keeps "a later item counts as not found"; cards, summary and price context rebuilt for an as_of). `SnapshotStore.load` is replaced by our `SnapshotReader` (hash check); `summary()` not copied | P5 (done) | `tests/test_evidence_bundle.py`, `tests/test_evidence_claims.py` (index cases), `tests/test_api_evidence.py` |
| `retrieval/context.py` | `evidence/context.py` | **Adapted 2026-11-13 (P5)**: new priority groups (indicator, price context, market, summary, supported cards, rest), cost taken from the rendered line, dropped-items report, `render_context`. Kept: greedy budget fill, deterministic order, nothing outside the bundle | P5 (done) | `tests/test_evidence_context.py` (budget, drops, determinism, question handling adapted from `test_context.py`) |
| `retrieval/bm25.py` | `evidence/search.py` | **Copied and adapted 2026-11-13 (P5)**: our `EvidenceItem`, a score map (`scores`) next to `search`, item titles included in the matched text. `rank_bm25==0.2.2` added to `requirements.txt` | P5 (done) | `tests/test_evidence_context.py::test_bm25_search_helper` (cases of `test_bm25.py`: ranking, empty and stop-word queries, empty list, only-eligible items) |
| `retrieval/lexical.py` | not copied | needs `snowballstemmer`; plain lower-cased words are used (D33) | — | — |
| `retrieval/sizing.py` | not copied | the token estimate (characters / chars_per_token, 3 = pessimistic) is in `evidence/context.py`; its CLI reported whole-bundle sizes, which `select_context` now reports per bundle | P5 | — |
| `retrieval/metrics.py`, `evaluate.py` | `eval/retrieval_metrics.py` | **Not done in P5**: gold sets are not built yet; moved to the testkit prompt | later | `test_metrics.py`, `test_evaluate_cli.py` |
| `retrieval/demo.py` | not copied | our API and UI replace it | — | — |

Dependency note: the teammate pins `httpx2==2.13.1`. Starlette's TestClient now warns that `httpx` is deprecated in
favour of `httpx2`. We keep `httpx` as specified for this project (decision D5) and revisit if the warning becomes an
error.

## Flutter app (ideas only, no code: different language)

| Idea | Where it goes |
|---|---|
| Every number dated and attributed (live price / contractual / your estimate / modelled range) | all UI values; CLAUDE.md rule 3 |
| "Answer / Show working" toggle as a first-class control | pick detail and debate screens |
| Claims show their cited evidence ids; tapping one opens the evidence (kind, source, date, text) | debate screen |
| A plain "Not enough evidence" state instead of a weak answer | abstention ("hold: not enough reliable evidence") |
| Failures shown with the backend's own message; elapsed time and Cancel on long calls | all API calls |
| Shariah screen as a hard filter | onboarding + portfolio builder |
| Risk quiz on first visit | onboarding |
| Light and dark both designed, not inverted; chart colour never carries meaning alone | design system |
