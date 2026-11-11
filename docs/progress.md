# Progress

## Handoff

- **Status:** Prompt 3 fix (official global series, verified universe, corporate-action adjustment) done; next: **Prompt 4a**. Still **your
  decisions** (D27): confirm the PSX price limit (10 %, start date 2023-11-11 is only the start of the window we checked) against the PSX
  rulebook; VIX is left out (Cboe forbids storing; ask permissions@cboe.com in writing if you want it); SBP pages refused automated fetches (read
  their terms in a browser); EIA wants a contact in the bot's User-Agent (`CONTACT_EMAIL`, your call) and its Thomson Reuters source is unverified.
- **Current prompt:** none in progress (committed as `fix: official global series, verified universe, corporate-action adjustment`).
- **Done (this fix):** `macro.py` rewritten: Treasury 10 Yr, EIA Brent (xls via `xlrd`), Fed H.10 broad dollar, Frankfurter USD/PKR; FRED code and fixture
  removed (`FRED_ENABLED=false` kept, no effect); each source independent, cached, frozen, one-day / delayed as-of rules (D23, D27); age in item
  values and text, API `/market/context` `series` list. `corporate_actions.py` (clean-ratio back-adjustment, point-in-time), `limits.py` + `PRICE_LIMIT_SCHEDULE`
  (dated), indicators/items/prices updated, `/tickers/{t}/prices` returns `corporate_actions`. `verify_universe.py` and its live run; `universe.json` now 25
  verified stocks (`verified_on`, `name_as_shown`, history facts); snapshot `psx-12m-2026-11` (2025-11-12 to 2026-11-11, 14,139 items: 6,200 price, 6,200
  indicator, 1,739 macro; manifest committed; offline rebuild gave the same `items_sha256` `5b136d57...`).
- **Half-done:** nothing. Not done: yfinance EEM/FM (built, off, never called live); announcements, filings, financial results (Prompt 4); Shariah flag; a fresher
  USD/PKR source (SBP refused); KSE-100 membership of each stock (the PSX page does not show it, so it is not recorded).
- **Files touched:** see the commit. New: `app/data/quant/{corporate_actions,limits,verify_universe}.py`, `tests/test_corporate_actions.py`,
  `tests/test_verify_universe.py`, three fixtures; main edits: `macro.py`, `indicators.py`, `items.py`, `prices.py`, `build_snapshot.py`, `api/quant.py`,
  `tickers.py`, `universe.json`, `core/config.py`, `.env.example`, `requirements.txt` (`xlrd==2.0.2`), docs.
- **Test commands (PowerShell, repo root):** `.venv\Scripts\Activate.ps1; cd backend; python -m pytest; cd ..` (379 passed) and
  `cd frontend; npm run lint; npm run build; cd ..` (frontend untouched). Build a snapshot (network only with `--live`):
  `cd backend; python -m app.data.build_snapshot --name <name> --tickers-file app/data/universe.json --start 2025-11-12 --end 2026-11-11 [--live]`.
  Universe check: `python -m app.data.quant.verify_universe --live --out <file> --extra ENGROH`. Serve: `uvicorn app.main:app --port 8000`.
- **Known problems:** the adjustment factors are inferred from prices, not from a corporate-actions record, and about sixteen drops of 11 to 17 % that are probably
  large cash dividends lose their indicator windows as "not adjusted". The Fed series id and the EIA release schedule (9-day lag) are not verified. The 5 %
  residual, the clean-ratio list and the 100 million PKR liquidity threshold are my choices. The newest USD/PKR rate is 2026-10-30 (12 days old, STALE) and Brent
  2026-11-03. Terms of Treasury, EIA, the Fed, Cboe and SBP were read through helper agents (some pages truncated: marked in `docs/data-sources.md`). PSX terms still
  restrict automated retrieval. Starlette `httpx` deprecation warning and the 8 npm advisories remain. No browser check of the frontend (untouched).
- **Exact next step:** Prompt 4a (qualitative data: announcements, news and social loaders and their scoring input; `docs/reuse.md` rows for `dps_session`,
  `announcements`, `results_table`, `pdf_extract`, `reports`). Read this block, `CLAUDE.md`, `docs/reuse.md`, `docs/data-sources.md`, then D27 in `docs/decisions.md`.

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
