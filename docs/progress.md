# Progress

## Handoff

- **Status:** Prompt 5 (evidence store, as-of bundles, context selection, claim matcher) done and committed; next: **Prompt 6** (the bull / bear / judge debate). Commits of this prompt, in order: `fix: card reliability label, Dawn attribution, NeurIPS 2025 reference`,
  `docs: record PSX and Dawn permissions as relayed, limits of use`, `feat: evidence store, as-of bundles and context selection`, then `fix: review points on the evidence store` (summary window, macro age at as_of, matcher limits, 503 on id clash, docs). Still **your decisions / to do**: (1) paste the **exact wording** of the PSX and Dawn emails, the Dawn date and the supervisor's name into `docs/permissions.md`
  (it holds my paraphrase "as relayed"); (2) the D27 points (VIX, SBP, EIA `CONTACT_EMAIL`); (3) the D28 price-limit schedule; (4) every D30 and D33 assumption (half-lives, credibility, thresholds, the 13:00 cutoff, the 20-case rule, the 30-day window, 3,500 tokens, 3 characters per token, the sector-index map); (5) D31: the label rule is applied as written (`rumour_or_opinion` at 1 day comes out `supported`).
- **Current prompt:** none in progress.
- **Done (Prompt 5):** `app/evidence/{index,store,bundle,context,search,claims,attribution}.py`, `app/api/evidence.py` (`GET /tickers/{t}/bundle`, `GET /evidence/{id}`), settings `CONTEXT_BUDGET_TOKENS`, `CONTEXT_CHARS_PER_TOKEN`, `BUNDLE_WINDOW_DAYS`, `PRICE_CONTEXT_DAYS`; `reliability` and `attribution` on signal cards (D31);
  `docs/permissions.md`, D31, D32, D33; "Limits of use" in the README; the NeurIPS reference.
- **Half-done:** nothing. **Not done:** no UI evidence view (so "Source: Dawn" is in the API, the item text and the rendered context, not in a screen); the claim matcher is not wired into a grounding check (Prompt 7); no agent uses the context yet; retrieval gold sets and metrics not copied;
  no snapshot holds raw announcements before 2026-10-13 (the qualitative cache is keyed to 30-day windows; cards cover the history); **no single snapshot has everything**: the default `qual-5tickers-2026-11` has 5 tickers and qualitative items but only the three indices as macro series (no USD/PKR, Brent, US 10-year, broad dollar); `psx-12m-2026-11` has 25 tickers and all series but no qualitative items; snapshots cannot be merged (duplicate ids). Build one 25-ticker snapshot with `--qual --live` (and an `--end` that matches the macro cache or a live macro fetch) when you want both.
- **Files touched:** new `app/evidence/{index,store,bundle,context,search,claims,attribution}.py`, `app/api/evidence.py`, `tests/{evidence_helpers,test_evidence_bundle,test_evidence_context,test_evidence_claims,test_evidence_real,test_api_evidence,test_card_reliability}.py`, `docs/permissions.md`; edits: `app/signals/cards.py`,
  `app/data/qual/{registry,news_rss,backfill}.py`, `app/core/config.py`, `app/main.py`, `.env.example`, `requirements.txt` (`rank_bm25==0.2.2`), `tests/test_config.py` (safe-defaults list), `tests/test_qual_news.py` (the Dawn text now ends with its attribution), docs.
- **Test commands (PowerShell, repo root):** `.venv\Scripts\Activate.ps1; cd backend; python -m pytest; cd ..` (673 passed; 6 read the git-ignored real data and skip without it). A bundle: start the server and open `GET /tickers/OGDC/bundle?as_of=2026-10-30&budget=3500`.
- **Known problems:** every real card is `weak` so far (no `supported` card in the two demo bundles); the real indicator line costs about 200 tokens, so budgets under about 250 can skip it; USD/PKR is missing from a snapshot built for a date range other than the cached one; the Starlette `httpx` warning and the 8 npm advisories remain; the 4b known problems (see the Prompt 4b log) are unchanged.
- **Exact next step:** Prompt 6: read this block, `CLAUDE.md`, `docs/faithfulness.md`, D31 to D33; the agents get `render_context(select_context(build_bundle(store, ticker, as_of), budget, question).items)`, cite ids shown in it, are told `weak` / `no_history` cards are evidence of what happened, never of a direction, and every claim is later checked with `EvidenceIndex.from_bundle(bundle)` and `check_claim`.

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


