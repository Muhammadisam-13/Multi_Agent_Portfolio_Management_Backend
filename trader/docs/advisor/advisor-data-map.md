# Advisor data map (advisor build plan B1, 2026-12-09)

What each part of the trader reads today, and whether Isam's `demo-v5` (KSE-100, 2026-04-13 to 2026-12-08) reaches it. Checked in the code on
branch `feature/advisor` after the B1 commits, and with one read-only run on the configured data (below). "Database mode" means the settings
`EVIDENCE_SOURCE=mizan`, `MIZAN_EVIDENCE_SOURCE=database` and `MIZAN_DATABASE_URL` (the reader URL) in `trader/backend/.env`.

## 1. Who reads what

| Part | Code | Reads (default, and in tests) | Reads in database mode | Does demo-v5 reach it? |
|---|---|---|---|---|
| Debate `POST /debate`, faithfulness, lookup `POST /lookup`, evidence `GET /bundle`, `GET /evidence/{id}` | `app/api/debate.py`, `app/api/search.py`, `app/api/evidence.py` -> `get_evidence_store` | our own snapshot (`SNAPSHOT_NAME`) | the Mizan snapshot through the bridge (`app/bridge/mizan.py`): `demo-v5` items plus indicator and base-rate items computed from its price items | **yes** (78,413 items with the derived ones). The debate still accepts only the 25 `universe.json` tickers (`_known`). |
| Portfolio builder `POST /suggest`: prices | `app/api/portfolio.py get_market` -> `app/portfolio/market.py MarketData` | our own snapshot's price files (`get_reader`) | **new in B1:** `evidence.prices` for every ticker of the Mizan snapshot plus `universe.json`, through Mizan's `DbPrices` memory cache (`MIZAN_PRICE_CACHE_TTL_S`, 3600 s) | **yes, prices** (100 tickers, to 2026-12-08). The builder still proposes only `universe.json` stocks plus held or named ones; it reads prices only through `MarketData.as_of(d)`, cut at as_of. |
| Portfolio builder `POST /suggest`: a NEW debate inside a suggestion | `get_store_factory` -> `EvidenceStore.load(settings)` | our own snapshot | **the Mizan store** (follow-up, commit `5578f82`) | **yes.** A stored run is reused only if its `bundle_hash` equals the current bundle's (commit `07a894a`) and it was made with no question. |
| Paper portfolio, outcome tracker (`/paper/*`, `/outcomes/*`) | `get_market` | as `/suggest` | as `/suggest` (they need the days after a suggestion, through `bars_after` / `frame_through` with an explicit date) | yes, prices |
| Quant and qual pages (`/prices`, `/indicators`, `/market/context`, `/qual/*`, `/flows`) | `app/api/quant.py`, `app/api/qual.py` -> `get_reader` | our own snapshot | **our own snapshot** (unchanged) | no. Not used by the advisor plan. |
| Universe | `app/data/universe.json` (25 stocks, checked on 2026-11-11) | the debate and the builder's pool | same | all 25 are KSE-100 members (`data/kse100_names.json`). |
| Advisor data (B1) | `app/advisor/data.py` | `MarketData` + snapshot items + `universe.json` | same, on `evidence.prices` and `demo-v5` | yes |

Other model-free scripts (`app/faithfulness/apply.py`, `label_check.py`, `selftest.py`, `app/agents/run_debate.py`) load our own snapshot when no
store is passed. Not changed.

## 2. What B1 added

- `app/portfolio/prices_db.py`: `prices_from_database(settings)` (true only with all three database settings) and `DbPriceFrames`, which reads
  `evidence.prices` with one query per batch through Mizan's `DbPrices` and its memory cache. `frames(tickers, as_of)` never returns a row after
  as_of. Errors become `PriceDbError` with Mizan's URL-free message; nothing prints the URL.
- `MarketData.from_database(...)`: named `evidence.prices to <newest date>` (the table is append-only, so prices to that date are reproducible).
  Its evidence ids are the bridge store's, so the builder cites an IND or BASERATE id only if the store holds it.
