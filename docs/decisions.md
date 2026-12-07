# Decisions log (retrieval layer)

Each entry: the decision, who made it and when, the reasoning, and how the code enforces it.
Where the reasoning was written up by Claude Code from the session rather than dictated by the team, it says so; the team should
confirm or correct those lines before the report.

## D1. Automated, low-volume retrieval of PSX public pages (Isam, 2026-10-13)
- **Decision:** PSX public announcements and filings are retrieved automatically by a swappable `fetcher`; there is no manual
  PDF drop folder.
- **Reasoning (team):** proceed while checking with the supervisor; email PSX if the supervisor says it is needed.
  PSX's Terms of Use restrict automated retrieval without written permission (see `sources-and-compliance.md`).
- **Enforced by:** `mizan/fetcher/` (rate limit, project User-Agent, cache under git-ignored `data/cache/`, live fetching off by
  default), `.gitignore`.

## D2. Do not get around the dps.psx.com.pk announcements block (Isam, 2026-10-13) - SUPERSEDED by D7 (2026-10-15)
- **Status:** superseded. Kept as history; the reasoning and evidence below are still accurate for 2026-10-13.
- **Decision:** no browser-session imitation, no cookie/token replay, no reCAPTCHA workaround for the announcements list
  (`POST /announcements` returned 404 plain and 403 with an XHR header). Work on that endpoint stopped.
- **Reasoning (team):** stated as the decision; see `sources-and-compliance.md` for the evidence.
- **Consequence:** news-style announcements (board decisions, material information) are not available; this is a stated
  limitation. Narrative comes from the financial results table and, later, report PDFs.

## D3. Keep live psxdata price calls, under conditions (Isam, 2026-10-13)
- **Decision:** keep psxdata for daily prices although it attaches PSX's `X-Req-Id` request token, which PSX has required on
  data requests since 2026-09-24 (`sources-and-compliance.md`).
- **Conditions (team) and how they are enforced** (`mizan/data/prices.py`, `PriceLoader`):
  | Condition | Enforcement |
  |---|---|
  | Behind an interface, live calls switchable off; tests and demos run from cache/snapshots | `FetchConfig.live` (default False); `CacheMiss` if nothing is cached; tests use a fake fetch or monkeypatched psxdata |
  | Fetch each ticker once, cache locally, re-fetch only when asked | full history cached in `data/cache/prices/<TICKER>.csv` + `.json`; `refresh=True` / `--refresh-prices` only |
  | Polite rate limit | shared `Throttle` (default 5 s between live calls); no retries added on top of psxdata's own (max 3 attempts, 1-2 s apart, one token refresh) |
  | Pin the version, validate every fetch | `psxdata==1.2.0` in `requirements.txt` and a runtime check; columns, non-empty, unique dates, plausible range, a refresh may not shrink the history |
  | Fail loudly on a refused token, never silently | `PSXAuthError` -> `BlockedError` naming the token requirement; the run stops; `build_snapshot` prints the reason and writes nothing |
- **Reasoning (written by Claude Code from the session; team to confirm):** prices are needed for the debate layer and no other free
  source was found (PSX Data Services / Capital Stake are paid); with caching the volume is about one request per ticker; the token is
  served in PSX's public HTML pages and psxdata uses it the way the site's own pages do.
- **Open point (updated 2026-10-15):** the inconsistency between D2 and D3 was resolved by D7: the announcements-list fetcher will
  also send the page's token, within limits. The report should say plainly that PSX requires the token on data requests (since
  2026-09-24) and that we send it, for prices through psxdata and later for the announcements list.

## D4. Snapshots stay local; only manifests are committed (Isam, 2026-10-13)
- **Decision:** snapshot contents (`items.jsonl`, `raw/`) are not committed because they contain PSX data; each snapshot's
  `manifest.json` is committed.
- **Reasoning (written by Claude Code from the session; team to confirm):** satisfies both "never commit raw PSX data" and
  "versioned snapshots": the manifest's `items_sha256`, counts and date range let anyone who rebuilds the snapshot from the same
  cache verify it is identical.
- **Enforced by:** `.gitignore` (`data/snapshots/*/*` with `!data/snapshots/*/manifest.json`), CLAUDE.md rule 4.

