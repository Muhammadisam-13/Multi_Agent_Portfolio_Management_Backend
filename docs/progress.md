# Progress

## Handoff

- **Status:** Prompt 3 (PSX quantitative data layer) done; next: **Prompt 4a**. Two things need **your decision**: FRED (D24) and
  the daily price limit (default 10 %, from the data; D22).
- **Current prompt:** none in progress (committed as `feat: PSX quantitative data layer with indicators, macro context and snapshots`).
- **Done:** `app/data/fetch/*` (copied polite client, cache, errors, token session), `app/data/tickers.py` + `universe.json` (29 stocks
  with sector, KSE100/BKTI/OGTI), `app/data/quant/{sources,prices,calendar,indicators,items,macro,compare_sources}.py`,
  `app/data/build_snapshot.py`, `app/evidence/{snapshot,reader}.py`, `app/api/quant.py` (`/tickers`, `/tickers/{t}/prices`,
  `/tickers/{t}/indicators`, `/market/context`), settings (`FETCH_*`, `PRICE_SOURCE`, `PRICE_LIMIT_PCT`, `USDPKR_LAG_TRADING_DAYS`,
  `FRED_ENABLED`, `YFINANCE_ENABLED`, `SNAPSHOT_NAME`), `EvidenceItem.values`, decisions D22-D26, docs. Live comparison of the two
  price sources run once; one real 5-ticker build made (`data/snapshots/verify-5tickers-2026-11`, manifest committed).
- **Half-done:** nothing. Not done: FRED (built, off, never called live); yfinance EEM/FM (built, off, never called live);
  announcements, filings, financial results (Prompt 4); Shariah flag; SBP EasyData; a full 29-ticker snapshot (only the 5-ticker
  verification and the 10-ticker cache exist; the cache holds 10 tickers' histories for both sources).
- **Files touched:** see the commit; main ones above plus `.gitignore` (snapshot manifests now committable), `backend/requirements.txt`
  (`psxdata==1.2.0`, `beautifulsoup4`, `lxml`), `backend/.env.example`, `backend/tests/test_config.py` (one assertion list adjusted).
- **Test commands (PowerShell, repo root):** `.venv\Scripts\Activate.ps1; cd backend; python -m pytest; cd ..` and
  `cd frontend; npm run lint; npm run build; cd ..` (frontend untouched in Prompt 3). Build a snapshot (uses the network only with `--live`):
  `cd backend; python -m app.data.build_snapshot --name <name> --tickers-file app/data/universe.json --start 2026-09-12 --end 2026-11-11 [--live]`.
  Serve it: `uvicorn app.main:app --port 8000` (set `SNAPSHOT_NAME` or the newest snapshot is used).
- **Known problems:** FRED terms forbid caching (D24). The USD/PKR series from Frankfurter/SBP ended 2026-10-30 on 2026-11-11 (reported as
  STALE). `PRICE_LIMIT_PCT=10` is inferred from data, not confirmed. Prices are unadjusted; only moves beyond limit + 1 point are
  flagged (LUCK 2025-04-28 -79.5 %, UBL 2025-06-23 -50 %); smaller bonuses and dividends are not detectable. Release lags of the
  weekly FRED series are configured guesses. PSX terms restrict automated retrieval (see `docs/data-sources.md`). The psxdata
  User-Agent override patches a private attribute. The index series BKTI and OGTI start on 2021-10-25. **Only 9 of the 29 universe tickers have ever been fetched; the other 20 (symbols, names, sectors, KSE-100 membership) are unverified, written from memory.** psxdata has never fetched an index. Starlette `httpx` deprecation
  warning and the 8 npm advisories remain. No browser check of the frontend (it was not touched).
- **Exact next step:** Prompt 4a (qualitative data: announcements, news and social loaders and their scoring input; `docs/reuse.md`
  rows for `dps_session`, `announcements`, `results_table`, `pdf_extract`, `reports`). First answer D24 (FRED) and confirm the price
  limit; then read this block, `CLAUDE.md`, `docs/reuse.md`, `docs/data-sources.md`.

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
