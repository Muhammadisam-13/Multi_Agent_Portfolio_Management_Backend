# Mizan — FYP (FAST NUCES Islamabad)

Portfolio management system in the Pakistan Stock Exchange (PSX) context, with an AI decision-support component
(local LLM agents) and a faithfulness evaluation component. Frontend POC (Flutter desktop) already exists.
More project detail will be added later; **do not invent or assume details outside the retrieval layer.**

Team of 3. FYP-1 Mid was held on 2026-10-16 (retrieval layer, API and connected Flutter app shown). Old plans: `docs/archive/`.
Retrieval details and constraints: @docs/context.md. Honest status: @docs/status.md. API reference: @docs/api.md.
**Current task: @docs/rag-plan.md** (RAG over the as-of evidence bundle).

## Current scope (after the FYP-1 Mid, updated 2026-10-20; decision D19 in docs/decisions.md)
Already built and to be kept working and tested: the PSX retrieval layer, the FastAPI backend (`api/`, endpoints in `docs/api.md`),
the `LLM` interface with `OllamaClient` and `FakeLLM`, and `POST /ask` (tested with fakes only so far).
1. **Isam: retrieval-augmented generation (RAG)** on top of the existing retrieval layer. Current task: @docs/rag-plan.md.
2. **Teammate [name]: a TradingView-style price chart view** in the Flutter app, fed by the backend's prices endpoint
   (`GET /tickers/{ticker}/prices`).
3. **Teammate [name]: latency, and comparing local models** (sizes, quantisations) on our hardware. Results go in
   `docs/model-benchmarks.md`. All model calls go through the `LLM` interface.
Not in scope yet: multi-agent debate, faithfulness layer. SBP/macro data remains planned (not started).
If a task needs something outside this scope, ask first.

## Stack
- Python, pytest. Core logic (`mizan/`) is plain Python with no web code. The FastAPI app lives in `api/`,
  imports the core, reuses the existing response types, and runs with uvicorn.
- The API serves from cache/snapshots by default; a UI request never triggers live PSX fetching unless that is
  explicitly enabled in config (and no endpoint built so far has such a path).
- Local LLMs (Ollama, Qwen3-8B on an RTX 3080 10GB box as the target; `qwen3:4b-instruct` on a Mac for development, D12).
  Retrieval itself must stay testable with no LLM, and API and RAG tests use a fake model (`FakeLLM`) on CPU.
- Hybrid search (BM25 + local embeddings, numpy index per snapshot) is planned (D20); no vector database.
- Shared backend: the API runs on the GPU box and teammates call it over the LAN or Tailscale (D21); never expose it publicly.
- Dev laptop has no real GPU; everything in the retrieval layer must run on CPU.

## Contract (`mizan/schemas.py`) — change only with team agreement
- `EvidenceItem`: id (stable, unique), ticker (or "MACRO"), source, type, date, text
- `EvidenceBundle`: ticker, as_of, items

## Hard rules
1. **No look-ahead:** a bundle for `as_of` contains only items with `date <= as_of`. Enforce in code and test (also through the API).
2. **Ticker isolation:** a ticker query returns that ticker's items plus MACRO only.
3. **Automated retrieval of PSX public data is in scope** (no manual PDF downloading as the main path).
   Build it as a swappable `fetcher` module with these guardrails:
   - Polite rate limit (a request every few seconds, configurable), a clear `User-Agent` naming the project,
     and a local cache so each document is downloaded only once.
   - A config switch to disable live fetching (tests and demos run from cache/snapshots).
   - Never commit scraped PDFs or raw PSX data to git (add to `.gitignore`).
   - Note: PSX's Terms of Use restrict automated retrieval without written permission. Team decision
     (Isam, 2026-10-13): proceed with low-volume automated retrieval while checking with the supervisor,
     and email PSX if the supervisor says it is needed. Keep this note in `docs/` and the report.
   - There is no manual PDF drop-folder path. Remove any such code, config and docs if you find them.
   - **Announcements list (dps.psx.com.pk), team decision 2026-10-15 (D7, supersedes D2): a session-imitating fetcher, built on
     2026-10-15** (`mizan/fetcher/announcements.py`) behind the same `fetcher` interface. Limits: load the page as a browser would, read the request token the page
     provides and send it with the list request using the headers the page's own script uses; use Playwright only if the token is
     dynamic JavaScript. Same guardrails as above. **Never solve or bypass reCAPTCHA or any CAPTCHA, and never use proxy or
     anti-bot-bypass services; if the page requires that, stop and record it in `docs/`.**
   - **Tavily (or similar search/extract APIs): optional, news only (D8).** Cache every result with its fetch date and keep only
     items dated on or before `as_of`. Core PSX data must never depend on a third-party search API.
   - **The API never fetches live from a request (D11):** endpoints read the snapshot and caches only.
4. Frozen, versioned snapshots under `data/snapshots/<name>/` so runs are reproducible. Snapshot contents
   (`items.jsonl`, `raw/`) stay local and untracked (they hold PSX data); only each snapshot's `manifest.json`
   (counts, date range, sha256 of the items) is committed, so a teammate can rebuild and verify the same snapshot.
   Decisions and their reasons: `docs/decisions.md`.
5. Keep an AI-usage log (`docs/ai_usage_log.md`); the GenAI-use rubric requires it.

## Repo layout
```
mizan/
  schemas.py
  fetcher/     # automated PSX fetchers (rate-limited, cached, can be switched off); announcements fetcher + dps_session (page token) are built
  llm/         # LLM interface, Ollama client, fake model for tests
  data/        # psxdata loader, pdf_extract.py, reports.py, snapshot writer (SBP loader after the mid)
  retrieval/   # bundle.py (as-of filter), bm25.py, lexical.py, context.py, snapshot store
api/           # FastAPI app for the Flutter frontend (no business logic here)
tests/         # core tests and API tests (FastAPI TestClient)
data/{cache,snapshots}/   # cache git-ignored; snapshots: only manifest.json committed; never commit raw PSX documents
docs/
```

## Working agreements
- Small, frequent commits with meaningful messages; short-lived branches; review before merge
  (the rubric checks commit history from all members).
- Be honest in logs and docs about what is done. Never mark work done that isn't.
- Work on a feature branch; do not commit directly to `main`. Merge only when the team says so.
- Commit messages carry no AI co-author trailer (team decision, 2026-10-15). AI use is disclosed in `docs/ai_usage_log.md` instead.
