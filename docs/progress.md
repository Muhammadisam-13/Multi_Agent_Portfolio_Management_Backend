# Progress

## Handoff

- **Status:** Prompt 4a (collect PSX qualitative evidence) done and committed; next: **Prompt 4b** (score the items into numbers, `docs/qual-quantization.md`). Still **your decisions**: (1) PSX's Terms of Use
  forbid robots and database building, I used PSX under the D3/D7 exception (D29): ask marketdatarequest@psx.com.pk or switch it off; (2) Dawn's republication clause (flagged); (3) the earlier D27 points (VIX, SBP, EIA contact
  `CONTACT_EMAIL`); (4) confirm the price-limit schedule of D28 against the PSX notice.
- **Current prompt:** none in progress. Two commits: `fix: dated PSX price limit schedule from the 2024 notice (7.5% stepping to 10%)` (D28, on its own first) and `feat: PSX qualitative sources - announcements, news, flows, global tone` (D29).
- **Done (4a):** `app/data/qual/`: `registry.py` (terms switch), `psx_announcements.py`, `psx_results.py`, `news_rss.py`, `aliases.py`, `dedupe.py`, `gdelt.py`, `collect.py` (CLI), copied `pdf_extract.py` and `reports.py` (not wired in);
  `EvidenceItem` gained `published_at`, `category`, `matched_alias`, `details`, `sources` and the kinds `tone`, `flow`; `universe.json` has `aliases`; `build_snapshot --qual`; endpoints `/tickers/{t}/news`, `/tickers/{t}/announcements`, `/market/flows`;
  config `QUAL_*` and `GDELT_MIN_INTERVAL_S`. Live check (5 tickers, 30 days): 47 announcements, 10 filings, 30 news (all MACRO), 27 tone items; GDELT refused with 429 after four requests. Snapshot `qual-5tickers-2026-11` (387 items), rebuilt from the cache to the same `items_sha256` `7ed23ddd...`.
- **Half-done:** nothing. **Not done:** FIPI/LIPI (skipped: NCCPL 403, scstrade page is JavaScript); Tribune, Business Recorder, Profit, Mettis, The News (terms / no feed / 403); GDELT "IMF Pakistan" and per-company queries (429; the 10 s gap is untested live); a qualitative snapshot of the full
  25-ticker universe; news history (feeds hold only their newest entries: the cache accumulates copies); financial results older than about six months; PDF text (off by default, never exercised live); scoring (4b); price adjustment for ex-dividends (the dates are stored, derived and labelled).
- **Files touched:** see the commit. New: `app/data/qual/*`, `app/api/qual.py`, `tests/test_qual_{psx,news,gdelt,collect}.py`, `tests/qual_helpers.py`, `tests/test_pdf_extract.py`, `tests/test_reports.py`, `tests/fixtures/qual/*`,
  `data/snapshots/qual-5tickers-2026-11/manifest.json`; edits: `schemas.py`, `core/config.py`, `data/tickers.py`, `data/universe.json`, `data/build_snapshot.py`, `data/fetch/client.py` (per-request `timeout`), `evidence/reader.py`, `main.py`, `requirements.txt` (`pymupdf==1.28.2`), docs.
- **Test commands (PowerShell, repo root):** `.venv\Scripts\Activate.ps1; cd backend; python -m pytest; cd ..` (512 passed) and `cd frontend; npm run lint; npm run build; cd ..` (frontend untouched, not re-run). Collect (network only with `--live`):
  `cd backend; python -m app.data.qual.collect --tickers OGDC,HBL --days 30 [--live] [--only psx_results]`. Snapshot with qualitative items:
  `python -m app.data.build_snapshot --name <name> --tickers-file <file> --start <d> --end <d> --qual [--live]`. **The API serves the newest snapshot by default, which is now the 5-ticker `qual-5tickers-2026-11`: set `SNAPSHOT_NAME=psx-12m-2026-11` for the 25-ticker prices, or `qual-5tickers-2026-11` for the qualitative endpoints.**
