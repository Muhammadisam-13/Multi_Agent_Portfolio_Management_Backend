# Reuse map

What we will copy from the teammate's backend (`../Multi_Agent_Portfolio_Management_Backend`, package `mizan/`) and
what we only take ideas from in our earlier Flutter app (`../Multi-Agent-Portfolio-Management`). **Copied so far (Prompt 2):**
`llm/ollama.py` and `llm/selftest.py` (adapted; commit `ac2b73f` of the source repo), with the cases of `test_llm_chat.py`. The prompt numbers below are provisional until the prompt list is fixed;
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
| `fetcher/errors.py` | `data/fetch/errors.py` | none beyond imports | P3 | via `test_fetcher_core.py` |
| `fetcher/config.py` | `core/config.py` (fields) | `live`, `min_interval_s`, `timeout_s`, `max_retries`, `backoff_s`, `max_age_hours`, `user_agent` become Settings fields; User-Agent names FaithfulTrader and adds `CONTACT_EMAIL` only if set | P3 | `test_fetcher_core.py` |
| `fetcher/client.py` | `data/fetch/client.py` | requests → httpx (`httpx.Client`, `httpx.TimeoutException`, `httpx.HTTPError`); keep throttle, fixed UA, no retry on 401/403, backoff on 429/5xx | P3 | `test_fetcher_core.py` |
| `fetcher/cache.py` | `data/fetch/cache.py` | none beyond imports and paths | P3 | `test_fetcher_core.py` |
| `fetcher/base.py` | `data/fetch/base.py` | `FetchResult` with our EvidenceItem | P3 | — |
| `fetcher/dps_session.py` | `data/qual/dps_session.py` | httpx; same hard limits (no CAPTCHA, no proxies, stop on second refusal) | P4 | `test_dps_session.py` |
| `fetcher/announcements.py` | `data/qual/psx_announcements.py` | items get `kind="announcement"`, `market="PSX"`, `source_url` = PDF link; bs4 + pymupdf added to requirements then | P4 | `test_announcements.py` + `fixtures/psx/announcements_sample.html` |
| `fetcher/results_table.py` | `data/quant/psx_financial_results.py` | `kind="fundamental"`, `value` = EPS where parsed | P3 | `test_results_table.py` + `fixtures/psx/financial_announcements_sample.html` |
| `fetcher/cli.py` | `data/cli.py` | PowerShell examples | P3 | — |
| `data/prices.py` | `data/quant/prices.py` | `kind="price"`, `value` = close; psxdata version pinned in requirements then; keep "full history cached once" and BlockedError on refusal | P3 | `test_prices.py`, `test_price_loader.py`, `test_price_rows.py` |
| `data/tickers.py` | `data/tickers.py` | adds sector and Shariah flag fields for onboarding filters | P3 | `test_store_and_tickers.py` (ticker part) |
| `data/snapshot.py` | `evidence/snapshot.py` | none beyond schema; keep writing bytes (CRLF-safe hash on Windows) | P5 | `test_snapshot.py`, `test_snapshot_verify.py` |
| `data/build_snapshot.py` | `evidence/build_snapshot.py` | sources from our loaders | P5 | — |
| `data/pdf_extract.py` | `data/qual/pdf_extract.py` | none | P4 | `test_pdf_extract.py` |
| `data/reports.py` | `data/qual/reports.py` | `kind="filing"` | P4 | `test_reports.py` |
| `retrieval/bundle.py` | `evidence/bundle.py` | `build_bundle` returns our validated `EvidenceBundle`; keeps duplicate-id check and (date, id) sort | P5 | `test_bundle.py` + `fixtures/evidence_items.jsonl` (converted to our fields) |
| `retrieval/store.py` | `evidence/store.py` | `get(id, as_of)` kept (future items count as not found) | P5 | `test_store_and_tickers.py` |
| `retrieval/context.py` | `evidence/context.py` | selects signal cards instead of raw items once qual scoring exists | P5 | `test_context.py` |
| `retrieval/bm25.py`, `lexical.py` | `evidence/search.py` | none; `rank_bm25`, `snowballstemmer` added then | P5 | `test_bm25.py`, `test_lexical.py` |
| `retrieval/metrics.py`, `evaluate.py` | `eval/retrieval_metrics.py` | gold sets rebuilt on our data | P5 | `test_metrics.py`, `test_evaluate_cli.py` |
| `retrieval/sizing.py` | `evidence/sizing.py` | none | P5 | `test_sizing.py` |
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