## D5. Demo tickers (Isam, 2026-10-13)
- **Decision:** OGDC, LUCK, HBL, FFC, HUBC, SYS, ENGRO. **Update 2026-10-15: ENGRO is dropped** (Isam). Its prices stop at 2025-01-03 and no
  current symbol was verified, so the demo uses six tickers: OGDC, LUCK, HBL, FFC, HUBC, SYS.
- **Status:** see `sources-and-compliance.md` ("Demo tickers in the results table") for which have usable filings and the open
  ENGRO question.

## D6. Mid scope: retrieval layer and local model deployment (Isam, 2026-10-15, agreed with the supervisor) - PARTLY SUPERSEDED by D10
- **Status:** D10 (evening of the same day) adds the FastAPI backend and the Flutter connection to the mid and defers SBP. The rest of D6
  (who does what, the retrieval and model-deployment scope) still stands.
- **Decision:** the FYP-1 mid (2026-10-16) shows two things: the **retrieval layer** and **local model deployment**. Nothing else is
  required for the mid.
- **Who does what (from the plan):** Isam: retrieval (to completion) and local model deployment. One teammate: the mid report. One
  teammate: the frontend-to-backend connection, after retrieval exists. Everyone commits their own work and can explain their own part.
- **Mid demo (about 10 minutes, runnable from cache and snapshots, live PSX calls not on the critical path):** an as-of bundle for
  1-2 tickers with items, dates, sources and stable IDs; the hard rules shown live (future item excluded, other tickers never
  appear); failure cases shown honestly (fetch refused or live fetching off -> cache fallback with a clear message, scanned PDF flagged
  for OCR, ticker with no data -> empty bundle); BM25 search with recall@k / MRR from the gold set if it exists (say so if it does not);
  Ollama serving Qwen3-8B (Q4_K_M) returning schema-valid JSON with VRAM and latency noted; `pytest` run live; an honest status
  section. Details: `docs/archive/mid-and-next-plan.md`.
- **Reasoning:** as recorded in the plan; no further reasoning was written down. Faithfulness evaluation, agents and the auditor are
  therefore not part of the mid.
- **Enforced by:** `CLAUDE.md` (scope), `docs/archive/retrieval-plan.md`, `docs/status.md`.

## D7. Session-imitating fetcher for the PSX announcements list (team, 2026-10-15) - supersedes D2
- **Decision:** the team will imitate a browser session to fetch the dps.psx.com.pk announcements list, behind the existing
  `fetcher` interface. The plan said "after the mid"; Isam asked for it to be built now (2026-10-15).
- **Limits (from the plan):**
  - Load the announcements page as a browser would, read whatever request token the page provides, and send it with the list request,
    with the headers the page's own script uses.
  - If the token is produced by dynamic JavaScript, use a real browser automation tool (Playwright) instead of hand-rebuilding requests.
  - Same guardrails as the other fetchers: low volume, configurable rate limit, project-identifying User-Agent, download once and
    cache, a switch that disables live fetching, nothing raw committed to git.
  - **Do not solve or bypass reCAPTCHA or any other CAPTCHA, and do not use proxy or anti-bot-bypass services. If the page requires
    that, stop and record it** in `docs/decisions.md` and `docs/sources-and-compliance.md`.
- **Reasoning:** the plan records this as a team decision without further reasoning. The facts behind it: PSX has required an
  `X-Req-Id` token on data requests since 2026-09-24 (taken from `window.__ps._k` in PSX's HTML pages, per psxdata's source); on
  2026-10-13 our plain POST to `/announcements` returned 404 and the same POST with an XHR header returned 403; D3 already accepts
  sending the same token for prices through psxdata.
- **Risks to state in the report (not hidden):** PSX's Terms of Use restrict automated retrieval without written permission
  (`sources-and-compliance.md`), and this decision knowingly goes further than D1. The announcements page also loads Google
  reCAPTCHA; whether the list request itself depends on a reCAPTCHA token is not known until it is tried, and the stop rule above
  applies if it does. The supervisor's view of this specific decision is not recorded here (the plan records the supervisor's
  agreement on the mid scope, D6).
- **Implementation note for Claude Code:** implement only within these limits; if the page needs a CAPTCHA solution, a proxy or an
  anti-bot service, stop and report instead of working around it.