- **Known problems:** the PSX results page is slow (timed out at 30 s once; loads at 90 s); all 30 live Dawn headlines were market-level, so ticker matching is untested on real company news; the payout-code legend and the Rs 10 face value are assumptions; one derived ex-date (OGDC 2026-11-11) fits the closure-start day better; the announcement dedupe keeps the earliest item even when a later one has the PDF (both links are in `sources`);
  `backend/.env` is not readable by me: if it still carries the old single-entry `PRICE_LIMIT_SCHEDULE`, it overrides the D28 default. Starlette `httpx` deprecation warning and the 8 npm advisories remain.
- **Exact next step:** Prompt 4b: read this block, `CLAUDE.md`, `docs/qual-quantization.md` (section 6 lists the fields the scorers get), D29 in `docs/decisions.md`; score the cached items (Loughran-McDonald, optional FinBERT, LLM rubric through `app/llm`) into `qual_score` signal cards; first decide with the user the PSX and Dawn points above.

---

## Prompt log

### Prompt 1: scaffold backend, frontend, docs and reuse map (2026-11-11)

**Done**
- Python 3.12.10 installed (winget) and `.venv` created; `backend/requirements.txt` pinned to resolved versions.
- `backend/app/core/config.py` (pydantic-settings, absolute `backend/.env` path, faithfulness thresholds),
  `app/llm/base.py` (Protocol `complete_json` + `name`, errors), `app/llm/fake.py` (scripted FakeLLM),
  `app/llm/__init__.py` (`get_llm`), `app/schemas.py` (EvidenceItem, EvidenceBundle, Prediction), `app/api/health.py`,
  `app/main.py` (CORS for localhost:3000), package stubs with docstrings.
- Tests: `test_health.py`, `test_fake_llm.py`, `test_schemas.py`, `test_config.py`; `conftest.py` blocks network and
  ignores `.env`.
- Frontend: Next.js 16 + Tailwind 4 + shadcn (Base UI) + next-themes; Inter; blue accent; `--gain` / `--loss`
  tokens; `src/lib/api.ts` (`NEXT_PUBLIC_API_URL`), `src/components/ai-warning.tsx`, `health-card.tsx`, `theme.tsx`.
- Docs listed in the Handoff block; `.gitignore`; `backend/.env.example`; `frontend/.env.example`.

**Not done**
- No browser (visual) check; no frontend unit tests (only lint + build).
- `/permissions` check of the deny rules is for the user.
- Nothing copied from the teammate repo yet (by design; see `docs/reuse.md`).

**How checked**
- `python -m pytest` in `backend/`: 57 passed, 1 warning (D5).
- `npm run lint`: no problems. `npm run build`: compiled, TypeScript passed, `/` prerendered.
- Smoke test: started uvicorn and `npm run start`; `GET /health` returned
  `{"status":"ok","version":"0.1.0","llm_provider":"fake","live_fetch":false}`; the page returned HTTP 200 and contained
  the warning text; `/health` with `Origin: http://localhost:3000` returned `access-control-allow-origin` for it.

### Prompt 2: swappable LLM layer (2026-11-11)

**Done**
- One `LLM` interface for `fake`, `groq`, `gemini`, `openrouter`, `anthropic`, `ollama`; every call can return metadata
  (`complete_json_with_meta`). Structured output with fallbacks, one corrective retry, retry on 429/5xx with backoff and
  `Retry-After`, per-provider rate limiter, disk cache (successes only), typed readable errors, key masking, `FlakyLLM`,
  self-test CLI, `GET /model/health` (503 when unreachable) and a row on the frontend status card.
- Copied (with header and tests): `ollama.py`, `selftest.py` from the teammate repo (see `docs/reuse.md`).

**Not done**
- OpenRouter, Anthropic and Ollama were not called for real (no keys / no server here); covered by mocked-transport tests.
- `ask.py` not copied (by instruction; planned for the debate prompt).
- No browser check of the status card.

**How checked**
- `python -m pytest` in `backend/`: 132 passed (57 earlier minus 1 removed obsolete test, plus 76 new), 1 warning (D5).
- `npm run lint`: clean. `npm run build`: compiled.
- `python -m app.llm.selftest` run for real: Groq `openai/gpt-oss-120b` ok (769.8 ms, 248 prompt / 101 completion tokens,
  1 attempt); Gemini `gemini-3.5-flash` ok (3384 ms, 56 / 16 tokens); also `gemini-3.1-flash-lite` ok (3591 ms). A wrong Groq
  model name produced the readable `ModelNotFound` message with the provider's model list. `gemini-2.5-flash` produced a
  `ModelNotFound` that quotes Google's own "no longer available to new users" text (client fixed to show it).