### Prompt 4b: qualitative scoring, event-study calibration and signal cards (2026-11-12)

**Done**
- Advisor consulted before the design (look-ahead: expected moves at read time from `calibration(as_of)`, rules-only history, effective day everywhere, closed-year backfill windows) and at the end (leak review).
- Announcement backfill for the 25 tickers by calendar year (459 requests, no refusal; 14,369 items, oldest 2012-01-02); the results table cannot be back-filled (one page, about six months).
- Event schema and deterministic classifier with stored rule ids; three scorers (numbers, lexicon, LLM rubric with budget, cache and quote check; LM and FinBERT behind off switches); context fields;
  event study with `calibration(as_of)`; signal cards; daily summary; IC report; daily collection command; three endpoints; docs.

**Not done**: see the Handoff block.

**How checked**
- `python -m pytest` in `backend/`: 592 passed (512 earlier + 80 new). Earlier test changed: `test_config.py` (new safe defaults in the list).
- Look-ahead: a test appends later events and rewrites every later price and gets an identical `calibration(as_of)`; another reads past cards from two stores (with and without later events) and gets identical cards; bundles refuse a card dated after as_of.
- Real runs: backfill (live), five builds of `sig-2026-11-12` (LLM: 6 + 2 calls, then cached answers only; 21,882 tokens in total, confirmed by `data/cache/llm_usage.json`), API smoke on the real store (200 / 404 / 422; calibration as of 2020-06-30 uses 2,450 events vs 8,179 as of 2026-11-12).
- Bugs found and fixed on the way: "UNCONSOLIDATED" contains "CONSOLIDATED" (primary filing pick); the build crashed printing a non-breaking hyphen on the Windows console; 10 of 44 LLM answers were rejected for "..."-shortened quotes (now accepted only if every fragment is in the text, in order);
  results-table cards quoted our own generated title (now no quote for that source); a cache miss of one year skipped a whole ticker in cache-only reads.
- Found by the advisor's final leak review and fixed in a follow-up commit: a later results row could make an earlier "Financial Results" announcement a repeat (forward novelty);
  LLM answers depended on the build date (items left the 45-day window and lost their cached answer); PSX's "REVOKED" / "REVISED" tags, added after posting, were inside 128 scored titles;
  event flags carried run-specific text. After the fixes, stores truncated to 2026-10-28 and 2020-06-30 give the same cards (9,724 and 2,904, ids included), summaries and calibration as the full store.


### Prompt 5: evidence store, as-of bundles, context selection (2026-11-13)

**Done**
- First, three fixes in their own commit: `reliability` (supported / weak / no_history) and `reliability_by_horizon` on every signal card, "Source: Dawn" on Dawn cards and new Dawn items, the NeurIPS 2025 reference (D31). Then the permissions record (`docs/permissions.md`, D32, README "Limits of use", registry and docs wording).
- `EvidenceIndex` / `EvidenceStore`, `build_bundle`, `select_context`, `render_context`, BM25 search, the claim matcher, two API endpoints, settings, docs (D33), reuse map.
- Advisor consulted before the design (snapshot choice, read-time derived items, truncated-store look-ahead test, rendered-line cost, reliability edge cases, matcher normalisation, housekeeping).

**Not done**: see the Handoff block.

**How checked**
- `python -m pytest` in `backend/`: 673 passed (605 earlier + 68 new). Earlier tests changed: `test_config.py` (safe-defaults list, four new names), `test_qual_news.py` (Dawn text ends with its attribution).
- Look-ahead: for five seeded random dates, bundles and renderings from the full synthetic store equal those from a store built with nothing later (cards, summary, price context, series); a calibration for another date is refused by `build_card` (a deliberate leak made the test fail). Real data: OGDC as of 2026-10-30 and 2026-10-20 have no later items and no other tickers, and every id resolves to the same item through the store.
- API tests on synthetic data (200 / 404 / 422 / 503, no look-ahead, nothing fetches or calls a model); real-data renders for OGDC as of 2026-10-30 (default snapshot) and 2025-06-30 (a 25-ticker snapshot built cache-only outside the repo): see D33.
- Bugs found on the way: a date inside a cited id was read as a claimed date; the tone series were reduced to one item instead of one per series; greedy fill can keep a short line while skipping a long, higher-priority one (documented in D33, not a bug).