- **Enforced by:** `mizan/fetcher/dps_session.py` (token, headers, one refresh, then stop with a message naming these limits),
  `mizan/fetcher/announcements.py`, `FetchConfig.live` default False, cache under git-ignored `data/cache/`, 43 tests that never
  hit PSX (fake sessions, generated PDFs, hand-written pages).
- **What was checked before and during the build (2026-10-15):**
  - the page's own script sets `$.ajaxSetup({headers: {"X-Req-Id": window.__ps._k}})`, so the token is the one "the page provides";
    it is a plain variable in the HTML, so Playwright was not needed;
  - the announcements list request has no CAPTCHA field, and reCAPTCHA appears in the site script only on the portfolio register
    and login forms, so the stop condition was not triggered;
  - PSX accepted our project User-Agent (no browser User-Agent was needed) and set no cookies;
  - first live run: a handful of token page loads, 6 list requests (one per ticker) and 109 document downloads at 4 s intervals,
    plus about 6 manual probe requests while building; no refusal.
- **Known gap:** 34 of the 131 announcements fetched are image-only PDFs (no text layer), including many material-information
  notices, board-meeting notices and dividend credits. They are kept as title-only items flagged "needs OCR". An OCR attempt with a
  pip-installable CPU library (rapidocr-onnxruntime) failed on this laptop because Windows Application Control blocked one of its
  DLLs; it was removed and not worked around. Options: OCR on another machine (the GPU box), a different engine such as Tesseract if
  IT policy allows it, or accept title-only items and say so.

## D8. Tavily (or similar) is optional, for news only (Isam, 2026-10-15)
- **Decision:** a search/extract API such as Tavily may be added as an **optional** source for the news layer, behind the `fetcher`
  interface. It is not used for PSX announcements, and nothing in the core PSX data depends on it.
- **What the plan says about Tavily (not verified by Claude Code; check before relying on it):** it offers Search, Extract (up to 20
  URLs per call) and Crawl; the free tier is 1,000 credits per month (per its FAQ).
- **Why not for PSX announcements:** it fetches from its own servers, so it does not remove PSX's access check or terms, and it is
  unlikely to get a token-gated list.
- **Conditions if used:**
  - cache every result with its fetch date;
  - keep only items whose publish date is on or before the as-of date (search results are not date-stable and can leak future content);
  - check whether the API supports date filters;
  - read each source site's terms.
- **Reasoning (from the plan):** core PSX data must not depend on a third-party search API, both because the handbook caps the score
  for over-reliance on ready-made APIs and tools, and because results must be reproducible.
- **Enforced by:** not built yet.

## D9. No OCR for scanned PDFs (Isam, 2026-10-15)
- **Decision:** scanned (image-only) PDFs are not OCR'd. They stay as title-only items flagged "needs OCR".
- **Reasoning (Isam):** unimportant; the layer already has a good amount of data. Context (Claude Code): 45 of the 131 announcements and
  two periodic reports are image-only, and an OCR library could not run on the development laptop anyway (Windows Application Control
  blocked a DLL; not worked around).
- **Consequence:** many material-information, board-meeting and dividend notices carry only their title. State this as a limitation in the
  report. The OCR flag stays in the code, so OCR can be added later without changing the data format.
- **Open question (Isam, 2026-10-20):** revisit OCR after the RAG gold-set baseline shows how many misses come from image-only items;
  it could run on the GPU box (D21) instead of the laptop. Tracked in `docs/rag-plan.md`.

## D10. The UI must be connected for the mid: FastAPI backend required; SBP deferred (team, 2026-10-15, evening)
- **Decision:** the Flutter UI has to be connected to the backend for the mid, so a FastAPI backend (`api/`) is now **required** for the mid.
  PSX retrieval is reported done. SBP/macro data is deferred until after the mid. The model deployment stays in scope and is made visible
  through the API (`/model/health`).
- **Reasoning (from `docs/archive/api-plan.md`):** without the UI connection marks are lost. The plan's demo flow therefore runs through the UI
  (status from `/health`, pick a ticker and date, evidence list, move the date earlier, error cases, model status).
