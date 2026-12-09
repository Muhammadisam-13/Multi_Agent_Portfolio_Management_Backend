# Status

## Update 2026-12-03: where the project is, before the FYP-1 Final on 2026-12-10
Written for the docs update of 2026-12-03 from the repo's docs, the code and the Handoff blocks. **Tests were not re-run for this update** (no
virtual environment on the machine used): the counts below are the last recorded runs. Fake models only unless stated.

**What it is.** Ikhlaas (formerly Mizan): a PSX portfolio app with an AI decision-support part and a faithfulness evaluation part. FYP-1 Mid was
held on 2026-10-16; **the FYP-1 Final is on 2026-12-10.**

**Where the code is.**
1. This repo: `mizan/` (retrieval, fetchers, snapshots, BM25, `LLM` interface, `ask()`), `api/` (FastAPI, port 8000) and `trader/` (FaithfulTrader,
   brought in with its history by `git subtree add`, D19; its own API on port 8001 and a Next.js UI). Guide: `docs/integration.md`.
2. The Flutter app is a separate repo (`shahzeb4444/Multi-Agent-Portfolio-Management`). It is not in this repo, so nothing about it is checked here;
   what is written about it comes from the project notes (`docs/integration.md`).

**Done and tested (last recorded runs, 2026-12-01, fakes only).** Mizan 448 passed, 2 skipped; `trader/backend` 1,055 passed, 6 skipped
(`trader/docs/progress.md`, Handoff).
- Retrieval layer: fetchers, snapshots with committed manifests, as-of bundles (no look-ahead, ticker isolation), plain and normalized BM25,
  context selector, two gold sets (normalized BM25 recall@5 / MRR 0.87/0.86 and 0.78/0.74 on `demo-v3`, D15; labels written by the assistant, not reviewed).
- Mizan API endpoints 1 to 8 (`docs/api.md`, matches the routes in `api/main.py`).
- FaithfulTrader (`trader/`): debate (bull, bear, judge) and a faithfulness layer of up to five checks (grounding, alignment, decision, consistency, flip;
  consistency and flip only at level L2; `trader/docs/faithfulness.md`), plus the evidence store, portfolio builder, outcome tracker, a Next.js UI and a `testkit/`.
- The bridge (`trader/backend/app/bridge/mizan.py`): with `EVIDENCE_SOURCE=mizan` the debate reads a Mizan snapshot, and with
  `DEBATE_QUESTION_RANKER=mizan_normalized` it uses Mizan's normalized BM25.

**Not done (plainly).**
- **No run on a real Qwen3-8B on the lab GPU.** The exact next step in the Handoff: one debate with `EVIDENCE_SOURCE=mizan LLM_PROVIDER=ollama
  LLM_MODEL=qwen3:8b`, recording tokens, seconds and whether the prompts fit the context. `POST /ask` on a real model failed once on 2026-10-16
  (reply cut off); the fix has not been re-run. The mid demo used a 4B model (D12).
- No run on the real `demo-v3` snapshot through the bridge, and the testkit has not been run on a real model, so **no accuracy claim exists**.
- The stored debates are three real runs made with older (v1) prompts. Fees, lot size and tick, and many of FaithfulTrader's own defaults
  (D34 to D38 there) are marked TO CONFIRM in `trader/docs/progress.md`.
- Duplicate code inside `trader/` (fetcher, Ollama client, BM25) is not merged; there are two APIs on two ports because they pin different FastAPI and
  Pydantic versions (D19).
- Flutter side: per the project notes it has not been run in a browser or against the real Supabase project and its manual checklist is not run yet
  (not checked from this repo).

**Constraints that still hold.** PSX and Dawn gave written permission by email, relayed by the team lead (`trader/docs/permissions.md`); the wording does
not cover redistributing raw data, and the app is not to be made public for now. So it stays a private demo, raw data and snapshots stay out of git (only
manifests are committed), and the API has no authentication and must not be exposed publicly (D21).