### Follow-up to Prompt 2: token budget and model fallback (2026-11-11)

**Done**
- `LLM_TPM` token-per-minute limiter (estimate before, real usage after, waits with a log line); `LLM_TPD` daily counter per
  provider and model in `data/cache/llm_usage.json` with a readable `QuotaExhausted`; `LLM_FALLBACK_MODELS` same-provider
  fallback with `meta.model` and `meta.fallback_from`; `LLM_MAX_OUTPUT_TOKENS` on every call; `/model/health` `usage` block and
  status-card rows; docs D19-D21.

**Not done**
- No real provider call for the new code; no browser check of the card; a 503 from `/model/health` carries usage in the JSON
  but the card does not show it.
- Requests per minute are still shared per provider, not per model.

**How checked**
- `python -m pytest` in `backend/`: 157 passed (132 earlier + 25 new), 1 warning (D5). Two earlier tests had one assertion
  adjusted: the `.env.example` safe-defaults list (3 new names) and the `/model/health` key set (new `usage`).
- `npm run lint`: clean. `npm run build`: compiled.

### Prompt 3: PSX quantitative data layer (2026-11-11)

**Done**
- Copied and adapted the polite fetch core, `DpsSession`, tickers, snapshot writer/verifier and the price loader with their tests
  (`docs/reuse.md`); two `PriceSource` implementations (`psx_dps`, `psxdata`) behind one loader with a fallback policy that never
  fires after a refusal; universe of 29 stocks; indicators (returns 1/5/20, 20-day volatility, ATR(14), RSI(14), SMA20/50 and
  position, volume z-score, 20-day median traded value, 52-week distances, overnight gap, relative strength vs KSE-100, price-limit
  proximity, unadjusted-jump flags) as pure causal functions; price and indicator items; macro items with the as-of rule; snapshot
  CLI; four read-only API endpoints.
- Live comparison of the two sources on 10 tickers (see `docs/data-sources.md`): 20 of 20 fetches ok, identical rows, ENGRO stale,
  prices unadjusted, limit looks like 10 %. Primary `psx_dps`, fallback `psxdata`.
- Real build: 5 tickers (OGDC, HBL, LUCK, FFC, HUBC), 2026-09-12 to 2026-11-11: 582 items (210 price, 210 indicator, 162 macro).