- **Supersedes:** the parts of D6 that put the frontend-to-backend connection after the mid and listed no API among the mid deliverables.
- **Consequences:** the terminal demo (`scripts/demo.ps1`, `docs/archive/demo-script.md`) stays as a fallback. The real snapshot still has no MACRO
  items, which is now an announced deferral and not just a gap.
- **Still open (marked [confirm] in the plan):** who owns the API, and the Flutter teammate's name.

## D11. API design rules (team, 2026-10-15, from docs/archive/api-plan.md)
- **Decision:**
  - `api/` contains no business logic: it calls functions in `mizan/` and returns the existing response types.
  - It serves from the snapshot and caches by default. **A request never triggers live PSX fetching** unless that is explicitly enabled in
    config; none of the endpoints built so far has such a path.
  - Errors use proper status codes and a readable message the UI can show (404 unknown ticker or id, 422 bad input, 503 data or model
    unavailable).
  - The hard rules hold through the API: no look-ahead (`as_of`) and ticker isolation.
  - FastAPI's generated `/docs` and `/openapi.json` are the shared contract with the Flutter side.
- **Endpoints (docs/archive/api-plan.md):** 1 `GET /health`, 2 `GET /tickers`, 3 `GET /tickers/{ticker}/bundle?as_of=`, 4 `GET /evidence/{id}`,
  5 `GET /tickers/{ticker}/prices`, 6 `GET /model/health`, 7 `POST /model/test` (optional). Build order is the numbering; 1-3 are the minimum.
- **A wording correction:** the plan says the API returns "the existing Pydantic models". `mizan/schemas.py` defines frozen Python dataclasses,
  which FastAPI serializes directly; the contract (the six item fields, the three bundle fields) is unchanged.