**Data layer, decided 2026-12-01 (D23).** One central Postgres database for market evidence, run by Isam on a server he manages, with a refresh
schedule he controls; teammates read through the API or a database URL instead of copying data. It partly supersedes D16 and D17 (the zip is no
longer handed out) and the "only on the GPU box" part of D21. Market evidence (Isam's server) and user data (the Flutter app's Supabase Postgres) stay
separate. **Update 2026-12-06: the first part is built, tested with fakes only.** The `evidence` schema, the roles `mizan_writer` and `mizan_reader`
(`scripts/setup_supabase_evidence.py`; the schema is not in the Data API's exposed schemas, checked by hand), the tables `evidence.snapshots` and
`evidence.items` (`docs/evidence-schema.md`), the loader `scripts/load_snapshot_to_db.py` and an optional `SnapshotStore.from_database`. `demo-v3`
(976 items) was loaded and read back: same item count and same `bundle()` result as the files for OGDC. The API still serves from the jsonl files unless
`MIZAN_EVIDENCE_SOURCE=database`; `trader/` still uses SQLite unless `DATABASE_URL` is set. Mizan tests: 480 passed, 2 skipped (fake database, no
network). Not checked: the API run with `MIZAN_EVIDENCE_SOURCE=database`, and a teammate connecting with the reader URL.
**Update 2026-12-07: centralised.** Added `evidence.prices` (16,895 rows: FFC, HBL, HUBC, OGDC 2,479 each, LUCK 2,474, SYS 2,466,
2016-10-13 to 2026-10-13; ENGRO 2,039, to 2025-01-03, dropped ticker, D18) and its loader `scripts/load_prices_to_db.py`; `/prices` and the trader
bridge read the database. Checked on the real database **with the writer URL**: `/health` (`evidence_source: database`), the OGDC bundle for
2026-09-08 (129 items) and OGDC prices gave the same bundle and rows as the files; with `data/` renamed away and only the git-tracked
`ticker_names.json` put back, all three still worked and the trader bridge loaded `demo-v3` from the database. With `data/` completely empty, `/health`
is `degraded` and the other two answer 503, because the ticker list is a (committed) file. A database price request took about 2 s. Tests: Mizan 489
passed, 2 skipped; `trader/backend` 1,057 passed, 6 skipped. Not checked: the reader URL, a teammate's machine, a debate with a real model.
Later on 2026-12-07: the loaders read `MIZAN_WRITER_DATABASE_URL`; `MIZAN_DATABASE_URL` is the reader, and the Mizan API now reads it and
`MIZAN_EVIDENCE_SOURCE` from the root `.env`. Tests: Mizan 493 passed, 2 skipped; `trader/backend` 1,057 passed, 6 skipped. Then checked with the API
configured from `.env` only: `/health` `evidence_source: database`, the OGDC bundle for 2026-09-08 (129 items) and OGDC prices (63 rows); INSERT,
UPDATE, DELETE and CREATE TABLE as `mizan_reader` were refused (sqlstate 42501). Still not checked: a teammate's machine.
Price cache (2026-12-07): each ticker's full history is held in memory (`MIZAN_PRICE_CACHE_TTL_S`, default 3600), read over one pooled
connection and warmed at startup; the trader store is now loaded at trader startup. Measured once from the dev laptop: OGDC prices 6 to 52 ms warm,
627 to 763 ms for an uncached read on the pooled connection (before: 1.2 to 1.8 s every time); the API's price warm-up added 4.2 s to startup. Newly
loaded prices show after the TTL or a restart. Tests: Mizan 497 passed, 2 skipped; `trader/backend` 1,059 passed, 6 skipped.
**Prices updater (2026-12-08).** `scripts/update_prices.py` appends daily prices of the KSE-100 to `evidence.prices`: the list comes from
`psxdata.indices("KSE100")` with PSX's ex-dividend `XD` marker removed (SNGPXD, THCCLXD on that day) and is kept in the git-ignored
`data/kse100.json` (re-fetched only with `--refresh-list`). Per ticker it fetches the whole history with the existing throttled psxdata fetcher
(5 s between requests, no extra retries) and adds only rows newer than the ticker's newest stored date. It never updates or deletes, and it does not
write the local price cache. Overlapping rows are compared, and differences are counted, never written. Today's row waits until 18:00 PKT.
A failed ticker is logged with its error type only. A PSX refusal stops the run, and more than 5 failures give exit code 1. No schedule exists.
26 tests with a fake PSX and a fake table.
What reads `evidence.prices` (checked in the code): only the Mizan API's `/tickers/{t}/prices` in database mode. `POST /ask` and the debate's price,
IND, BASERATE and PXCTX items come from the frozen snapshot (`demo-v3` through the bridge, or the trader's own snapshot by default). So the default
as_of of `/ask` and of the debate stays the snapshot's newest date (2026-10-12), and their data still ends there. The API serves only the 6 tickers in
`data/ticker_names.json` (unchanged), so the 94 new tickers are in the database but not reachable through the API yet.
Live runs on 2026-12-08 (PSX did not refuse any request): first the 6 existing tickers plus SNGP, THCCL, ENGROH, NOVENTRA and TPLRF1, which added 10,741 rows
(39 per existing ticker, to 2026-12-08; new tickers got their full history, TPLRF1 only from 2024-05-20) in 68 s, +1.65 MB. Then all 100,
which added 202,940 rows in 556 s, +28.17 MB. The 11 already-updated tickers added 0 rows on that rerun. `evidence.prices` now holds 230,576 rows for 101
tickers (ENGRO stays, to 2025-01-03), 32.1 MB. No stored row differed from PSX (open, high, low, close, volume, anomaly flag). Safety check
before and after both runs: the hashes of the stored rows up to 2026-10-13 (with `source` and `fetched_at`) of the 7 earlier tickers are identical.
`POST /ask` for OGDC at 2026-09-08 (fake model: same evidence, same prompt, same response) and `/tickers/OGDC/prices?as_of=2026-10-12` (63 rows)
are identical. Without `as_of`, `/prices` now ends at 2026-12-08. Not checked: a teammate's machine, the trader bridge with the database on this
machine (its settings here use its own snapshot).
**Snapshot demo-v4 (2026-12-08).** It covers the same 6 tickers over 2026-04-13 to 2026-12-08. It is loaded into the database next to `demo-v3`, which is
unchanged, and nothing is pointed at it yet. Built with the `demo-v3` recipe (a rebuild of `demo-v3` from the caches gives its committed hash):
`--announcements --reports --report-chunks 6 --live`, plus the new `build_snapshot --prices-from database`, which takes the price items from
`evidence.prices` instead of the local price cache (that cache stops at 2026-10-13 and was not read or written). Live requests to PSX: the results page, 6
announcement lists and 55 new PDFs (70.8 MB; the 109 cached PDFs were reused); 419 s; none refused.
Items: 976 -> 1,331. Announcements 131 -> 194 (63 new; 31 of them image-only, title only, no OCR (D9); 8 with no document). Image-only in total:
45 -> 76. Report chunks 60 -> 82, presentation chunks 24 -> 51, prices 738 -> 978 (163 days per ticker).
financial_results 23 -> 26 (OGDC 4 -> 5, FFC 3 -> 4, HUBC 4 -> 5, the others 4 -> 4).
**The results table no longer reaches back to April.** PSX's page now covers 2026-06-08 to 2026-12-08, so the 12 April–May results items of
`demo-v3` are not in `demo-v4`. They are the only `demo-v3` items missing; the other 964 are byte-identical, including all 738 price items.
Verified: manifest hash, no item after 2026-12-08, unique ids, every item one of the 6 tickers (no MACRO). After loading, the copy read back from the
database matches its hash.
Pins: with the pins unchanged, the Mizan API `/health` and the trader configured as in `docs/integration.md` (`MIZAN_SNAPSHOT_NAME=demo-v3`) still
report `demo-v3`. A trader with `EVIDENCE_SOURCE=mizan`, database mode and an **empty** `MIZAN_SNAPSHOT_NAME` now picks `demo-v4` (the newest by
`created_utc`) at its next start. This was checked with that configuration. On this machine the trader is configured for its own snapshots, which are
manifest-only here, so its `/health` names no snapshot. Under `demo-v4` the default as_of of `/ask`, the bundle and the debate would be 2026-12-08.
**Planning measurements for demo-v5 (2026-12-08, nothing built or loaded).** For 5 new KSE-100 tickers, the announcement lists and PDFs for 2026-04-13
to 2026-12-08 were fetched into the git-ignored cache. PSX refused nothing.

| Ticker | Announcements | PDFs | MB | Image-only | Chunks | Results | Requests | Seconds |
|---|---|---|---|---|---|---|---|---|
| SNGP | 29 | 27 | 32.0 | 13 | 5 | 3 | 29 | 171 |
| ENGROH | 78 | 73 | 94.1 | 4 | 24 | 7 | 75 | 400 |
| MEBL | 33 | 33 | 41.2 | 23 | 18 | 7 | 35 | 297 |
| PPL | 48 | 46 | 73.6 | 13 | 24 | 9 | 47 | 348 |
| PGLC | 23 | 21 | 74.4 | 16 | 14 | 3 | 23 | 505 |

PPL's requests and seconds were rebuilt from cache timestamps. PGLC is the smallest KSE-100 member by market cap. Results come from both cached results pages
(2026-10-13 and 2026-12-08) and reach April. Company names come from `psxdata.symbols()`, which names all 94 new tickers. 90 of them match the
results page exactly; GAL is spelled differently there, and KEL, NOVENTRA and PSEL have no row on either page. One filing (PPL, 2026-09-15) differs between
the two pages (PSX corrected the book-closure dates), so a merge must let the newer page win.
Estimates for all 94 new tickers, with price items from `evidence.prices` included:
- (a) results and announcement titles only: about 115 requests, 10 min, 21,200 items, +8 MB.
- (b) with all PDFs: about 3,900 requests, 9 h, 5.9 GB downloaded into the OneDrive folder, 22,800 items, +15 MB.
- (c) PDFs for a shortlist of 15: about 715 requests, 1.6 h, 0.95 GB, 21,400 items, +9 MB.
The database uses 46.4 MB of the 500 MB Free limit, so it is not the constraint.
**Snapshot demo-v5 (2026-12-08), option (a): built and loaded, nothing points at it.** It covers the KSE-100 (100 tickers), 2026-04-13 to 2026-12-08:
19,754 items (16,298 price, 2,735 announcement, 463 financial_results, 40 corporate_notice, 126 report and 92 presentation chunks).
New `build_snapshot` options, all off by default:
- `--all-results-pages` merges every cached copy of the results page, so the April–May results are back. Where a filing differs between copies, the
  newest copy wins (only PPL 2026-09-15). Nothing dated after `--end` is kept.
- `--cached-pdfs-only` downloads no PDF. The 6 `demo-v4` tickers and the 5 measured ones keep their text; 1,954 announcements of the other 89 are
  title only, and 376 of them list no document.
- `--names-file data/kse100_names.json` maps company names to tickers. The file is made by `scripts/make_kse100_names.py`: the 6 existing entries
  as in `ticker_names.json` (unchanged), psxdata names for the rest, plus GAL's results-page spelling.
Results exist for 96 tickers (none for HGFA, which has only a notice, and for KEL, NOVENTRA, PSEL); NOVENTRA has no announcement in the window.
Live requests: about 90 announcement lists, 586 s, none refused, no PDF downloaded.
Verified: manifest hash; no item outside 2026-04-13..2026-12-08; unique ids; every item one of the 100 tickers. All 976 `demo-v3` and all 1,331
`demo-v4` items are in it byte-identical. After loading, the copy read back from the database matches its hash. The database is now 53.4 MB of 500.
Rebuilding `demo-v3` from the caches now needs `--all-results-pages`, because the newest cached results page no longer reaches April; with it the
committed hash comes back. `demo-v4` rebuilds unchanged without it.
The trader's bridge refused the new type `corporate_notice`; it is now mapped to `filing` (`trader/`, 1 test). After that the trader loads `demo-v5`
from files in 7.5 s (`demo-v4`: 0.4 s).
Pins: the Mizan API `/health` and the trader pinned to `demo-v3` still report `demo-v3`. An unpinned trader in database mode now picks `demo-v5`.
To try it on the Mizan API, set `MIZAN_SNAPSHOT=demo-v5` and `MIZAN_TICKERS_FILE=data/kse100_names.json` (checked in-process, nothing persisted):
startup 6.8 s, 100 tickers with data, PPL and GAL bundles and prices served, and the OGDC bundle for 2026-09-08 still 129 items. The trader still accepts
only the 25 tickers of its `universe.json`.
Open: vector database (pgvector or none), the refresh schedule, SBP/macro data. Details in D23.
Re-running an old debate after a data refresh may see different data (`debate_runs.bundle_hash` shows it); runs made weeks apart have data drift as a
possible confound.
**Advisor B1 (2026-12-09, branch `feature/advisor`, Shahzeb's advisor plan in `trader/docs/advisor/`).** In database mode the trader's portfolio builder
now reads daily prices from `evidence.prices` (all 100 `demo-v5` tickers plus `universe.json`) through `DbPrices` and its memory cache; files stay the
default. New: scoring universe (>= 250 trading days up to as_of), debate universe (the trader's 25), `can_debate`, `evidence_depth`, lot size marked
"assumed". Mizan gained `DbPrices.has()` (1 test). Tests (fakes only): Mizan 550 passed, 2 skipped; `trader/backend` 1,128 passed, 7 skipped. One read-only
run on `demo-v5`: scoring universe 100, of the 25 debatable stocks 10 have document text and 15 titles only. Follow-up the same day: `/suggest`'s new
debates read the Mizan store, and a stored debate run is reused only when its `bundle_hash` matches the current evidence (`trader/backend` 1,137 passed,
7 skipped); the 29 reusable stored runs (made on `demo-v3`) all match under `demo-v5`. Then a run made with a question is no longer reused by
`/suggest` (it runs the plain debate): 3 of the 29 are now skipped (`trader/backend` 1,140 passed, 7 skipped). Map and limits:
`trader/docs/advisor/advisor-data-map.md`.
**Advisor B2 (2026-12-09, branch `feature/advisor`), code only, synthetic fixtures only.** In `trader/backend/app/advisor/`: stock scorecards from
prices (risk, liquidity and trend metrics, percentiles within the scoring universe computed once per as_of, an evidence-style item
`<TICKER>-SCORE-<as_of>` per stock kept in memory), a correlation-group proxy for sectors (labelled a proxy), five goals with family weights and
portfolio risk bands as settings (starting values, team to confirm; D44 in `trader/docs/decisions.md`), and `trader/backend/scripts/advisor_ic.py`
(information coefficient, run on a random fixture only). Not run on `demo-v5` or the database; no IC on real prices. 100-stock scorebook 0.34 to 0.42 s
on synthetic data. Tests: Mizan 550 passed, 2 skipped; `trader/backend` 1,190 passed, 7 skipped. Method: `trader/docs/advisor/advisor-scorecard.md`.
**Advisor B2b (2026-12-09, branch `feature/advisor`), one read-only calibration run on `evidence.prices`.** `trader/backend/scripts/advisor_calibration.py`
made one read-only query (100 KSE-100 tickers, 7.3 s) and printed only counts and aggregates. At 2026-12-08, 100 stocks scored in 0.45 s; the median
stock's 250-day volatility was 39 %. The stock-level Stability filter passed 0 / 2 / 11 of 100 stocks (conservative / moderate / aggressive), so B3 should
not rely on it yet. Last-year risk of a minimum-variance portfolio of the 25 debatable stocks was 21.6 % volatility. The default portfolio risk bands were
recalibrated to the reference portfolios' rolling risk range (settings only, D45 in `trader/docs/decisions.md`). The sector proxy put 62 of 100 stocks in
one group; it is not changed. Monthly IC 0.06 to 0.07 over 109 months, with survivorship; nothing was tuned on it. Tests (fakes only): Mizan 550 passed,
2 skipped; `trader/backend` 1,203 passed, 7 skipped. Details: `trader/docs/advisor/advisor-calibration.md`.
**Advisor B2c (2026-12-09, branch `feature/advisor`), code plus one read-only run on `evidence.prices` (D46 in `trader/docs/decisions.md`).**
Stability and Preserve now keep the lowest third / half / two thirds of the scoring universe by 250-day volatility or 1-year drawdown, instead of
comparing a stock with a portfolio band. The sector proxy now clusters returns with the universe's equal-weight daily return removed, with a cap
of 20 % of the stocks per group (threshold raised if needed, recorded). On real prices at three dates, 34 / 50 / 67 of 100 stocks pass each filter.
Of the 25 debatable, at least 9 pass every goal and level, so no fallback was needed. The proxy's largest group fell from 62 to 3 to 5 stocks, the
cap was never reached, and only 11 to 16 stocks are grouped at the 0.5 threshold (banks not grouped). Proposals for that are in the doc, not
implemented. No IC computed; nothing tuned on returns. Tests (fakes only): Mizan 550 passed, 2 skipped; `trader/backend` 1,222 passed, 7 skipped.
Details: `trader/docs/advisor/advisor-calibration.md` section 9.
**Proxy threshold and Advisor B3a (2026-12-09, branch `feature/advisor`), settings plus code only, synthetic prices only (D47 in
`trader/docs/decisions.md`).** The sector-proxy threshold default is now 0.3 (was 0.5; a settings change, measured only in B2c's sensitivity table:
44 to 45 of 100 stocks grouped, largest group 7 to 10). `trader/backend/app/advisor/starter.py` builds a starter portfolio from code only (no model,
no route, no debate): screens, goal filter, debatable stocks only, a correlation and proxy-group cap, a number of stocks set by the amount
(minimum position PKR 25,000, team to confirm), minimum-variance weights with the level's cap and cash reserve, whole lots with fees (cash exact
in paisa), beginner tranches, debate-view swaps, risk band, an 80 % bootstrap range and safer / riskier variants. Not run on `demo-v5` or the
database. Tests (fakes only): Mizan 550 passed, 2 skipped; `trader/backend` 1,269 passed, 7 skipped. Rules: `trader/docs/advisor/advisor-starter.md`.
**Advisor B3a2 (2026-12-09, branch `feature/advisor`): one read-only check of the starter on real prices; no code, setting or threshold changed.**
`trader/backend/scripts/advisor_starter_check.py` ran `build_starter` for 13 requests at as_of 2026-12-08 with no debate views: PKR 100,000 /
1,000,000 / 5,000,000 at each level for the balanced goal, plus growth, income, stability and preserve at 1,000,000 moderate.
- Data: prices from `evidence.prices` to 2026-12-08 and the `demo-v5` items (hash checked), read on one database connection, counted and set
  read-only. Only counts and numbers were printed.
- No plan was empty or had one stock; the smallest has 3 stocks at PKR 100,000. Candidates: 19 to 21 of the 25 debatable stocks (14 for
  stability and preserve).
- Found:
  - The bonus / split screen removes POL and three banks.
  - In 7 runs, minimum variance gives some picks zero weight (shown as "one lot does not fit").
  - Aggressive plans come out less risky than moderate ones and below their band.
  - Conservative invests at most half the amount.
  - About 10.5 s per plan, mostly indicators recomputed over 10-year histories.
- Proposals only. Tests (fakes only): Mizan 550 passed, 2 skipped; `trader/backend` 1,272 passed, 7 skipped. Results:
  `trader/docs/advisor/advisor-starter-real.md`.

**Advisor D48 (2026-12-09, branch `feature/advisor`): Shahzeb's decisions on the starter, then a second read-only run.** D48 in
`trader/docs/decisions.md`.
- **Code.**
  - A pick under the PKR 25,000 minimum position after weighting is dropped, with the cause named, and replaced.
  - Weights by level. The decided option (inverse volatility at aggressive) failed its ordering test on synthetic prices once conservative held 8
    stocks, so the decided fallback, a blend with 100 / 50 / 0 % minimum variance, is the default.
  - Conservative holds up to 8 stocks in the starter, and uninvested cash is shown first with its reason.
  - Indicators are computed once per as_of.
  - For stability and preserve, a plan above its band is replaced by the safer plan when that plan fits the requested band.
- **One read-only run** on `evidence.prices` to 2026-12-08 and `demo-v5` (one connection, 15 requests):
  - Volatility is now ordered by level, but moderate is 0.52 points above its band.
  - Built in memory on the same data, the decided option alone has all three levels fitting, so the choice is open.
  - No pick is under the minimum position. Stability is still above its band (the safer plan does not fit).
  - 0.13-0.88 s per plan, but 10.4 s for the first plan of an as_of.
  - The four bonus / split breaks were not shown to be dividends, so the screen is unchanged.
- **Tests (fakes only):** Mizan 550 passed, 2 skipped; `trader/backend` 1,308 passed, 7 skipped, 1 xfailed.
- **Results:** `trader/docs/advisor/advisor-starter-real.md` section 7.

**Advisor B3b and D49 (2026-12-09, branch `feature/advisor`): the starter route, code and fakes only.** D49 in `trader/docs/decisions.md`; route
in `trader/docs/advisor/advisor-starter-api.md`.
- **Step 0 (D49, confirmed by Shahzeb).**
  - P2 is the default weighting again (minimum variance at conservative and moderate, inverse volatility at aggressive); the blend is an option.
  - A plan above its band, at any level, is retried once with the same picks scaled to 95 % of the band's edges, the rest in cash. If it is still
    above, it is marked not recommended with a plain warning, and the safer plan is shown if it fits the requested band.
  - The newest as_of is warmed in the background when the trader API starts.
- **Route.** `POST /advise/starter` answers from code at once and returns a job. `GET /advise/jobs/{id}` gives the status and the advice.
  - The job uses stored debate runs first (`/suggest`'s reuse rule), then at most 3 new debates at L1.
  - It builds the plan again with the views. Picks that go down, are contested, abstain or are under 0.4 are swapped, with reasons. The advice
    lists debated and not-debated picks, and the code picks that left without a swap.
  - It writes one explanation, checked by code (numbers, dates, ids, wording), with a template fallback (`explanation_source`).
- **Flutter fixtures.** Recorded from the real service on a synthetic snapshot with a scripted fake model; written to the Flutter repo's
  `test/fixtures/advisor/` (not committed there).
- **Measured (synthetic, real shape, 100 x 2,479 days):** first plan 2.86 s cold, 0.15 s after a 3.11 s warm-up.
- **Not checked:** anything on real prices, the database or a real model (no read was allowed); the warm-up time on real data.
- **Tests (fakes only):** Mizan 550 passed, 2 skipped; `trader/backend` 1,380 passed, 7 skipped, 4 xfailed.

**Advisor B3c (2026-12-09, branch `feature/advisor`): one read-only check of the B3b starter code on real prices; the debate stage stubbed.**
`trader/backend/scripts/advisor_starter_check.py --database --snapshot demo-v5 --warm --advice` ran 15 requests at 2026-12-08 (the 13 usual plus
PKR 500,000 and 10,000,000 balanced moderate) through the route's two stages as functions, with no model, no stored runs, no new debate and the
template explanation.
- Data: prices from `evidence.prices` to 2026-12-08 and the `demo-v5` items (hash checked), one database connection set read-only; counts and
  numbers only were printed.
- Time: warm-up 11.11 s; first plan after it 0.16 s; later plans 0.14 to 1.17 s; none over 3 s.
- Retry: one plan was above its band (1m moderate stability, 22.79 %), retried to 19.47 % (fits, 13.08 % held in cash). None was not recommended, none
  was promoted to a safer plan, none was above its band without a retry. `left_plan` empty in all 15 (no debate views, so it tests nothing).
- Invested: conservative about 60 % at 1m and 5m, moderate about 90 %, aggressive about 95 %. The template explanation passed its check in 15 of 15.
- Changed: only the script's `--advice` option (1 test). Tests (fakes only): Mizan 550 passed, 2 skipped; `trader/backend` 1,381 passed, 7 skipped,
  4 xfailed. Details: `trader/docs/advisor/advisor-starter-real.md` section 8.
- Not checked: the HTTP route and job manager on real data, any debate views (swaps, a real `left_plan`, promotion), a real model, other dates.

**Advisor B4 (2026-12-09, branch `feature/advisor`): Q2 Analysis as an advisor, `POST /advise/stock`; code and fakes only.** D50 in
`trader/docs/decisions.md`; rules and route in `trader/docs/advisor/advisor-stock.md`.
- **B4a, pure code (`build_stock`).** The rules table of `advisor-plan.md` section 4. The stock's debate gives a row (confident down, confident
  up, or weak), and each row has its options: exit and split into 2, sell half and move, keep with an ATR stop, trim to the cap, move 10 % to the
  least-correlated candidate, add up to the cap.
  - A full sale needs a confident faithful down or a rule breach (liquidity).
  - Candidates come from the scoring universe, the screens, the goal, low correlation with the holdings, the top 5 and debatable only.
  - Each option shows trades with lots and fees, new weights, the band label (with D49's retry), the 80 % range, the chance of loss, and the
    debate and scorecard ids.
  - Waiting and above-band options are never recommended. The counterfactual rebuilds the options with the debate removed and flipped.
- **B4b, the route.** The code answer comes at once, plus a job. The job debates the stock and up to 2 candidates at L2: stored runs first
  (`bundle_hash` match, no question), at most 3 new ones. Then it rebuilds the options and writes one checked explanation, with a template
  fallback. Seconds per stage are logged. 9 Flutter fixtures were recorded with a scripted fake model and written to the Flutter repo
  (not committed there).
- **Tests (fakes only):** Mizan 550 passed, 2 skipped; `trader/backend` 1,453 passed, 7 skipped, 4 xfailed.
- **Not checked:** anything on real prices, the database or a real model; the L2 debate's time on a real model; how many destinations the literal
  candidate order leaves on `demo-v5`.

**Advisor B5 (2026-12-09, branch `feature/advisor`): Q3, the portfolio advisor, `POST /advise/portfolio`; code and fakes only.** D51 and D52 in
`trader/docs/decisions.md`; rules and route in `trader/docs/advisor/advisor-portfolio.md`.
- **Step 0 (D51).** `ADVISOR_STOCK_DEBATABLE_FIRST` is now true by default: Q2's candidates are filtered to debatable stocks before the top 5.
- **B5a, pure code (`build_portfolio`).** Every holding is checked by code: weight against the cap, share of the portfolio's risk, correlated
  pairs (the pairwise cap is the main guard; the sector proxy is shown as a proxy only), goal fit, stored debate, evidence depth. Only flagged
  holdings need attention.
  - Three candidate portfolios (minimal change, balanced, goal-focused) under a turnover limit of 30 % of equity, buys and sales together.
  - A stock is bought only on a passing debate and never if it cannot be debated. A full sale needs a confident faithful 'down' or a rule breach.
  - Trades still waiting for a debate are ranked by size, marked "not yet fully checked" and left out.
  - Each candidate shows trades, fees, new weights, the band label (with D49's retry), the 80 % range, the chance of a loss and the ids.
  - The recommendation does no harm; a counterfactual rebuilds it without the holdings' debates and with them flipped.
- **B5b, the route.** With an intake field missing, the questions come back with no job and no model call. Otherwise the code answer comes at once,
  plus a job:
  - the holdings' stored runs only (a holding is never debated anew to review it);
  - then at most K new debates of the trades, largest first, stored runs first (K = 3 interactive, 8 deep);
  - then the review again and one checked explanation with a template fallback.
  `POST /advise/portfolio/{id}/check` ("check these too") debates the rest with the deep cap. Seconds per stage are logged. 11 Flutter fixtures were
  recorded with a scripted fake model and written to the Flutter repo (not committed there).
- **Measured (synthetic):** code answer about 0.2 s for 3 and for 50 holdings; 5 and 50 holdings both needed exactly K = 3 new debates.
- **Tests (fakes only):** Mizan 550 passed, 2 skipped; `trader/backend` 1,540 passed, 7 skipped, 4 xfailed.
- **Not checked:** anything on real prices, the database or a real model; the time of K L2 debates on a real model. Counting new cash in the
  turnover limit (so a large top-up is invested over more than one review) is a D52 choice to confirm.

**Advisor B6 (2026-12-09, branch `feature/advisor`): the smoke script `trader/backend/scripts/advisor_smoke.py`; synthetic data and fakes only.**
- Runs the starter, Q2 and Q3 through the real routes (TestClient) with `FakeLLM` on the synthetic snapshot; prints seconds per stage, a PASS / FAIL / SKIP
  line per rule (no look-ahead, ticker isolation, a stock that can't be debated is never bought, do no harm, the debate cap, turnover, a plan above its band
  never recommended, the explanation check and its template fallback, risk ordering) and one summary line; exit 1 on any failure. Synthetic run: 9 pass, 0 fail,
  12 to 15 s.
- Found: risk ordering is **not** ordered on the 14-stock snapshot (13.71 / 12.98 / 16.13 %), the known P2 limit (D48, D49); the script checks it on the
  40-stock fixture (ordered) and prints the 14-stock result as a note. The "above its band" rule prints SKIP when no plan is above its band.
- Not checked: `--database` (built, read-only, code stages only, **not run**); anything on real prices, the database or a real model.
- Tests (fakes only): Mizan 550 passed, 2 skipped; `trader/backend` 1,542 passed, 7 skipped, 4 xfailed.

**RAG plan.** `docs/rag-plan.md` was written on 2026-10-20, before FaithfulTrader and D23; its vector-database and "index only on the GPU box" parts
are under review. The three-way post-mid split is D22.

**To confirm (Isam).** Final-evaluation rubric (only the mid rubric is in the repo); names of the two post-mid teammates (still `[name]`) and supervisor
feedback from the mid; whether to rewrite git history to drop the 30 removed screenshots before the first push (`trader/docs/final-review.md`);
fees, lot size, tick and the other TO CONFIRM defaults; the "reviewed / changed" column of the AI usage log.

## Update 2026-12-01: FaithfulTrader integrated (D19; merged into `main` as PR #2, `ed94519`)
- `trader/` holds FaithfulTrader (debate, faithfulness layer, portfolio builder, testkit, Next.js UI) with its history; a bridge lets
  it run on Mizan snapshots and use Mizan's BM25. Guide and limits: `docs/integration.md`.
- **Checked with fakes only:** Mizan `pytest` 448 passed, 2 skipped; `trader/backend` `pytest` 1,055 passed, 6 skipped. Both APIs started once
  with uvicorn on a synthetic snapshot.
- **Not done:** no real model run (Qwen3-8B on the lab GPU is still unmeasured), no run on real snapshot data, duplicate code in `trader/`
  not merged.

# Older status (written 2026-10-20 after the FYP-1 mid; sections from 2026-10-15 follow). Superseded where it disagrees with the sections above.

Written by Claude Code from the repository and test runs on 2026-10-15; Isam to correct anything that is out of date.
Nothing here is marked done unless it exists in the repo and is tested. Current scope: CLAUDE.md and decision D22 (drafted as D19; the mid scope,
D6/D10, is in `docs/archive/mid-and-next-plan.md`).

## Next iteration (from 2026-10-20, decision D22)
Re-checked 2026-10-20 on this branch: `pytest -q` gives 448 passed, 2 skipped. Nothing in this section is started yet.

| Owner | Work | Plan | Next steps |
|---|---|---|---|
| Isam | Retrieval-augmented generation (RAG) over the as-of bundle | `docs/rag-plan.md` | in this order (D20): 1. `POST /ask` working on the real model (Mac 4B, then the 8B on the GPU box); 2. context-length test at `num_ctx` 8k/16k with VRAM and latency (proposal; default stays 4096 until agreed with the benchmarking teammate); 3. gold-set baseline (labels reviewed); 4. price-row compression; 5. hybrid search (BM25 + local embeddings, numpy index per snapshot); 6. chunking of cut-off and long announcements; then stance and API changes |
| Teammate **[name]** | TradingView-style price chart view in the Flutter app | (Flutter repo) | uses `GET /tickers/{ticker}/prices?start=&end=` (exists, `docs/api.md`); cached prices end at 2026-10-13 (D16) |
| Teammate **[name]** | Latency and comparison of local models (sizes, quantisations) on our hardware | `docs/model-benchmarks.md` (not created yet) | use the `LLM` interface and the fixed RAG test questions; record model tag and quantisation for every number |

Shared backend (D21): the API is to run on the GPU box, reached over the LAN or Tailscale; not set up yet.
Open: OCR for image-only announcements (revisit D9); the two teammates' names; whether `stance` is added to the `/ask` response (agree with the frontend teammate); which model is fixed
for the faithfulness experiments; reviewing the gold-set labels. `README.md` is still only on branch `retrieval/fetcher-and-search`.

## After the mid (written 2026-10-20 on branch `docs/post-mid-status`, from `origin/main` at `ac2b73f`)

**Verified 2026-10-20:** on `main`'s code, `pytest -q` gives **448 passed, 2 skipped** (the skipped ones are the opt-in live-model
tests, `MIZAN_LIVE_OLLAMA=1`). Nothing below is marked done unless it exists on `main` and those tests cover it.

### What was demoed at the mid (2026-10-16)
- **Shown (Isam, 2026-10-20):** everything prepared, including the report and the UI flow: the Flutter app connected to the
  backend API and showed a live evidence bundle (pick a ticker and date, see the evidence; move the date earlier and newer items disappear).
- Supervisor and evaluator feedback: **[Isam to fill in]**.
- What was prepared: the presentation and report source (`docs/archive/Mizan_FYP1_Mid_Presentation.pptx`, `docs/archive/Mizan_FYP1_Mid_Report_LaTeX_Source.zip`,
  commit `05e691f`); the terminal demo `scripts/demo.ps1` (14 steps, `c99f34f`); the API with `/docs`; a local page of real outputs
  for screenshots (`demo-outputs/mizan-retrieval-outputs.html`, outside the repo, not committed: it quotes PSX documents).

### Working and tested (on `main`)
| Part | Where | Key commits |
|---|---|---|
| Retrieval layer: fetchers (results table, announcements with the page token, prices via psxdata), PDF text, report and slide passages, snapshots with manifests, as-of bundles (no look-ahead, ticker isolation), plain and normalized BM25, context selector, gold sets | `mizan/` | merged in `0730a38`; snapshot `demo-v3` manifest `b51fd33`; normalized search `eec8a34` |
| API endpoints 1-6 (`/health`, `/tickers`, `/tickers/{t}/bundle`, `/evidence/{id}`, `/tickers/{t}/prices`, `/model/health`) | `api/` | `9c24520`, `5166938` |
| `OllamaClient.chat` with JSON-schema output, endpoint 7 `POST /model/test` | `mizan/llm/`, `api/` | `fab0bbf`, `6cc57fc` (Shahzeb) |
| `ask()` and endpoint 8 `POST /ask` (grounded answer, rejected ids, 2500-token budget, D13), CORS for localhost | `mizan/llm/ask.py`, `api/` | `363c40e`, `bee05de`, `a3d6a3f`, merged as PR #1 `ac2b73f` (Shahzeb) |

### Half-done
- **`POST /ask` on the real model:** the first real run (2026-10-16, `qwen3:4b-instruct` on the Mac, context 4096) failed (reply cut off at
  512 tokens). The fix (`9c63c87`, `3bde136`, `4f3df48`, `16cad2d`) is tested with fakes only and **not yet re-run on the real model**.
- **`POST /model/test`** has not been run against the real model. The target model `qwen3:8b` on the GPU box is unverified (D12).
- **Flutter connection:** done for the mid (Isam, 2026-10-20: the app showed a live bundle from the API). The Flutter code is not in
  this repo, so its tests are not covered by the run above. Owners of `api/` and the Flutter app: **[Isam to confirm]**.
- **`README.md`** (set-up and run guide, `5d692b2`) is only on branch `retrieval/fetcher-and-search`, **not on `main`**.
- Open [confirm] items in the plan: the API owner; agreement on the `/ask` contract with Isam and the Flutter side.
- Gold-set labels (`eval/`) were written by the assistant and are not reviewed. The AI-usage log's "reviewed / changed" column is blank.

### Known problems and limits
- 45 of 131 announcements are image-only and carry only their title (no OCR, D9); 22 more have no document on PSX.
- No MACRO items: SBP is deferred (D10). Search matches words, not meaning (held-out recall@5 0.78 with normalized BM25).
- Bundles are 8.5k-23k tokens (estimate); `/ask` works under a 2500-token budget. A full-length retry may still exceed a 4096 context (D13).
- The data is a one-time pull (prices to 2026-10-13, announcements to 2026-10-15); nothing refreshes (D16). It is not in git; it is shared
  as a zip (D17). Live PSX calls rely on PSX's request token, and PSX's Terms of Use restrict automated retrieval (D1, D3, D7).
- Windows Application Control on the development laptop blocks some native libraries (it stopped the OCR attempt).
- Full test runs occasionally take 1-2 minutes instead of seconds on the laptop (seen 2026-10-15/16); the tests themselves are fast.

### Note on older sections
The sections below were written on 2026-10-15. The "Note on the working copy" bullet is resolved: those doc edits were committed in `0e56e69`.

## Scope change (evening of 2026-10-15; decisions D10 and D11)
- The Flutter UI must be connected to the backend for the mid, so a **FastAPI backend (`api/`) is now required**. SBP/macro is **deferred until
  after the mid**. PSX retrieval is reported done. Plan: `docs/archive/api-plan.md`.
- **API status (2026-10-15, night): endpoints 1-6 of `docs/archive/api-plan.md` are built and tested** in `api/` (38 TestClient tests, 313 tests in total pass).
  Checked once over HTTP with a real uvicorn server against the real snapshot and caches. Guide for the Flutter side: `docs/api-guide.md`.
  - `GET /health`, `/tickers`, `/tickers/{ticker}/bundle`, `/evidence/{id}`, `/tickers/{ticker}/prices`, `/model/health`.
  - No request fetches from PSX (a test fails if any endpoint talks to a non-local host).
  - **Built 2026-10-16:** the chat call with JSON-schema output (`OllamaClient.chat`, one retry on bad output) and endpoint 7
    `POST /model/test`. Tested with fakes only (fake HTTP session, `FakeLLM`); **not yet run against the real model**. An opt-in live
    test exists (`tests/test_llm_live.py`, `MIZAN_LIVE_OLLAMA=1`).
  - **Built 2026-10-16:** `ask()` (`mizan/llm/ask.py`) and endpoint 8 `POST /ask`: an answer over the as-of evidence, cut to a
    2500-token budget, with every cited id checked against the evidence shown (one corrective retry, then 502; D13). CORS for a Flutter
    web build on localhost. Tested with `FakeLLM` (439 tests passed, 2 opt-in live tests skipped). Contract agreement with Isam and the
    Flutter side: [to confirm].
  - **First real run, 2026-10-16 (Shahzeb, `qwen3:4b-instruct` on Ollama, context 4096): `POST /ask` failed** with "the reply was cut
    off at the 512-token limit" on both attempts. Fix on the same day (D13 update): output cap is now a setting,
    `MIZAN_OLLAMA_NUM_PREDICT` (default 1024); the prompt asks for at most 2 sentences and 3 one-sentence claims; retries no longer
    resend the bad reply (it did not fit the 4096 context); the end of an unusable reply goes to the server log. Tested with fakes
    (`FakeLLM`, and the real `OllamaClient` over a fake HTTP session for cut-off replies): 448 tests pass, 2 opt-in live tests
    skipped. **Not yet re-run against the real model**, so it is not known yet whether the answers now fit; at the pessimistic 3
    characters per token a retry with a full-length reply is still about 50 tokens over 4096 (arithmetic in D13).
  - **Update 2026-10-15:** the Ollama client has now been checked once against a real Ollama (health check only, over the LAN, from
    Windows; D12): `/model/health` returned reachable true, model_available true, about 55 ms, with `qwen3:4b-instruct` on a MacBook M1.
    The chat call and `/ask` (2026-10-16) have not been run against it yet. The default model tag `qwen3:8b` (the target on
    the GPU box) is still unverified.
  - **Not done by me:** the Flutter side (teammate), the model deployment itself (Isam), who owns the API (marked [confirm] in the plan).
  - The sections below describe the retrieval layer and were written before this change; the demo-item table still lists the terminal demo,
    which remains a fallback. The UI demo flow is in `docs/archive/api-plan.md`.
- Still to confirm: who owns the API; the Flutter teammate's name (both marked [confirm] in the plan).
- Note on the working copy: uncommitted edits to `docs/context.md`, `docs/archive/mid-and-next-plan.md` and `docs/archive/retrieval-plan.md` (the new plan wording)
  are untouched; `docs/archive/retrieval-plan.md` in the working copy no longer holds the status tables committed earlier (they are in git history).

## Verified today
- Work is on branch `retrieval/fetcher-and-search`. 247 tests pass on the laptop (CPU only, about 3 s). `main` holds an earlier merge.
- Local snapshot `demo-v3` (976 items, 6 tickers, 2026-04-13 to 2026-10-12) was built offline from the local caches and verifies against its
  committed manifest. Its contents and the caches exist only on this laptop (untracked by design, D4); a fresh clone cannot run the
  demo without a copy of `data/` or live fetches with `--live`. Older snapshots `demo-v1` and `demo-v2` have manifests too.
- The announcements fetcher ran live once for six tickers: 6 list requests and 109 document downloads at 4 s intervals, no refusal.
- Update 2026-10-15: `mizan/llm` exists (health check; a chat call was added on 2026-10-16, tested with fakes only). Ollama is not
  installed on this laptop; the development model runs on a MacBook over the LAN (D12).

## What is retrieved (see `docs/archive/retrieval-plan.md` for the table)
Daily prices (738), PSX financial-results rows (23), company announcements with their PDF text (131), narrative passages from
annual / quarterly / half-yearly reports (60) and from investor presentations (24), for OGDC, LUCK, HBL, FFC, HUBC, SYS.
Each is a dated `EvidenceItem` with a stable ID.

## Mid demo items (from the plan) and where each stands
| # | Demo item | Status | What is missing |
|---|---|---|---|
| 1 | As-of bundle for 1-2 tickers showing items, dates, source, stable IDs | **Done**: `python -m mizan.retrieval.demo --snapshot demo-v3 --ticker OGDC --as-of 2026-09-08` | nothing: `scripts\demo.ps1` runs all 14 steps (dry run 2026-10-15); guide in `docs/demo-script.md`; rehearse it once |
| 2 | Hard rules live: future item excluded, other tickers never appear | **Done**: the same command prints what rule 1 and rule 2 left out; `--compare-as-of 2026-09-01` shows the annual result appearing between two dates | the real snapshot has **no MACRO items** (SBP not built), so MACRO inclusion is shown on fixtures only |
| 3 | Failure cases shown honestly | **Implemented and tested with fakes**: refused fetch falls back to the cached page with a warning, a second refusal stops with a message naming the D7 limits; live off + empty cache gives a clear `CacheMiss`; changed page gives `StructureChangedError`; scanned PDF flagged "needs OCR" (45 real examples in the data); unknown ticker gives an explained empty bundle; a tampered snapshot is refused | a real PSX refusal cannot be forced on demand; show it with the tests (`pytest tests/test_dps_session.py -v`) |
| 4 | BM25 search with recall@k / MRR | **Done on real data**, two gold sets, plain and normalized BM25 (table below) | say that the sets are small, the first set's labels were written after reading titles, and BM25 is weak on paraphrases |
| 5 | Local model: Ollama + Qwen3-8B (Q4_K_M), one schema-valid JSON call, VRAM and latency noted | **The call is in the repo (`POST /model/test`, 2026-10-16) but tested with fakes only; not yet run against a real model.** Isam to fill in from the GPU box | a real run (Mac 4B first, then the 8B on the GPU box, labelled by model tag, D12); VRAM and latency figures; the Ollama checklist in the plan |
| 6 | `pytest` run live | **Ready** (247 pass) | save the log |
| 7 | Status section | **This file** | Isam to review |

Search quality on `demo-v3` (recall@5 / MRR):

| Gold set | plain BM25 | normalized BM25 (default in the demo and the selector) |
|---|---|---|
| original, 16 queries | 0.83 / 0.85 | 0.87 / 0.86 |
| held-out, 12 queries | 0.69 / 0.71 | 0.78 / 0.74 |

Also useful in the demo: `... --query "oil and gas discovery" --budget 3000` shows what a model with 3,000 tokens of room would
receive and what was left out; `python -m mizan.retrieval.sizing --snapshot demo-v3 --as-of 2026-10-12` shows why (bundles are 8.5k-23k
tokens at 4 characters per token, 11k-31k at 3; estimates, not a real tokenizer).

## Retrieval layer by component
**Done and tested**
- Schemas, as-of/ticker-isolated bundle builder, plain and normalized BM25, recall@k / MRR, two real-data gold sets, evaluation command.
- Fetcher core: rate limit, project User-Agent, retries with backoff, page cache, live switch (off by default), typed failures; POST and file downloads.
- Financial results table fetcher and normalizer (`www.psx.com.pk`).
- Announcements fetcher (`dps.psx.com.pk`, decision D7): the page's own request token, paging, per-page cache, PDFs downloaded once;
  documents classified as readable / partly scanned / scanned / long, long ones keep their opening.
- Narrative passages from periodic reports (contents-aware zone, heuristic scoring) and from investor slide decks.
- psxdata price loader with local cache, version pin, validation, loud failure on a refused token (D3).
- Snapshot writer, `verify_snapshot`, `build_snapshot` command; manifests committed.
- Bundle size estimates and a token-budgeted context selector (`select_context`).

**Known limits (say them out loud)**
- **Bundles do not fit a small window** (see above) and 17-48% of their characters are daily price rows. The selector exists for that;
  the choice of price granularity (daily rows vs weekly summaries) is still open.
- **45 of 131 announcements are image-only** and carry only their title; many are material-information, board-meeting and dividend notices.
  22 more have no document. OCR could not be run on this laptop (Windows Application Control blocked the library; not worked around).
  Two periodic reports are image-only too.
- **Search handles word forms and standard abbreviations, not meaning.** "Money paid out to shareholders" does not find the dividend items.
  Embeddings are the next test (GPU box); not built.
- Report and slide passages come from keyword heuristics and still contain some boilerplate; the results table covers about 6 months.
- Announcement dates are the dates PSX shows (time of day is kept in the text, not used by the as-of filter).
- Live PSX calls rely on PSX's request token (required since 2026-09-24): psxdata sends it for prices (D3), our announcements fetcher sends it (D7).
  PSX's Terms of Use restrict automated retrieval without written permission (`docs/sources-and-compliance.md`).
- Nothing refreshes automatically; data is a one-time pull (prices to Oct 13, results page Oct 13, announcements Oct 15). Isam decided refreshing during
  a decision is not needed.

**Not started**
- SBP macro (MACRO items); optional news via Tavily (D8); embeddings; the `LLM` interface and local model deployment (D6).
- OCR: decided not to do it (D9).

**Blocked / unresolved**
- Nothing is blocked by an outside party. ENGRO was dropped on 2026-10-15 (D5 update): its prices stop at 2025-01-03.
- The AI-usage log's "reviewed / changed" column is still blank for every entry.