**Not done**
- FRED, yfinance: built, tested with fakes, off, not called live. FRED terms forbid caching (D24).
- Frontend (nothing in Prompt 3's list). No full 29-ticker snapshot (20 tickers never fetched). No real refusal ever happened, so the stop-on-refusal path is tested only with fakes.

**How checked**
- `python -m pytest` in `backend/`: 332 passed, 1 warning (D5) (157 earlier + 175 new). Two earlier test files had one list adjusted (`test_config.py` safe defaults).
- Real runs: `python -m app.data.quant.compare_sources --live` (24 history requests, no refusal) and `python -m app.data.build_snapshot --name verify-5tickers-2026-11 ... --live`
  (582 items; manifest sha256 `01771b68...`); API smoke against that snapshot (200 / 404 / 422 / 503 paths).
- Offline reproducibility: a cache-only rebuild of the same 5 tickers under another name (no `--live`, no network) gave the same 582 items, the same `items_sha256` (`01771b68...`) and identical raw file hashes; the rebuild folder was deleted afterwards.
- Bugs found by tests and fixed: `refresh` served the cache when live was off; the page cache's glob matched its own metadata files. Found in review and fixed: the builder dropped index warnings (manifest showed none for the dropped duplicates), and index items pointed at a company page URL.

### Prompt 3 fix: official global series, verified universe, corporate-action adjustment (2026-11-11)

**Done**
- FRED replaced by Treasury (10 Yr), EIA (Brent) and Fed H.10 (broad dollar) after reading each site's terms (recorded in `docs/data-sources.md`, D27); Cboe VIX skipped
  (terms forbid storing); SBP not used (HTTP 403 to automated fetches). Frankfurter USD/PKR kept with STALE and an explicit age (items and API).
- Dated price limit (`PRICE_LIMIT_SCHEDULE`, 10 % current; older values not guessed; you confirm).
- Corporate actions: clean-ratio back-adjustment ("adjusted by inferred factor") with the raw close kept, point-in-time, and exclusion of windows that cross an
  unexplained break. LUCK 2025-04-28 (-79.51 %) -> factor 5, UBL 2025-06-23 (-50.05 %) -> factor 2.
- Universe checked live (30 symbols, 5 s apart, no refusal): all 29 trade through 2026-11-11 with matching names; ENGRO is ENGROH; 25 stocks kept (five illiquid dropped).
- Snapshot `psx-12m-2026-11`: 25 tickers x 248 price and 248 indicator items each, plus 1,739 macro items (BKTI 248, KSE100 248, OGTI 248, USDPKR 239, USD_BROAD 254, BRENT 252, US10Y 250).

**Not done**
- No fresher official USD/PKR source; yfinance never called; KSE-100 membership not recorded; the Treasury/EIA/Fed/Cboe/SBP terms were read by helper agents, not by you.

**How checked**
- `python -m pytest` in `backend/`: 379 passed, 1 warning (D5) (332 earlier: net +47 after the FRED tests were removed and new ones added: macro parsers and as-of rules for the new series,
  corporate actions on hand-made series including no-look-ahead across a split, dated limit, universe check with a refusal, API age and corporate actions, manifest).
  Earlier tests changed: `test_config.py` (setting names), `test_api_quant.py` / `test_tickers.py` (sector wording, `verified_on`), `quant_helpers.py` (fake macro client).
- Live: universe check (30 history facts and 30 company pages, no refusal); the three new series fetched once (5 requests); the snapshot build (`--live`, one new Frankfurter request).
- Offline reproducibility: a cache-only rebuild gave the same item count (14,139), the same `items_sha256` (`5b136d57cb0a62ed7851d9aaf230ef61e7cf677f4008c994062460caadae4d5d`) and the same raw file hashes.
- Bug found by a test and fixed: moving averages were left in adjusted prices on dates before a later split (now rescaled to the prices printed on that date). Bug found in the live run and fixed:
  the USD/PKR cache entry ignored the requested range.

### Prompt 4a: collect PSX qualitative evidence (2026-11-12)

**Done**
- Step 0 on its own: price-limit schedule from the PSX notice (7.5 % stepping to 10 %, D28); the cached histories fit it (52 moves at 7.5 % before 2024-05-27, 144 at 10 % since 2024-07-22).
- Terms and robots.txt of every source read first (helper agents, 2026-11-12) and recorded in `docs/data-sources.md` and D29: PSX used under D3/D7 (terms forbid robots), Dawn used with a flag, GDELT used with citation; Tribune, Business Recorder, Profit, Mettis, The News and FIPI/LIPI skipped.
- Announcements (with PSX's tab as category), results (EPS, payout, book closure, derived ex-dividend date), Dawn news, GDELT tone; alias matching with the matched alias on each item; de-duplication; as-of tests; snapshot `--qual`; three endpoints; copied `pdf_extract` and `reports` with tests.

**Not done**: see the Handoff block.

**How checked**
- `python -m pytest` in `backend/`: 512 passed (379 earlier + step 0 changes + the new tests). Earlier tests changed: `test_config.py` (price-limit default and one safe default), `test_build_snapshot.py` and `test_corporate_actions.py` (price-limit schedule), `test_schemas.py` (two new tests only).
- Live check once (5 tickers, 2026-10-13 to 2026-11-12): see `docs/data-sources.md`; GDELT 429 stopped that source; the results table needed a second attempt with a longer timeout.
- Offline reproducibility: `build_snapshot --qual` from the cache twice gave 387 items and the same `items_sha256` (`7ed23ddd3ad94f986ae4b803705d33f646a2013fdac9d7f2a7c404d5c08412d0`); a test does the same with fakes, including a build that a source partly refused. API smoke against the real snapshot: 200, 404, 422, 503 paths.
- Bugs found and fixed on the way: a refusal threw away what the source had already collected (GDELT lost four queries); announcement repeats merged different notices three days apart; the stale-feed check counted a future-dated entry as fresh; "Systems Limited" would have matched the word "systems"; the per-source counts in the manifest were taken before merging.