- **CORS:** not enabled; a Flutter desktop app is not subject to it. A Flutter web build would need it (docs/archive/api-plan.md).
  **Changed 2026-10-16:** enabled for `http://localhost` and `http://127.0.0.1` on any port plus `MIZAN_CORS_ORIGINS`, GET and POST
  only, for a Flutter web build served from localhost (at Shahzeb's request).
- **Enforced by:** `api/`, `tests/test_api*.py` (TestClient, no network, no GPU), and the no-network test that fails if any endpoint opens a socket.

## D12. Development model on the Mac, target model on the GPU box (2026-10-15)
- **Decision:** development runs `qwen3:4b-instruct` (4.0B parameters, Q4_K_M) on a MacBook M1 with 8 GB RAM, served by Ollama over the
  home network. The target stays `qwen3:8b` on the RTX 3080 box. The two differ only by `MIZAN_OLLAMA_URL` and `MIZAN_OLLAMA_MODEL`
  (`api/config.py`); no code change is needed to switch.
- **Reasoning:** the dev laptop has no GPU, and the 8B model (about 5.2 GB) does not fit comfortably in 8 GB of shared memory.
- **Facts checked on 2026-10-15:**
  - the 4B model was pulled with Ollama on the MacBook M1 (8 GB); `ollama ps` shows 100% GPU (Apple GPU), context 4096; it is served at
    `http://192.168.100.95:11434` on the home network;
  - from the Windows laptop, `GET /model/health` returned reachable true, model_available true, latency about 55 ms; `GET /health`
    returned status ok, snapshot demo-v3, 976 items, verified true; 313 tests pass;
  - Ollama's tags page lists plain `qwen3:4b` as a thinking build, so we use the `qwen3:4b-instruct` tag, and the planned chat call
    will send `think: false`.
- **Rule:** results from the 4B must be labelled with the model tag and never mixed with 8B results.
- **Enforced by:** `api/config.py` settings only; nothing else in the code depends on the model name.
- Agreement with Isam: [to confirm].

## D13. POST /ask: a fixed evidence budget, and ungrounded answers are rejected (Shahzeb, 2026-10-16)
- **Decision:**
  - The model sees evidence chosen by `select_context` from the as-of bundle under a budget of **2500 estimated tokens**
    (`MIZAN_ASK_BUDGET_TOKENS`). `ask()` receives a bundle built by `store.bundle(ticker, as_of)` and only narrows it, so no-look-ahead
    and ticker isolation stay in the retrieval layer.
  - **An answer that cites an evidence id the model was not shown is rejected.** So is one with no claims, or a claim with no id, unless
    the model says the evidence is insufficient. The model gets one corrective retry naming the problem (until 2026-10-16 also the allowed ids, see the update below); a second
    failure raises `UngroundedAnswer` and the API answers 502 naming the rejected ids. Nothing is silently dropped or repaired, apart
    from trimming spaces and square brackets around an id.
- **Reasoning for 2500 (Claude Code, from the request):** the context is 4096 tokens (Shahzeb's measurement on the Mac, 2026-10-16, and
  the `MIZAN_OLLAMA_NUM_CTX` default). The answer may use up to 512 (`num_predict`; 1024 since the update below), leaving 3584 for the prompt; 2500 goes to evidence
  and about 1,000 to the instructions, the item headers, the question (up to 500 characters) and the chat template. `select_context`
  counts 3 characters per token, which is pessimistic for English text.
- **Measured offline (2026-10-16, no model call):** for OGDC as of 2026-09-08 and the question "What did OGDC announce about its annual
  results?", the selector shows 17 of 129 items (2469 estimated tokens; 92 price rows, 15 announcements and 5 report sections left out)
  and the whole prompt is 8,823 characters: about 2,200 tokens at 4 characters per token, about 2,940 at 3. The real token count is
  [to confirm on the real model] (`prompt_tokens` in the response).
- **Update 2026-10-16 (Shahzeb's first real run, `qwen3:4b-instruct` on Ollama, context 4096):** `POST /ask` failed with "the reply was
  cut off at the 512-token limit" on both attempts. Changes: the output cap is a setting, `MIZAN_OLLAMA_NUM_PREDICT`, default **1024**;
  the prompt asks for at most 2 sentences and at most 3 claims of one short sentence each, citing ids exactly as shown; and **neither
  retry resends the bad reply any more**. The JSON retry in `OllamaClient` sends the original messages plus one note naming the problem
  (for a cut-off reply, also "keep it within 1024 tokens"); the grounding retry in `ask()` sends the original messages plus one note
  naming the problem, without the allowed-id list (the ids are already shown in square brackets in the evidence). The end of the
  unusable reply (last 200 characters) goes to the server log, never to the API error.
- **Context arithmetic (Claude Code, measured offline 2026-10-16 on demo-v3, OGDC as of 2026-09-08, question "What did OGDC announce about
  its annual results?"):** prompt 8,959 characters (instructions 830, evidence 8,071 for 17 items, question 58). At the pessimistic 3
  characters per token, plus about 10 tokens of chat template per message (assumed, not measured): first call about 3,020 tokens + a
  1024-token cap = about 4,040, under 4096. **The old retry did not fit:** it added the first reply (up to 1024) and a note listing all
  17 ids (748 characters, about 250 tokens): about 5,330. The new retry note is 277 characters (about 90 tokens) plus any rejected ids:
  about 4,140 with a full 1024-token reply, so **still about 50 tokens over at 3 characters per token** (about 200 over with a 500-character
  question); at 4 characters per token it is about 3,400 and fits. It only overflows if the reply really uses the whole cap, which the
  short-answer prompt is meant to prevent. Real token counts are [to confirm] (`prompt_tokens` in the /ask response). If it is a
  problem: `MIZAN_ASK_BUDGET_TOKENS=2300` gives room even at 3 characters per token, or raise `MIZAN_OLLAMA_NUM_CTX`. What Ollama does
  when prompt plus reply exceed `num_ctx` has not been checked [to confirm].
- **Why reject rather than filter (Claude Code, from the request):** a cited id outside the evidence shown is either invented or comes
  from outside knowledge; removing it would hide that and keep a claim with no support. The faithfulness component needs every claim to
  point at evidence that was really given.
- **What it does not check:** whether a claim's wording is supported by the item it cites, and whether numbers in the answer appear in
  the evidence. The prompt asks for both; the code does not verify them (that belongs to the faithfulness layer, out of scope for the mid).
- **Enforced by:** `mizan/llm/ask.py` (`grounding_problems`, `UngroundedAnswer`), `api/main.py` (`POST /ask`), `tests/test_ask.py` and
  `tests/test_api_ask.py` (marker items dated after `as_of` or of another ticker never appear in any message sent to the fake model,
  and citing them is rejected).
- Tested with `FakeLLM` only; not yet run on the real model. Agreement with Isam: [to confirm].

## D14. No AI co-author trailer in commits; earlier trailers removed (Isam, 2026-10-15)
- **Decision:** commit messages credit only team members. The Claude co-author trailer was removed from the 18 earlier commits by rewriting
  commit messages only (file contents, authors and dates verified unchanged) and force-pushing `main` and `retrieval/fetcher-and-search`
  with a lease on 2026-10-15. AI use is disclosed in `docs/ai_usage_log.md` instead. Also in CLAUDE.md (working agreements).

## D15. Normalized BM25 is the default search (2026-10-15)
- **Decision:** the context selector and the demo use BM25 over stemmed words with finance abbreviations (`mizan/retrieval/lexical.py`);
  plain BM25 stays selectable (`--retriever bm25`).
- **Reasoning:** it scored higher on both gold sets on snapshot `demo-v3` (recall@5 / MRR: original 0.83/0.85 -> 0.87/0.86; held-out
  0.69/0.71 -> 0.78/0.74). Caveats: small sets, one held-out query got worse, and part of the abbreviation list was motivated by
  held-out failures. Embeddings are not built (decision open).

## D16. The data is a one-time pull; no refresh during a decision (Isam, 2026-10-15)
- **Decision:** the pipeline is run when someone builds a snapshot; nothing refreshes automatically and a decision does not trigger a refresh.
  Isam: "the current pipeline is fine". The incremental-refresh design discussed on 2026-10-15 was not built.
- **Consequence:** the data stops at prices 2026-10-13 and announcements 2026-10-15 until a new snapshot is built with `--live`.
- **Status (2026-12-03):** partly superseded by D23 (2026-12-01): a central Postgres store run by Isam, with a refresh schedule he controls. The one-time-pull rule stood until then.

## D17. Demo data is shared out of band as a zip, never through git (Isam, 2026-10-16)
- **Decision:** teammates get `mizan-demo-data.zip` (snapshot `demo-v3/items.jsonl` and `data/cache/prices/`, about 380 KB), kept outside
  the repo and checked against the committed manifest hash. It contains PSX data: team only, not public (D4).
- **Status (2026-12-07): superseded by D23.** No zip is handed out any more; teammates read the database with the reader URL. (The 2026-12-03 note
  had kept the zip as a fallback.)

## D18. ENGRO dropped and OCR dropped (Isam, 2026-10-15)
- Recorded as updates to D5 and as D9; listed here so the decision index is complete.

## D19. FaithfulTrader brought into this repo under `trader/`, joined to Mizan by a bridge (team, 2026-12-01)
D14 to D18 are above (merged from branch `docs/post-mid-status`, 2026-12-03); the post-mid plan drafted on that branch as D19 is now D22.
- **Decision:** Shahzeb's FaithfulTrader (bull / bear / judge debate, the faithfulness layer (up to five checks), portfolio builder, testkit, Next.js
  UI; built in November from this repo's code) is added under `trader/` with `git subtree add`, keeping its 58 commits. Isam agreed
  (relayed by Shahzeb, 2026-12-01). A bridge (`trader/backend/app/bridge/mizan.py`) lets the debate read a Mizan snapshot and use Mizan's
  normalised BM25; both sides' code is otherwise unchanged and nothing was deleted.
- **Reasoning:** the FYP promises the debate and the faithfulness evaluation on a local model; FaithfulTrader already implements and tests
  them (1,033 tests before the bridge), and porting it file by file into `mizan/` would take days. One repo keeps every member's commits in
  one history and lets the debate cite the same evidence ids the Mizan API serves.
- **How:** `EVIDENCE_SOURCE=mizan` (FaithfulTrader setting) builds its evidence store from a verified Mizan snapshot; `DEBATE_QUESTION_RANKER=
  mizan_normalized` ranks evidence against a debate question with Mizan's tokenizer (D15). Defaults keep FaithfulTrader's old behaviour.
  Run guide and limits: `docs/integration.md`.
- **Checked with fakes only (2026-12-01):** Mizan 448 passed, 2 skipped; FaithfulTrader with the bridge 1,055 passed, 6 skipped (they need its
  git-ignored snapshots). **Not yet run on a real model or real data.**
- **Open:** two APIs on two ports (8000 Mizan, 8001 FaithfulTrader) because they pin different FastAPI/Pydantic versions; the duplicated
  fetcher, Ollama client and BM25 inside `trader/` are to be merged after the demo.
- **Wording corrected 2026-12-03:** this entry first said "four-check". `trader/backend/app/faithfulness/report.py` lists five checks (`CHECK_ORDER`: grounding, alignment, decision, consistency, flip; the last two only at level L2), so the docs now say "up to five checks", as `trader/README.md` does.

## D20. Hybrid search (BM25 + local embeddings) is a planned RAG step (Isam, 2026-10-20)
- **Decision:** retrieval for RAG combines BM25 with embeddings from a local embedding model. The embeddings are stored as a numpy index,
  one per snapshot, rebuilt deterministically, and the result is measured against the BM25 baseline on the same gold sets. BM25-only
  stays selectable. No vector database (local or cloud).
- **Reasoning:** BM25's known misses are paraphrases (held-out recall@5 0.78), which embeddings address. At our size (about 1,000 items,
  a few thousand chunks) brute-force search in numpy is fast enough, so a vector database adds a service without improving quality;
  a hosted one would also copy PSX data to a third party (D4).
- **Order (docs/rag-plan.md):** `/ask` on the real model, context-length test, gold-set baseline, price-row compression, hybrid search,
  chunking.
- **Status (2026-12-03):** the "no vector database" line is under review: Isam earlier said he wants a vector database for RAG. Partly superseded by D23 (2026-12-01); open question recorded there.

## D21. The GPU box is the shared backend (Isam, 2026-10-20)
- **Decision:** the API runs on the GPU box, next to the model, with the snapshot, caches and embedding index stored only there.
  Teammates call it over the LAN or over a private Tailscale network instead of keeping their own copy of the data. No vector database.
- **Consequences:** the chart and benchmarking teammates need no local PSX data; the zip hand-out (D17) becomes a fallback. The API has no
  authentication, so it must only be reachable from the team's own machines (Tailscale or a firewalled LAN), never exposed to the
  internet; it serves PSX-derived text (D4). Still no live fetching from a request (D11).
- **Open:** set-up steps on the box (who, when), and whether the university LAN allows it or Tailscale is needed.
- **Status (2026-12-03):** partly superseded by D23 (2026-12-01): the market-evidence store is to be a central Postgres run by Isam, so "stored only on the GPU box" no longer holds for the data. The model still runs on the GPU box, and the no-authentication rule (never expose the API publicly) stands.

## D22. Post-mid plan: RAG (Isam), chart view, model latency/benchmarking (2026-10-20)
- **Numbering:** drafted 2026-10-20 as D19 on branch `docs/post-mid-status`; renumbered D22 on 2026-12-03 because D19 was taken by the FaithfulTrader integration decision on `main`.
- **Decision:** after the FYP-1 Mid the work splits three ways: Isam builds retrieval-augmented generation over the as-of bundle
  (`docs/rag-plan.md`); a teammate **[name]** builds a TradingView-style price chart in the Flutter app from `GET /tickers/{ticker}/prices`;
  a teammate **[name]** measures latency and compares local models (sizes, quantisations) on our hardware, results in
  `docs/model-benchmarks.md`. Multi-agent debate and the faithfulness layer are still not in scope; SBP/macro data remains planned.
- **Consequences:** the mid plans (`retrieval-plan.md`, `mid-and-next-plan.md`, `rubric-mid.md`, `api-plan.md`) moved to `docs/archive/`;
  the endpoint list is now `docs/api.md`. RAG builds on the existing `select_context`, `ask()` and `POST /ask` (D13) rather than
  replacing them. Benchmarks and RAG use the same `LLM` interface and a fixed set of test questions; every reported result names its
  model tag and quantisation, and one model will be fixed for the faithfulness experiments (to be recorded here).
- **Open:** the two teammates' names; whether `stance` is added to the `/ask` response (agree with the frontend teammate).
- **Status (2026-12-03):** the sentence "Multi-agent debate and the faithfulness layer are still not in scope" is out of date: FaithfulTrader (debate and faithfulness layer) was brought in as D19 on 2026-12-01.

## D23. One central Postgres data store, run by Isam (Isam, 2026-12-01)
- **Decision (as Isam described it):** the pain is that cached PSX data is copied to teammates by hand (the zip, D17). The market-evidence data goes
  into one central Postgres database that Isam runs himself on a server he manages. He controls the refresh schedule; teammates read the data
  through the API or a database URL instead of scraping or copying files.
- **Partly supersedes:** D16 (one-time pull, nothing refreshes) and D17 (zip hand-out; fully superseded on 2026-12-07), and the "stored only on the
  GPU box" part of D21. D20's "no vector database" is under review (see open).
- **Two stores, kept separate:** market evidence (this decision, Isam's server) versus user data (the Flutter app's per-user portfolio data, which
  already lives in Supabase Postgres).
- **Code today (checked 2026-12-03, nothing changed by this decision yet):** `trader/backend/app/db.py` uses SQLModel on SQLite by default, with a
  `DATABASE_URL` override and an `ALTER TABLE ADD COLUMN` helper; the evidence snapshots are `items.jsonl` files on disk
  (`mizan/retrieval/store.py`, `trader/.../evidence/snapshot.py`), not tables.
- **Open (not decided; the analysis is the assistant's):**
  - Vector database for RAG: Isam earlier said he wants one (familiar, low effort, room for other data types). That conflicts with D20 and D21 as
    written. Suggestion, not a decision: pgvector inside the same Postgres would satisfy both wishes.
  - Schema: the `EvidenceItem` fields (`id`, `ticker`, `source`, `type`, `date`, `text`) or FaithfulTrader's superset (`kind`, `market`, `value`,
    `values`, qualitative fields); the bridge (`trader/backend/app/bridge/mizan.py`) already converts between them.
  - Access: a database URL means credentials. Keep the server on a private network (Tailscale or a firewalled LAN) with a read-only role for
    teammates, in line with D21.
  - Server details (host, refresh schedule): [Isam to fill in]. Nothing about the server is recorded here.
  - Scope for 2026-12-10: keep it minimal (a `DATABASE_URL` and a loader from existing snapshots); no rewrite. Built 2026-12-06 within that scope:
    the loader and an optional `SnapshotStore.from_database`; files stay the default; `bundle()`, the as-of and ticker rules are unchanged.
- **Status (2026-12-06):** the `evidence` schema and the roles `mizan_writer` and `mizan_reader` exist on the shared Supabase Postgres (the setup script
  ran; `evidence` is not in the Data API's exposed schemas). Schema chosen: `evidence.snapshots` + `evidence.items` keyed by (snapshot name, id), the
  `EvidenceItem` fields only, no vector column (`docs/evidence-schema.md`). `demo-v3` is loaded. The "server details" open point is partly answered
  by this (a Supabase project, not a machine run by Isam); the refresh schedule is still open.
- **Status (2026-12-07), centralised:** `evidence.prices` (the listed columns plus `is_anomaly`, which the `/prices` response needs) holds the 7 cached
  tickers, 16,895 rows. With `MIZAN_EVIDENCE_SOURCE=database` the Mizan API reads the snapshot and prices from the database, and the trader bridge reads
  the snapshot. Trader never read Mizan's price CSVs, so nothing there changed for prices. The jsonl and CSV code paths stay for tests and for building
  new snapshots; they are not handed out. The ticker list (`data/ticker_names.json`) is still a file, committed to git. Checked: see `docs/status.md`.
- **Low-priority note, not a task (Isam, 2026-12-03):** data versioning. Faithfulness is scored inside one run against that run's own evidence, so a
  refresh cannot change an existing score, and `debate_runs` already stores a `bundle_hash` per run (`trader/backend/app/agents/storage.py`).
  Re-running an old debate after a refresh may see different data (the hash shows it), and comparing runs made weeks apart has data drift as a
  possible confound. No-look-ahead still filters on the item `date`, not on any ingestion time.
- **Also recorded (Isam's idea, not decided):** Isam sees Ikhlaas as a practical app and is weighing a CPU-only fallback with free hosted model APIs
  (for example Groq) for users without a GPU, running a portfolio analysis once or twice and reusing the stored result for follow-ups.