- `get_market` switches to it in database mode (503 with a readable message when the table cannot be read). Files stay the default.
- Mizan: `DbPrices.has(ticker)` (no query), so a ticker without rows is not read again one by one.
- `app/advisor/data.py`:
  - **SCORING universe**: the candidates (the Mizan snapshot's tickers in database mode, else every ticker with prices) with at least
    `SCORING_MIN_DAYS` (250) trading days of prices dated on or before as_of. Excluded ones carry the reason.
  - **DEBATE universe**: `universe.json` (25). `can_debate(t)` = in it. `scoring_not_debatable` lists stocks that can be ranked but never picked.
  - **`evidence_depth(t, as_of)`** from the ticker's own items dated on or before as_of (MACRO and other tickers never count):
    `full_text` = at least one item with document text (a Mizan announcement whose text carries "Document text" or "its opening reads:",
    a report or presentation passage); `titles_only` = only announcement titles, results rows, corporate notices or headlines;
    `prices_only` = nothing but prices and items computed from them.
  - **Lot size**: the repo has one value, `LOT_SIZE_PSX` = 1 share, marked TO CONFIRM (D38). `lot_size(t)` returns it with status `assumed`, and
    `facts(t, as_of)` carries `lot_size_status: "assumed"` and the note. No per-ticker lot size exists in the repo.
- Settings: `MIZAN_PRICE_CACHE_TTL_S` (3600), `SCORING_MIN_DAYS` (250).

## 3. Read-only run on the configured data (2026-12-09, dev laptop)

One script, run from `trader/backend` with its `.env` (database mode, `MIZAN_SNAPSHOT_NAME=demo-v5`, reader URL; values not printed). It read
the snapshot and the prices only.

- Store `mizan:demo-v5`: 78,413 items, 12.5 s. Prices for 100 of 100 tickers (snapshot tickers plus `universe.json`), newest 2026-12-08: 8.6 s
  for the first read, 1.1 s for the second (from memory).
- as_of 2026-12-08 and 2026-10-12: scoring universe **100** (none excluded), debate universe 25 (all scored), 75 scored but not debatable.
- Evidence depth, all 100: 11 full_text, 88 titles_only, 1 prices_only (the same at both dates, because demo-v5 starts on 2026-04-13).
  Of the 25 debatable: 10 full_text (FFC, HBL, HUBC, LUCK, OGDC, SYS, SNGP, ENGROH, MEBL, PPL); **15 titles_only**: AKBL, ATRL, BAFL, DGKC,
  EFERT, FATIMA, FCCL, MARI, MCB, MLCF, NBP, POL, PSO, TRG, UBL.
- Lot size: 1 share, assumed.

## 4. Limits and open points

- **Survivorship:** in database mode the scoring candidates are the KSE-100 members of 2026-12-08 (demo-v5's tickers). For an earlier as_of this
  is today's index, not the index of that date. ENGRO (prices to 2025-01-03) is in `evidence.prices` but not in demo-v5, so it is never scored.
- The scoring universe does not check freshness: a stock that stopped trading but has 250 old days would count. B3's "no stale price" screen covers
  it (B1 reports each ticker's last price date).
- Depth counts every item from the snapshot's start; it does not apply the debate's 30-day bundle window.
- Fixed after B1: `/suggest`'s new debates read the Mizan store, and stored runs are reused only on the same evidence (bundle_hash). On the configured
  data, all 29 reusable stored runs (made on demo-v3) have the same evidence under demo-v5.
- Lot size and fees remain TO CONFIRM (D38).
- Tests: `tests/test_advisor_data.py` (14), `tests/test_prices_db_market.py` (10), Mizan `tests/test_prices_db.py` (+1). Fake database only.

## 5. Next layer

B2 (scorecards, sector proxy, goals, risk bands) builds on `AdvisorData`: see `advisor-scorecard.md`. `AdvisorData.scorebook(as_of)` keeps one
scorebook per as_of in memory.
