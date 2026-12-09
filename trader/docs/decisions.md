# Decisions

Each entry: decision, who and when, reason. Lines proposed by Claude and not yet confirmed by the user say "user to confirm".

## D1. Python 3.12 installed alongside 3.13 (user, 2026-11-11)
Only 3.13.5 was installed; the user chose to install 3.12 (`winget install -e --id Python.Python.3.12`, got 3.12.10).
The venv is `.venv` at the repo root, made with `py -3.12 -m venv .venv`.

## D2. Market-level items use ticker `MACRO` (Claude, user to confirm, 2026-11-11)
Same convention as the teammate backend, so its bundle code and tests port directly. Kind is `macro`. Bundles for a
ticker accept only that ticker's items and `MACRO` items; a bundle for `MACRO` itself is refused.

## D3. `market` is `Literal["PSX"]` on items, bundles and predictions (Claude, user to confirm, 2026-11-11)
Adding an exchange is one edit to `Market` in `backend/app/schemas.py` plus its loaders. `Prediction` also carries
`market` (not in the brief's field list) so testkit results can be split by market. `horizon_days = 0` means intraday.

## D4. Rules enforced in the schema itself (Claude, 2026-11-11)
`EvidenceBundle` validates no look-ahead, ticker isolation, same market and unique ids on construction, so no code
path can build a bundle that breaks them. `EvidenceItem` rejects `datetime` (date only), lower-case tickers, unknown
fields. `Prediction` requires `range_low <= expected <= range_high` and at least one citation unless it abstains.

## D5. Keep `httpx` although Starlette now prefers `httpx2` (Claude, user to confirm, 2026-11-11)
The brief names httpx. With fastapi 0.162.4, `fastapi.testclient` warns "Using `httpx` with `starlette.testclient` is
deprecated; install `httpx2` instead." The teammate repo already pins `httpx2==2.13.1`. Tests pass with one warning;
revisit if it becomes an error.

## D6. Only `fake` LLM provider until Prompt 2 (Claude, 2026-11-11) — superseded by D14 in Prompt 2
`get_llm()` raises a clear `LLMUnavailable` for any other `LLM_PROVIDER`, so nothing silently falls back.

## D7. One accent colour: blue (Claude, user to confirm, 2026-11-11)
`--primary` is blue in light and dark. `--gain` (green) and `--loss` (red) exist for gains and losses only; status
badges do not use green or red.

## D8. First-visit AI warning gate in the browser (Claude, 2026-11-11)
The warning is a banner on every page and a dialog on first visit that needs a tick and "Continue"; acceptance is
kept in `localStorage` (`faithfultrader.aiWarningAccepted.v1`). Bump the version suffix if the wording changes.

## D9. Frontend generator defaults (Claude, 2026-11-11)
`create-next-app@latest` gave Next.js 16.4.6, React 19.3, Tailwind 4.3. `shadcn init --defaults` gave the
`base-nova` style (Base UI primitives, not Radix) and the `cn` package (shadcn-ui/cn) instead of clsx + tailwind-merge.
The generated `frontend/AGENTS.md` (Next.js agent notes) is kept; `next dev` re-creates it anyway.

## D10. Tests block the network (Claude, 2026-11-11)
`backend/tests/conftest.py` makes non-loopback socket connects raise, removes settings variables from the
environment, and builds `Settings(_env_file=None)`, so tests never use real keys or `backend/.env`.

## D11. SQLModel pinned, no tables yet (Claude, 2026-11-11)
The first tables arrive with the portfolio and outcome-tracker prompts; no empty database code now.

## D12. Prompt numbers in `docs/reuse.md` are provisional (Claude, user to confirm, 2026-11-11)
P2 LLM layer (given), P3 quant data, P4 qual data, P5 evidence store, P6 debate: a guess until the prompt list is set.

## D13. `git push` denied for the PowerShell tool too (Claude, 2026-11-11)
This machine exposes both a Bash and a PowerShell tool to Claude Code, so `.claude/settings.json` denies
`PowerShell(git push:*)` as well as `Bash(git push:*)`.

## D14. Swappable LLM layer (Claude, 2026-11-11)
`get_llm(settings)` returns `fake`, `groq`, `gemini`, `openrouter` (one OpenAI-compatible httpx client), `anthropic`
(Messages API, forced tool call) or `ollama`. Switch by `LLM_PROVIDER` and `LLM_MODEL` in `backend/.env`; no model name is
hard-coded. A missing key raises `AuthError`, an empty `LLM_MODEL` or unknown provider a clear `LLMUnavailable`. Every call
returns the object plus `LLMMeta` (`complete_json_with_meta`); `complete_json` returns only the object. A wrong model name
raises `ModelNotFound` listing what the provider offers (from its models endpoint) and the server's own reason.

## D15. Model names in use (Claude chose from the live model lists; user to confirm, 2026-11-11)
Self-test passed with Groq `openai/gpt-oss-120b` (770 ms) and Gemini `gemini-3.5-flash` (3.4 s); `gemini-3.1-flash-lite`
also passed. Not usable: Gemini `gemini-2.5-flash` (listed, but Google answers 404 "no longer available to new users") and
`gemini-3.8-flash` (no answer within 60 s in the self-test nor within 120 s in a direct probe, 2026-11-11; may be a
temporary overload). Put the chosen names in `backend/.env` yourself.
Model lists change often, so the names are config, never code.

## D16. Structured output order and retries (Claude, 2026-11-11)
OpenAI-compatible providers: JSON-schema `response_format` (`strict: false`, because Pydantic schemas are not
strict-mode compatible), then JSON mode, then plain text with the schema in the prompt; a 400/422 that is not about the model
steps down one level for the life of that client. Output is validated with Pydantic; on invalid output one retry with the
validation error appended, then `InvalidOutput`. HTTP: retry only 429 and 5xx, max 3 tries, backoff 1 s then 2 s, `Retry-After`
honoured but never waited for beyond 30 s (then `RateLimited`). Timeouts and connection errors are not retried.

## D17. Rate limit and cache (Claude, 2026-11-11)
`LLM_RPM` (default 10, 0 = off) is a sliding 60 s window per provider shared by the whole process. `LLM_CACHE=true` answers
repeats from `data/cache/llm/`. The key is provider, model, system, user, schema name, temperature, plus the schema JSON
(so editing a schema is a miss). Only validated successes are written. The `/model/health` check caches successes for 30 s and
never failures, so a fix shows immediately.

## D18. Keys are masked (Claude, 2026-11-11)
Keys are `SecretStr` in settings, held privately by the client, absent from `repr` and `name`, and removed from every error
message by exact match plus key-shaped patterns (`gsk_`, `AIza`, `sk-`, `Bearer ...`). Nothing is logged.

## D19. Token budgets, per model (Claude, 2026-11-11)
Free tiers limit tokens as well as requests (Groq `openai/gpt-oss-120b`: 30 requests and 8,000 tokens per minute, 1,000
requests and 200,000 tokens per day; every model has its own quota). `LLM_TPM` (default 6000, below the 8,000 so estimates
can be a little off) is a sliding 60 s window per provider and model. Before a call the tokens are estimated as (system +
user + schema JSON characters) / 4 plus `LLM_MAX_OUTPUT_TOKENS`; after it the estimate is replaced by the provider's real
`usage`. A used-up budget waits (info log line with the wait) instead of failing. A single call bigger than the whole budget
is clamped to it, so it goes when the window is empty and never waits forever. `LLM_RPM` stays per provider (shared by the
fallback models, which is the safe side). Ollama is local and gets no token budget.

## D20. Daily counter and QuotaExhausted (Claude, 2026-11-11)
`LLM_TPD` (default 150000, below 200,000; 0 = off) is counted per provider and model in `data/cache/llm_usage.json`
(git-ignored), so a restart keeps the count. "Today" is the UTC day, a client-side approximation: providers reset on their own
clock, so treat the reset time as "about". The check runs before each model answer: when used >= `LLM_TPD`, `QuotaExhausted`
names the model, the numbers and the reset time (next 00:00 UTC). A call may overshoot by one answer; the provider's own 429
then becomes `RateLimited`, which also triggers the fallback. Requests counted are model answers asked for (a corrective
re-ask counts as one more), not HTTP retries. Calls answered from the response cache cost nothing and are not counted.

## D21. Fallback models stay inside one provider (Claude, 2026-11-11)
`LLM_FALLBACK_MODELS` (comma-separated) are tried in order on `QuotaExhausted`, `RateLimited` (after the HTTP retries) and
`ModelNotFound`; any other error is raised as before. `FallbackLLM` refuses to be built from two providers, so there is no
silent cross-provider fallback (switching provider stays a manual change of `LLM_PROVIDER`). The answering model is
`meta.model`, the failed ones are `meta.fallback_from`; each switch is a warning in the log, and the response cache keeps the
record. If every model fails, the error lists each model with its reason. `LLM_MAX_OUTPUT_TOKENS` (default 1200) is sent on
every call (`max_tokens`, Anthropic `max_tokens`, Ollama `num_predict`); a reasoning model may need more.

## D22. Price sources: one interface, `psx_dps` primary, `psxdata` fallback, never fall back after a refusal (Claude, 2026-11-11; user to confirm)
- **Interface:** `PriceSource.fetch_history(symbol, kind)` returns a raw full history (one request). Live switch, throttle, validation, cache
  and the fallback policy live once in `PriceLoader` / `PriceService` (`app/data/quant/prices.py`), so both sources get identical
  guarantees. Cache is per source (`data/cache/prices/<source>/`); items are stamped with the source that actually supplied the rows.
- **Choice (setting `PRICE_SOURCE`, default `psx_dps`):** the 2026-11-11 comparison (`docs/data-sources.md`) gave identical rows
  (0 of 24,315 differ) and no failures for either, so the decision rests on control: our source puts every request through one
  throttle, one project User-Agent and one stop-on-refusal rule. psxdata is the fallback.
- **Fallback rule:** used on server errors, timeouts, changed pages and empty results; with live fetching off, only the fallback's
  cache is read. **A `BlockedError` is never answered by the other source**: both call the same host, so that would be working
  around a refusal (D3, D7). The run stops and says so.
- **Not a copy:** the teammate's `prices.py` only wraps psxdata, so there was no raw-PSX price fetcher to copy. `PsxDpsSource` is new
  code on the copied `PoliteClient` and `DpsSession`; the endpoint (`POST /historical`, form field `symbol`, HTML table) is the one
  psxdata's own source documents, and it was confirmed by the live run.
- **psxdata's User-Agent** is a Chrome string by default, against D7. `PsxdataSource` replaces it on both of its sessions, turns off
  `trust_env` (no proxy from the environment), never passes `proxy=`, and skips psxdata's own `~/.psxdata` cache. This reaches
  into private attributes (`_session`) of a pinned version; a test fails if the pin moves.
- **Price limit:** `PRICE_LIMIT_PCT` default 10, from the data (33 exact +-10.00 % moves in three years, none between 10.05 % and 11 %).
  The earlier default of 7.5 % would flag ordinary limit moves. **You still confirm it against PSX rules.** A move beyond limit plus
  `JUMP_TOLERANCE_PCT` (1 point) is labelled a suspected unadjusted bonus or split, not a return.
- **Index history** comes from the same `/historical` endpoint (KSE100, BKTI, OGTI) through `psx_dps` (psxdata was not retried for an index);
  identical duplicate rows are dropped with a warning (recorded in the cache metadata and the manifest), conflicting duplicates are rejected, and a rejected response is kept in `data/cache/prices/<source>/rejected/` for diagnosis.
- **Today's row:** a row dated today (Pakistan time) fetched before 17:00 is dropped, since it may be intraday.

## D23. As-of rules for macro and global series (Claude, 2026-11-11; user to confirm)
- `as_of = D` means after the PSX close on D, Pakistan time. Price, index and indicator items are dated D.
- A US or other overseas market value for day D is dated the **next PSX trading day after D** (Friday value: Monday, or Tuesday if
  Monday is a PSX holiday), because the US session ends after the PSX session of D. The calendar is the union of cached stock
  dates, so it knows PSX holidays inside the cached range; past it, it uses the next weekday, which can only date an item on a
  closed day and never earlier than the first session that could know it.
- Series published late wait longer: configured calendar-day lags added before "next trading day after": Brent 9, broad dollar
  index 7 (weekly releases; **unverified**, chosen to be on the safe side). FRED's vintage / initial-release dates are not used
  because the docs read do not define `output_type=4`. Revisions are not tracked: we hold the value as fetched.
- SBP USD/PKR: the publication time is not stated by Frankfurter or SBP's page, so the value for D is dated D + `USDPKR_LAG_TRADING_DAYS`
  (default 1).
- Every macro source is optional and independent; `availability` (and the manifest, and `GET /market/context`) says which are
  unavailable and why, and flags a series whose newest observation is more than 7 days old.
- Tested: Friday to Monday, Monday holiday to Tuesday, weekly lag, SBP lag setting, a bundle with `as_of` Friday refusing the item.

## D24. FRED is off until you decide (Claude, 2026-11-11) - superseded by D27: FRED was removed
FRED's API terms (read 2026-11-11) forbid storing, caching or archiving FRED content and limit the free API to personal,
non-commercial use. This project caches every fetch (CLAUDE.md rule 7) and freezes snapshots, and your Prompt 3 asked for the four
FRED series. The loader exists and is tested with fakes, but `FRED_ENABLED` defaults to false and FRED was never called. Options:
(a) keep it off and say so in the report; (b) write to FRED for permission; (c) replace the four series with another free source
(oil, VIX, dollar index and US yield are all available elsewhere, each with its own terms). Having `FRED_API_KEY` set is not
enough to turn it on.

## D25. Indicator items carry a `values` dictionary (Claude, 2026-11-11)
`EvidenceItem` has one `value`, but an indicator summary holds about 20 numbers. A new optional field `values: dict[str, float]`
holds them (`value` is the close). Flags are 0 / 1 numbers inside it (`limit_proximity` is -1, 0 or 1; `jump_20d`, `jump_252d`).
The text repeats the numbers with the source and the date. **Prompt 6's faithfulness number check must read both `value` and
`values`.** Backwards compatible: the field defaults to None and nothing earlier used it.

## D26. API reads a snapshot, not a data source (Claude, 2026-11-11)
`/tickers`, `/tickers/{t}/prices`, `/tickers/{t}/indicators`, `/market/context` read the active snapshot (`SNAPSHOT_NAME`, default
the newest in `data/snapshots/`), verified against its manifest hash, through `SnapshotReader`, which holds no source object.
`as_of` defaults to the newest item date in the snapshot. Unknown ticker: 404; bad dates: 422; no snapshot, a ticker missing from
it, or a tampered file: 503 with the message and the command to run. A test sets `LIVE_FETCH=true` with counting fakes and asserts
zero calls. The builder trims price histories to the snapshot's `end`, so a frozen snapshot never holds later rows, and it
computes indicators on the full history before the window (warm-up) while emitting items only inside it.

## D27. Official global series instead of FRED, a verified universe, corporate-action adjustment, dated price limit (Claude, 2026-11-11; user to confirm the points marked)
Supersedes D24 (FRED) and changes D23 (lags) and the price-limit paragraph of D22.
- **Global series (terms read 2026-11-11, `docs/data-sources.md` "Terms read for the replacement sources").** Used: US Treasury 10-year par
  yield (CSV per year, no restriction found), EIA Europe Brent spot (keyless `.xls`, public domain with acknowledgement, bots must not hit
  it excessively), Federal Reserve H.10 broad dollar index (daily table, public domain, cite the Board). **Skipped: Cboe VIX**, whose
  terms (`cboe.com/terms` section 2, `cboe.com/global-disclaimers`) forbid storing content or index values without written permission, and we
  cache and freeze everything; `availability` and the manifest say so. **Skipped: SBP** pages, which answered 403 to every automated fetch.
  FRED removed from the defaults and its client and tests deleted; `FRED_ENABLED=false` stays and has no effect.
  New dependency: `xlrd` (reads the `.xls`; BSD licence). The binary EIA file is cached as normalised `date,value` text.
- **As-of rules (D23 update).** Treasury: one-day rule. EIA Brent: next trading day after observation + 9 days (from one workbook's
  release metadata; the EIA schedule is not verified). Fed H.10: released Mondays 4:15 p.m. US time for the previous business week; the value for
  D is dated the next PSX trading day after (first Monday after D) + 1 day, which also covers a federal-holiday Monday. Every item carries
  `values["age_days_at_item_date"]`; `/market/context` has a `series` list with the age of the newest value on the requested `as_of`.
- **Corporate actions.** A move beyond the day's limit + 1 point is a break. A downward break explained to within `ADJUST_RESIDUAL_PCT`
  (5) by exactly one ratio in (1.25, 1.5, 2, 4, 5, 10) is adjusted: earlier prices divided, earlier volumes multiplied, in the calculations only.
  **Point-in-time:** the adjustment seen on date d uses only breaks up to d, so no look-ahead (a test truncates a series with a split and compares
  every indicator). `close` is always the raw printed close; level indicators (ATR, SMA20, SMA50) are expressed in the prices printed on that date.
  Anything else (upward, no clean ratio, two ratios fit) is not adjusted and windows that cross it are NaN in the indicators (ATR and RSI use 5 x
  their length because their recursion never fully forgets). The items say which case applies. **The factor is inferred from prices alone; the
  clean-ratio list, the 5 % residual and the 1-point tolerance are my choices.** Cash dividends are never adjusted, and the large drops that are
  probably cash dividends fall into "not adjusted" and lose their windows. Not handled: reverse splits, several events within one window beyond
  compounding, events smaller than the limit.
- **Price limit.** `PRICE_LIMIT_SCHEDULE` = list of (start date, percent); default `[("2023-11-11", 10)]`. **You must confirm it against the PSX
  rulebook.** No older value is guessed; earlier dates use the earliest entry and the item text says the date is outside the schedule.
- **Universe.** All 29 tickers checked live (history and company page). All trade through 2026-11-11 and the names match; ENGRO (in the
  earlier comparison, not in the universe) is ENGROH. Five illiquid names dropped (median traded value under 100 million PKR over 120 sessions),
  ENGROH added: 25 stocks. Index membership is not shown by the source and is not recorded. The 100 million PKR threshold is my choice.
- **USD/PKR.** Frankfurter kept with STALE and an explicit age (item text and API). No fresher official source found that automated access is allowed to use.
- **Not done / open for you:** confirm the price limit and start date; decide whether to ask Cboe for permission (VIX) or leave it out; the EIA
  Thomson Reuters source is unverified and EIA wants a contact in the bot's User-Agent (`CONTACT_EMAIL` is your decision); read SBP's terms in a browser.

## D28. Price limit schedule from the PSX notice (user, 2026-11-12; supersedes the price-limit bullet of D27)
`PRICE_LIMIT_SCHEDULE` default is now `[["2023-11-11", 7.5], ["2024-05-27", 8.0], ["2024-06-10", 8.5], ["2024-06-24", 9.0], ["2024-07-08", 9.5], ["2024-07-22", 10.0]]`.
Source: PSX notice reported by ProPakistani on 2024-05-21 (7.5 % stepping up to 10 % in five fortnightly steps, 27 May to 22 July 2024).
The 7.5 % before 27 May 2024 is the notice's "existing level"; no change after July 2024 has been checked (the exact +-10 % moves in the data
support 10 % since then). Tests that assumed 10 % on every date were changed (config default, manifest, a dated-limit test). The committed
snapshot manifests were written under the old single entry and were not rebuilt (every date they cover is after July 2024, so no item changes).

## D29. Qualitative sources: what is used, what is skipped, how items are dated, merged and stored (Claude, 2026-11-12; user to confirm the points marked)
- **Terms read first, source by source** (table in `docs/data-sources.md`, "Qualitative sources"). **Used:** PSX announcements, company page tabs and the financial results
  table; Dawn business RSS; GDELT DOC 2.0. **Skipped:** Express Tribune (copyright page forbids re-use), Business Recorder (HTTP 403), Profit and Mettis (no feed), The News (no
  business feed, no terms page), FIPI/LIPI (NCCPL 403; `pakistan.scstrade.com` does not exist; the `www.scstrade.com` page loads by JavaScript from an undocumented endpoint).
- **[Superseded by D32: PSX permission received 2026-11-12, as relayed.] The text below is what was decided before it arrived.** PSX was the exception to decide on. Both PSX sites' terms forbid "spiders, robots ... agents", "systematic retrieval to create ... databases" and, for linking sites, caching, without
  written permission. By your own rule (FRED, Cboe) that is a reason to skip. I did not skip it, because D3 and D7 (the team's decisions of 2026-10-13 and 2026-10-15, recorded in the
  teammate's `docs/sources-and-compliance.md`) knowingly accept low-volume retrieval of exactly these pages with the page's own token, and your prompt names this fetcher and the files to copy.
  The limits of D7 apply: 5 s spacing, project User-Agent, cache, `LIVE_FETCH` off by default, no CAPTCHA handling, no proxy, a second refusal stops every PSX source for the run, nothing raw committed.
  **Open for you:** ask marketdatarequest@psx.com.pk for written permission, or set `QUAL_DISABLED_SOURCES=psx_announcements,psx_company_page,psx_results`.
- **[Superseded by D32: Dawn permission received, as relayed.] Before it arrived:** Dawn was used with a flag. Its terms forbid copying and republishing except for personal non-commercial use and say nothing about feeds or automated access. We keep headline, link, date and
  200 characters of its description (the description is the whole article). If you read that clause as forbidding this, switch `dawn_business` off.
- **The terms switch is code:** `app/data/qual/registry.py` lists every source with the decision and the date read; `SourceGuard.check` raises before any request for a source with `allowed=False`, one
  listed in `QUAL_DISABLED_SOURCES`, or one whose operator refused earlier in the run. A test counts the calls.
- **Failure isolation.** Each source runs on its own; any failure is recorded in the manifest. A refusal (HTTP 401/403/429) keeps what the source had collected, stops that operator's other sources for the run
  and is never retried by another route (the copied client backs off on 429 as in Prompt 3). GDELT answered 429 at 5 s spacing in the live check; it now gets a 10 s gap (`GDELT_MIN_INTERVAL_S`), untested live.
- **Dates and as-of.** `date` is the Pakistan day the source published (the day PSX shows; the Pakistan day of an RSS pubDate); `published_at` carries the time zone when known. `EvidenceItem` refuses an item dated
  before its `published_at`, so a date cannot lie early. As-of D means after the PSX close on D, so an item posted at 17:00 on D is visible at as_of D: **an assumption**, as in the teammate's notes. GDELT's value for UTC
  day D is dated the next PSX trading day (D23 rule), a day that was not finished when fetched is dropped. A test builds a bundle for an as_of and checks that nothing dated later enters it.
- **Schema change (logged on purpose):** `EvidenceItem` gains optional `published_at`, `category`, `matched_alias`, `details` (flat dict of str / number / bool: title, title_class, book closure, ex-dividend date, eps ...)
  and `sources` (a tuple of `SourceRef`); `EvidenceKind` gains `tone` and `flow`. Nothing earlier changes. `app/data/qual/*` builds `announcement` (PSX list, corporate notices), `filing` (results table), `news`, `tone`; `flow` is
  defined and served by `/market/flows` but nothing produces it (FIPI/LIPI skipped).
- **Categories.** PSX's own category is its company-page tab (Financial Results / Board Meetings / Others) and only exists for the newest few rows of each tab; older items have `category=None`. `details["title_class"]` is a
  separate, plain keyword classification of the title (board_meeting, financial_results, dividend_or_bonus, agm_egm, material_information, other).
- **Linking news to tickers:** whole-phrase match of the company name or alias (case-insensitive, "&" = "and", "Limited" and similar dropped only while three words remain, so "Systems Limited" is not the word "systems") or the
  ticker in capitals as a whole word; more than three companies in one headline is a market wrap and is MACRO; nothing matched is MACRO; the matched alias is stored on the item. Aliases are hand-written in `universe.json`.
- **De-duplication.** News: same ticker, within 3 days, title token overlap (Jaccard) of at least 0.6 and at least 3 tokens: one event, earliest kept, all sources and links in `sources`, `details.reports`. Announcements: the same
  normalised title on the same or the next day (a repeated posting), same treatment. Merged ids are in the manifest. A first version merged repeats within 5 days; two different "Material Information" notices three days apart
  would have been merged, so it is 1 day. Results rows: a posting identical in every field but the time is dropped (copied rule), unconsolidated and consolidated rows are both kept.
- **Ex-dividend dates are derived, not shown** (PSX shows book closure only): the last PSX trading day before the closure starts, labelled as derived in the item. Checked against 27 payouts' prices: median realised drop 0.85 times
  the expected one on that day, about 0 on other days; one payout fits worse; the face value of Rs 10 and the payout-code legend (D cash, B bonus, R right, F final, i / ii / iii interim) are assumed. Prices are not adjusted in this prompt.
- **Storage.** Headline, link, date, source and at most 200 characters (`snippet_chars` in the registry: 200 for Dawn) of the feed description; for PSX, the table's numbers and the title. No document text in any item.
  PDFs only with `QUAL_FETCH_PDFS=true` (default off), text local and git-ignored. `reports.py` is copied but not wired in.
- **Snapshots.** `build_snapshot --qual` (cache only unless `--live`) adds the items and a `qual` block to the manifest (per-source status, counts, merged ids, refusals, company names not in the universe; no item text). A qualitative source
  that is not cached is a warning when other sources have items (so a build that a source partly refused can be rebuilt from its cache) and a missing input when nothing at all is cached. A news feed holds only its newest entries: the collector reads every
  cached copy of the feed and merges them by link, so a cache-only rebuild gives the same items.
- **API:** `GET /tickers/{t}/news`, `/tickers/{t}/announcements` (announcements and filings), `/market/flows`, all with `as_of`, `limit`; 404 unknown ticker, 422 bad parameters, 503 with a message when there is no snapshot, it was
  built without `--qual`, or the ticker is not in it. Nothing fetches live (a test patches the client and sets `LIVE_FETCH=true`).
- **New dependency:** `pymupdf==1.28.2` (AGPL-3.0 or a commercial licence; the teammate uses it; used only for the optional PDF text).
- **Not done / open for you:** the PSX and Dawn decisions above; no FIPI/LIPI; GDELT's 429 and the new gap untested; a snapshot for the full 25-ticker universe was not built (the live check covered 5 tickers); results table history only about 6 months; no OCR;
  the legend of the PSX payout codes and the face value are assumptions.


## D30. Qualitative scoring, event-study calibration and signal cards (Claude, 2026-11-12; every number below is an assumption, user to confirm)
- **Where things live.** Scoring: `backend/app/data/qual/scoring/` (events, numbers, lexicon, llm_rubric, finbert, context, pipeline, models). Signals:
  `backend/app/signals/` (event_study, cards, store, usefulness, build). Store: `data/cache/signals/<name>/` (git-ignored: it holds PSX titles and
  quotes; only `docs/` carries results). API: `app/api/signals.py`. Nothing in the store or the API holds a data source or a model.
- **Expected moves are attached at read time**, never stored: a stored event has no as_of. `calibration(as_of)` uses only events whose 5-day window
  ended on or before as_of (advisor review, 2026-11-12). Each event's return uses only prices inside its window, including the jump check.
- **History is typed by rules only.** The LLM sees only news and unclassified announcements dated within `QUAL_LLM_RECENT_DAYS` = 45 of the build end;
  LLM-typed events never enter the calibration (they borrow the rule-typed calibration of their type). Reasons: the backfill (~15,000 titles) does not fit
  the free budget, and an LLM may remember what happened after an old item.
- **Timing.** `QUAL_CLOSE_CUTOFF_PKT` = 13:00: published before it on a trading day -> tradable at that day's close; otherwise, on a closed day or with no
  time -> the next trading day's close. 13:00 is earlier than the regular PSX close; PSX hours on Fridays, in Ramadan and over ten years were **not
  checked**, so the cutoff is chosen to be early (conservative: it can only delay t0).
- **Thresholds.** EPS change: +-3 % in line, +-10 % a full step (direction 0.5 / 1), magnitude 10 % / 30 %. Dividend change +-10 %. Yield bands 1 % / 3 %.
  Bonus bands 10 % / 25 %. Face value Rs 10 (D29). Basis: unconsolidated and "unspecified" compared together. EPS only (PAT units vary in the PSX table).
  No comparison across a price break (inferred split / bonus). Results beat / miss are against the company's own earlier figures (no consensus data).
- **Scorer weights** rules 1.0, LLM 0.8, FinBERT 0.6, lexicon 0.5, LM 0.5. Disagreement = (max - min) / 2 of answering scorers; weight x (1 - 0.5 x disagreement);
  a flag at 0.5. Abstentions (None) are not zeros.
- **Credibility** (`QUAL_CREDIBILITY`): psx_results 1.0, psx_announcements 0.9 (4a stored 0.95 on the items; the scoring table follows the brief), dawn_business 0.7,
  gdelt_tone 0.5, social 0.2. **Relevance:** own PSX item 1.0, ticker match 0.9, name / alias 0.8, MACRO 0.5 without an LLM answer.
- **Novelty:** news repeats (title Jaccard >= 0.8 within 10 days -> 0; >= 0.5 within 5 days -> 0.5; at least 3 tokens). Results row + consolidated twin + "Financial Results"
  announcement within one day = one event. PSX notices otherwise novel (each its own document; generic identical titles such as "Material Information" are different notices,
  as found in 4a).
- **Half-lives** (calendar days, `QUAL_HALF_LIFE_DAYS`): results 10, dividend_or_bonus 10, rights_issue 15, guidance_or_outlook 15, management_or_auditor_change 10,
  board_meeting_notice 3, insider_dealing 5, legal_or_regulatory 15, merger_or_acquisition 20, governance_problem 20, large_contract 10, macro_or_policy 5, sector_news 5,
  rumour_or_opinion 2, other 5. Not fitted to data.
- **20-case rule** (`SIGNALS_MIN_CASES`): fewer rule-typed primary events with a complete window -> "not enough history", no expected move. Bootstrap: 2,000 draws over event
  days, seeded from the key. Daily summary lookback 90 days; attention against the previous 60 trading days, at least 20, flag above z = 2.
- **Event-type list** replaces the skeleton's: beat / miss are outcomes of `results`; discoveries count as `large_contract`; report transmissions, AGMs, briefings and
  routine notices are `other` with their own rule id. MACRO items are not events (no stock-minus-index return) and are reported apart in the summary.
- **Quotes** at most 200 characters, per-source flag `quote_chars` in the registry: PSX and Dawn 200 (the same open terms decision as D29), GDELT 0.
- **LLM budget per run:** 10 calls, 40,000 tokens, batches of 8, 2,400 output tokens a batch (gpt-oss is a reasoning model), temperature 0.2, per-item cache.
- **Loughran-McDonald** behind `QUAL_LM_PATH` (off; academic research use only per its page; never copied). **FinBERT** off, interface only.
- **Backfill.** `python -m app.data.qual.backfill` asks PSX one calendar year per request window; past years are cached once and never fetched again (`load_cached(max_age_hours=inf)`).
  The results table cannot be back-filled (one page, about six months, no archive). History reading (`app.data.qual.history`) is the union of every cached copy, because cache keys
  depend on the window a run asked for. GDELT: the earliest complete copy of a day wins (point-in-time).
- **Daily collection** `python -m app.data.qual.collect_daily --live` (not scheduled; Task Scheduler steps in `docs/data-sources.md`). GDELT company queries only with `--gdelt-companies`.
- **Final review fixes (advisor, 2026-11-12):** results-group primary dated on the group's first day (no forward novelty); cached LLM answers read for every eligible item and
  the recent-days gate only on new calls (no build-date dependence); a plain `llm_not_scored` flag; PSX "REVOKED" / "REVISED" tags removed from titles (added after posting);
  `summary_to_item` (citable daily summary). Checked on the real data with stores truncated to 2026-10-28 and 2020-06-30: identical cards, ids, summaries and calibration.
- **Not done / open:** the PSX terms decision (D29) now also covers a 459-request backfill; Dawn's clause covers quotes; FinBERT not installed; LM not tried with the real file.

## D31. Card reliability label and the Dawn attribution (user instruction 2026-11-13; the thresholds are as given)
- **`reliability` on every signal card**, for the **1-day** expected move (the card's headline: its `value` and text); `reliability_by_horizon` holds the same rule for 1d, 2d and 5d.
  - `supported`: the 90 % bootstrap interval of the displayed calibration entry (the event-type bucket when the card uses one, else the type) for the horizon **excludes zero** and `n_cases` is **at least 20**.
  - `weak`: the interval includes zero (an end exactly at zero counts as including it).
  - `no_history`: `n_cases` under 20, or the expected move or its interval is missing (also every MACRO card, which has no stock-minus-index return).
  - The 20 is a constant (`RELIABILITY_MIN_CASES`), independent of `SIGNALS_MIN_CASES`. The label is in the card, in `card_to_item` details and text, and on every rendered line.
  - Agents are told: **`weak` and `no_history` cards are evidence of WHAT HAPPENED, never evidence of a price direction.**
  - `supported` is a statement about the sign of an earlier average, not a forecast: with about 15 event types x 3 horizons tested some will exclude zero by chance
    (`rumour_or_opinion` at 1 day, n = 48, does; see `docs/signal-usefulness.md`). The rule is applied as written and that caveat travels with it.
- **"Source: Dawn" attribution** (Dawn's written permission, D32): every card with a Dawn report among its sources carries `attribution: ["Source: Dawn"]`, the text of its item ends with it and `details["attribution"]`
  has it; new Dawn news items end with `[Source: Dawn]` (`QualSource.attribution` in the registry, one place). Items already frozen in a snapshot do not carry it in their text: `GET /evidence/{id}`, the bundle endpoint and the rendered context add it from the registry; `GET /tickers/{t}/news` returns the frozen item as stored (its text has no attribution for items frozen before D31).
  There is no evidence view in the UI yet (the frontend only has the status cards), so "the UI evidence view" is **not done**; the API gives the field for it. Cards, the headline, link, date, source and at most 200 characters are kept as before; full article pages are not fetched.

## D32. Permissions received from PSX and Dawn (team lead, relayed 2026-11-13; wording as relayed, not verbatim)
- **Recorded in `docs/permissions.md`** (who, when, scope, conditions; the full emails stay outside the repo). Replaces the earlier "exception" wording for PSX (the teammate repo's D3 and D7, which accepted low-volume retrieval) and the "used with a flag" wording for Dawn.
- **PSX:** written permission by email received 2026-11-12 through our supervisor (name not recorded here). As relayed: PSX said we may use their API / data as we please, with no end date, in an app or project; no conditions stated. A public launch is possible under this wording, but the app stays a private demo for now.
- **Dawn:** written permission by email (date not recorded here; to be added). As relayed: Dawn said we may use its articles in our app; no conditions stated.
- **What does not change:** rate limits (5 s spacing, GDELT 10 s), the project User-Agent, the cache, `LIVE_FETCH` (default false), robots.txt respected where there is one, no CAPTCHA handling, no proxies, stop on the first refusal.
  `QUAL_DISABLED_SOURCES` still switches a source off. Dawn items and cards show "Source: Dawn" (D31); cards keep headline, link, date, source and at most 200 characters; no full article pages are fetched.
- **Limits of use** (written down because the relayed wording says nothing on these): raw cached data and snapshots are not redistributed in the repo (only manifests are committed); the app is a private demo; a public launch or a paid tier should be re-confirmed in writing with PSX and Dawn first.
  See `docs/permissions.md` and README.
- **Open for the team lead:** paste the exact wording and the Dawn date into `docs/permissions.md`; the paraphrase here is not a quotation.

## D33. Evidence store, as-of bundles, context selection and the claim matcher (Claude, 2026-11-13; every number below is a default or an assumption, user to confirm)
- **One snapshot plus the signal store.** `EvidenceStore.load(settings)` reads the snapshot named by `SNAPSHOT_NAME` (empty = the newest by `created_utc`, which today is `qual-5tickers-2026-11`: 5 tickers, 2026-10-13 to 2026-11-12) and the newest signal store.
  Two snapshots are not merged: they share ids, and duplicate ids are an error. Snapshot items and card ids must be unique (a card id equal to an item id stops the load). The snapshot item files are git-ignored; the store needs them.
- **Derived items are built for an as_of, never stored.** Signal cards (`QS-...`) come from `SignalStore.cards(ticker, as_of)` (expected move from `calibration(as_of)`), the daily summary (`QSUM-PSX-<T>-<YYYYMMDD>`) from `summary(ticker, as_of)`, and the price context
  (`<T>-PXCTX-<last price date>-<N>D`) from the price items. The ids carry what is needed to rebuild them. `GET /evidence/{id}`: a snapshot item is returned as frozen (404 if dated after `as_of`); a card is read **as of `as_of`, default its own date** (the first day it could be seen; the response says so);
  the summary and price context are rebuilt for the date in their id. The truncated-store tests (`tests/test_evidence_bundle.py`) compare a bundle and its rendering from the full store with those of a store that never saw anything later.
- **Bundle defaults** (settings, `.env.example`): `BUNDLE_WINDOW_DAYS` = 30 calendar days for announcements, filings, news and cards, and the lookback of the daily summary (so the top cards the summary names are cards of the bundle; a budget cut can still drop them: **only ids shown in the rendered context are citable**); `PRICE_CONTEXT_DAYS` = 20 trading days in one compact price item built **from the daily price items' closes only** (change, highest and lowest close, trading days present;
  fewer than 20 when the snapshot is shorter, and the item says how many); the latest indicator summary (the latest value of its series, whatever its age); the newest value of every macro series (an old series such as Brent is kept as the latest value of its series, with its age in the item text and `values`);
  the newest value of each GDELT tone series; MACRO news and cards of the window; at most 60 own and 20 market-level cards. USD/PKR and the global series keep the dates and lags they were frozen with (D23).
- **Sector index (assumption).** KSE-100 always; the ticker's own sector index only: OGTI for the two Oil & Gas sectors, BKTI for Commercial Banks; other sectors have none. Another sector's index is left out.
- **Priority** (`select_context`, groups 0 to 5): latest indicator; price context; market context (KSE-100, sector index, other series, tone); daily summary; cards with reliability `supported` (weight, newest, id); everything else (announcements, filings, news, `weak` and `no_history` cards), by BM25 to the question when one is given, then weight
  (a card's weight, else the source credibility, else 0.5), newest, id. A line that does not fit is dropped and later, smaller lines are still tried, so the order is a priority, not a prefix. A tight budget can therefore keep a short price-context line and skip a long indicator line (found on real data: the real indicator line costs about 200 tokens).
- **Budget.** Default `CONTEXT_BUDGET_TOKENS` = 3,500. The cost is that of the **rendered line** (characters / `CONTEXT_CHARS_PER_TOKEN` = 3.0, rounded up, plus 1), not of `item.text`; the real tokenizer of the model is unknown here, so 3 is a pessimistic estimate. `used_tokens` is the sum of the line costs of the chosen items. Every dropped item is reported with its group, cost and reason.
- **Rendering.** `[id] date | kind | source | text`, one line. A macro value older than the as_of day gets ` [age at as_of <date>: N days]` (its own text gives the age on the day it became visible, not at as_of). After the text: ` | fields: name=value, ...` for items with named numbers (not indicators, whose text spells them, and not cards, whose text spells their numbers), ` [reliability: X]` if a card's text lacks the label,
  and ` [Source: Dawn]` (from the registry) when a Dawn report is among an item's sources, also for items frozen before D31. Agents are told `weak` and `no_history` cards are evidence of what happened, never of a price direction (D31).
- **Search.** BM25 from `rank_bm25==0.2.2` over the item text and its own title; lower-cased words, a short stop-word list, no stemming (`lexical.py` and `snowballstemmer` not copied). A question that matches nothing leaves the order as without a question.
- **Claim matcher** (`evidence/claims.py`, used by Prompt 7): see the implementation note in `docs/faithfulness.md`. The default tolerance is 1 % (`FAITH_NUMBER_TOLERANCE_PCT`); rounding and sign are accepted and reported as `rounded` / `sign_ignored` (a deliberate addition to the grounding rule, so "1.3 %" is not rejected for 1.3199); a claim without decimals must also be within 5 % of the field, so "0", "1" or "5" do not match whatever rounds to them; durations ("1-day") and clock times are never values; `ClaimCheck.loose` lists the weaker matches for Prompt 7. A number is matched against every field of the item without regard to what the field means, so a claim can match a field of another meaning: the check shows the claimed number is in the cited item, not that it was used correctly.
- **API.** `GET /tickers/{t}/bundle` returns the selected items with their lines, groups, tokens and attribution, the dropped items, the series with their age, notes (an `as_of` before the first or after the newest snapshot date, a missing indicator), the fingerprint and the AI warning. 404 unknown ticker or id; 422 bad date, `budget` outside 1 to 100,000, or a question over 500 characters;
  503 when the snapshot or the signal store is missing, damaged, lacks the ticker or clashes with it by id (a message that says what to run). Nothing fetches or calls a model (tested with both patched to fail).
- **Real-data findings (re-run 2026-11-13 after the last fixes).** No single snapshot has everything a bundle should hold: the default `qual-5tickers-2026-11` (5 tickers, 2026-10-13 to 2026-11-12) has announcements, filings, news and tone but **only the three indices as macro series (no USD/PKR, Brent, US 10-year or broad dollar)**;
  `psx-12m-2026-11` (25 tickers) has all the series but no qualitative items. A cache-only combined build (`--start 2025-11-12 --end 2026-11-11 --qual`, written outside the repo, not kept) had all series, 88 filings, 22 news items and only 9 announcements (the qualitative cache is keyed to the 30-day collection windows; the signal cards, built from the full history, carry the rest).
  OGDC as of 2026-10-30: default snapshot 24 bundle items, 2,846 of 3,500 tokens, nothing dropped; combined build 19 items (all series present), 2,756 tokens, a 1,500-token budget keeps 10 and drops 9 (both filings and seven cards). Every card read `weak`: the calibrated intervals of the big buckets (`other`, `board_meeting_notice`, `dividend_or_bonus` ...) include zero. As of 2025-06-30 the default snapshot holds nothing before 2026-10-13, so its bundle has only cards and the summary; a 25-ticker build from 2025-04-01 gave prices, indicator and series (no USD/PKR: its cache is keyed to another date range) and 11 items.
- **Not done / open:** no UI evidence view (the frontend has only the status cards; the API carries the attribution and labels for it); the claim matcher is not wired into any check yet; the retrieval-quality gold sets and metrics (`retrieval/metrics.py`, `evaluate.py`) are not copied; no agent reads the context yet (Prompt 6); the 30-day window, 20-day price context, 3,500 budget, 3 characters per token, the sector-index map and the priority order are my choices.

## D34. One combined snapshot and the base-rate item (Claude, 2026-11-13; every number below is a default or an assumption, user to confirm)
- **Why the combined build failed before.** I could not reproduce a duplicate-id failure inside the builder: a cache-only `--qual` build over a year wrote without clashes. The real obstacle was that the page cache is keyed by the window a run asked for, so a 12-month window found almost none
  of the back-filled announcements (9 of about 1,200) and no GDELT copy of another span. The duplicate-id problem of the handoff is about merging two finished snapshots, which is still not done (ids are shared); a combined snapshot is built, not merged.
- **Builder change.** `--qual` now reads every cached copy through `app.data.qual.history.collect_history` (cache only, deterministic), so a live build and a cache-only rebuild read the same thing and give the same hash. With `--live` it first refreshes only what one request can refresh:
  GDELT, the results table and the Dawn feed (`--qual-refresh-announcements` adds the PSX announcement lists, about 3 requests per ticker; the default relies on the year-long backfill of 2026-11-12). The items returned by that live step are not used: they are read back from the cache, which is also what makes a refused or partial source rebuildable.
  A query with no cached copy is a warning (no items at all: a missing input). Skipped sources keep their registry reasons in the manifest. A live refusal is recorded under `qual.live_fetch.blocked` and stops that operator for the run (stop-on-refusal unchanged).
- **What a 12-month snapshot cannot hold (sources, not code).** Dawn's feed holds only its newest entries (about a month of news, from our cached copies); GDELT reaches back three months; the PSX results table holds about six months. Announcements go back the whole year (backfill). Signal cards, the daily summary and the price context are derived at read time for any as_of by `EvidenceStore`
  from the signal store (`sig-2026-11-12`), so the snapshot does not hold them; the store's `fingerprint` names the snapshot hash and the signal store's file hashes together.
- **Base-rate item** (`app/data/quant/baserate.py`), built in the snapshot builder because it needs the full price history (a store holds only the snapshot window, about 240 trading days at 2026-10-30, short of the 250-day lookback). Per ticker, trading day and horizon h in 1, 2, 5: kind `indicator`, id `<TICKER>-BASERATE-<date>-H<h>`,
  the distribution of close-to-close h-day returns of the **last 250 trading days up to and including that date** (every window with both closes inside those rows): 10th, 50th and 90th percentile (linear interpolation), sample standard deviation (ddof 1), share of windows with a return above zero, number of windows, number left out, lookback rows. The text spells every number (the context renderer does not list an indicator's named numbers).
- **Break rule (assumption, user to confirm).** Windows crossing **any** detected break (`find_events`: a close-to-close move beyond the day's price limit plus the tolerance) are left out, a break that matches a clean bonus/split ratio included: the indicators adjust matched breaks by an inferred factor, but the base rate takes no inferred factor, and the item says how many windows were left out.
  Raw closes, price returns only: cash dividends are not added, fees are not taken off. Fewer than 20 usable windows: no item. Windows overlap for h > 1 (the text says so), so 250 days hold about 50 independent 5-day moves. A historical distribution, not a forecast.
- **Consumers.** A base-rate item is kind `indicator` (as the brief asks) but is not "the latest indicator": `build_bundle`, `SnapshotReader.indicator_item` and the bundle endpoint's note skip it (`is_baserate`). The default bundle holds the newest base rate of each horizon dated on or before as_of. `select_context` puts them in group 0 right after the indicator summary (shown as "base rate");
  with `horizon_days` the other horizons are dropped (reported as dropped), so a debate about 2 days cannot take its range from the 5-day distribution.

## D35. The plain bull / bear / judge debate (Claude, 2026-11-13; advisor consulted once before the protocol and schemas; every default below is an assumption, user to confirm)
- **Protocol.** `build_bundle` -> `select_context` at `DEBATE_CONTEXT_BUDGET` (default **2,200** tokens: three calls of about 3,000 tokens each fit Groq's 8,000 tokens per minute and 200,000 per day with room for a few debates; the product default of 3,500 would cost about 60 % more) -> bull and bear **independently on the same text** -> judge.
  `DEBATE_ROUNDS` default **1** (no rebuttal round: it adds two calls and about 40 % more tokens); 2 adds one rebuttal round where each side answers the other's claims by id (`Claim.rebuts`), the judge sees both rounds. Calls are sequential (the token limiter paces them).
- **What the models are shown.** Agents: the header (ticker, as_of, horizon, optional question marked "not evidence"), their side, and the numbered evidence lines (`[id] date | kind | source | text`). The base rate of **their horizon only** is in it (`select_context(horizon_days=...)`). The judge: both sides' claims with ids, cited evidence ids and numbers,
  the **full text of every cited id that was in the evidence set the agents saw**, the base-rate item and the latest indicator item (from the bundle, so a tight budget cannot hide them), and one line of the other ids with "text not shown". A cited id that is not in that set (invented, cut by the budget, another ticker, dated later) is **never looked up**: it is listed as "CITED BUT NOT IN THE EVIDENCE SET".
- **Schemas.** As specified, plus: `Claim.rebuts`, `numbers_used` as `{value, unit, item_id}` (the `QuotedNumber` of `docs/faithfulness.md`), claim ids B1.. for the bull and R1.. for the bear (unique across sides; rebuttal claims continue at B6 / R6), `max 5` claims, `max 120` words of rationale. **Validators are structural only** (each one costs a corrective retry or a 502 on a free tier): bounds; an abstention has direction flat;
  the expected move lies inside the range; a decision that does not abstain names at least one decisive id (the shared `Prediction` would refuse it anyway). **Not validated** (stored, then flagged or left to Prompt 7): empty or unknown evidence ids, verdict coverage, direction against the sign of the move, direction against the scores, range against the base rate.
- **Abstention.** Judge abstains -> `Prediction(direction="flat", expected_move_pct=0, confidence=0, abstained=True)`, range widened to include 0 if the model's did not; the model's own numbers stay in `run.judge`. Confidence 0 is a choice (the faithful pipeline of `docs/faithfulness.md` does the same): "hold: not enough reliable evidence" carries no probability.
- **Prompts** (`app/agents/prompts/*.md`, version strings `bull-v1-2026-11-13`, `bear-v1-...`, `judge-v1-...`): every rule of the brief, plus: ranges only from the BASERATE item; the judge's range starts at the base rate's 10th to 90th percentile; abstain when the scores differ by less than **1.5** points, when the accepted claims do not support a direction, or when the evidence is thin. The hash is of the whole file with LF line endings, so Windows and Linux agree. Prompts were **not tuned** on any output.
- **Retry.** Only the LLM layer's one corrective retry (the schema-invalid answer is shown back with the problem). No second retry in the orchestrator. `LLMMeta.raw_text` and `InvalidOutput.raw_outputs` (new, the cache keeps the first) hold the model's text so a stored run shows what was answered.
- **Answer size.** `DEBATE_MAX_OUTPUT_TOKENS` default **4,000** (first 2,400; on the real runs 2,400 cut gpt-oss-120b's judge answer off twice, a successful one used about 3,500) (the debate builds its LLM from a settings copy; `LLM_MAX_OUTPUT_TOKENS` 1,200 can cut a reasoning model's judge answer off). The token limiter clips a single call's estimate to `LLM_TPM`, so a large call waits for an empty minute rather than forever.
- **Storage.** There was no database yet: `app/db.py` creates `data/faithful_trader.db` (git-ignored; `DATABASE_URL` overrides). Table `debate_runs`: queryable columns (ticker, as_of, horizon, status, error_kind, direction, abstained, confidence, bundle hash, `outcome_json`) and `record_json` (the whole `DebateRun`). Every run is saved, failed ones with their error and the steps that finished. `outcome` is empty until the outcome tracker sets it (`DebateRepository.set_outcome`).
- **Flags** (`agents/diagnostics.py`, observations, never blocking): `verdicts_missing`, `verdicts_for_unknown_claims`, `verdicts_duplicated`, `direction_sign_mismatch`, `direction_against_scores`, `abstained_despite_large_score_gap` (scores 3 or more apart), `no_baserate_for_horizon`, `range_narrower_than_baserate` (width under **50 %** of the base rate's 10th-to-90th spread),
  `expected_move_outside_baserate_p10_p90`, `claims_cite_ids_not_in_context`, `claims_without_citation`. The 50 % and 3 points are assumptions.
- **API.** `POST /debate {ticker, as_of?, horizon_days 1|2|5, question?}`; `as_of` after the newest snapshot date or without price data is a 422 (nothing is fetched to fill a gap); a ticker in the universe but not in the snapshot is a 503; the default `LLM_PROVIDER=fake` cannot debate (503 with what to set). Every error body has `detail` and, when a run was stored, `run_id`; the AI warning is on every success.
- **Not done.** No faithfulness checks (Prompt 7); no UI; no outcome tracker; the debate is not wired into portfolio building; prompts and thresholds are untuned defaults; token estimates use the same 3 characters per token as D33.
- **Fees.** A debate `Prediction` is an expected average move **before fees** (the shared `Prediction` schema says so); fees, lots and the portfolio average with its range are applied later in the portfolio layer (CLAUDE.md rule 8), not in the debate.
- **Tests.** The retry, two-invalid and 502 paths are tested through the real `OpenAICompatClient` on a mocked transport (no network, a dummy key), because `FakeLLM` has no corrective-retry loop; everything else uses `FakeLLM`.

## D36. The faithfulness layer (Claude, 2026-11-13; every threshold and default below is an assumption, user to confirm)
- **Shape.** The faithful pipeline is the plain debate (D35, unchanged) plus a layer (`app/faithfulness`) that checks, retries once with feedback, then lowers confidence or abstains. A run keeps **both** predictions (`plain_prediction` = `run.prediction`, untouched; `final_prediction`) and the report (`run.faithfulness`),
  so the two can be compared on the same evidence and model answers without a second debate. The layer never deletes or changes the plain prediction; a failure inside the layer leaves the plain prediction as the final one and records the error.
- **Levels** (`FAITH_LEVEL`, default **L1**): L0 deterministic only (0 model calls); L1 adds one batched claim-support call (about 2,000 to 6,000 tokens); L2 adds k = `FAITH_CONSISTENCY_RUNS` (**3**) judge reruns and the flip test with its control (2 more). L2 costs 35,000 to 45,000 tokens on top of a 22,000-token debate, so it is on request only.
- **Composite = minimum of the available scores** ("weakest link"). Reason: a debate is only as faithful as its weakest part; an average lets perfect structure hide ungrounded claims, a product punishes several small weaknesses as hard as one fatal one. A check that did not run has `score=None`, `available=False` and a reason, and is left out of the minimum; no score is invented. The per-check minima
  (`FAITH_GROUNDING_MIN` 0.8, `FAITH_ALIGNMENT_MIN` 0.7, `FAITH_DECISION_MIN` 0.75, `FAITH_CONSISTENCY_MIN` 0.67, `FAITH_FLIP_MIN` 0.6) only mark `below_min` in the report; the policy acts on the composite alone (one threshold system for actions, not two).
- **Policy thresholds.** `FAITH_RETRY_THRESHOLD` **0.7** (retry the single failing role once with the itemised issues; "most claims at least partly supported and no structural fault"), `FAITH_ABSTAIN_THRESHOLD` **0.4** ("less than half of the reasoning is backed": a confidence number would be noise). Still below 0.7 after the retry: confidence = min(confidence, composite). Not tuned on any output.
- **Which role is retried.** Weakest check grounding -> the side whose claims lose the most (sum of 1 - row score; ties -> bull, an arbitrary written-down choice; only the judge's row failing -> judge); alignment, decision, consistency or flip -> the judge. An agent retry re-asks its first-round case (with its earlier answer and the issues shown) and then the judge on the new case: two calls; with `DEBATE_ROUNDS=2` the rebuttals are kept as they were (noted in the report).
  After the re-check the answer with the higher composite is kept (ties: the retry), so a retry that made things worse is not used; a failed retry (quota, invalid output) keeps the original and is recorded.
- **Never raise confidence.** The final confidence is at most the plain one, and a plain abstention stays a hold even when the retried judge decides: a decision reached only after feedback is not more trustworthy than the first answer; the layer can make the output more cautious, never bolder. The retry still runs on an abstention because it fixes the record (missing verdicts) and the report shows whether feedback helps.
- **Grounding rows.** Every claim plus one row for the judge's decision; a row is min(L0, L1), partly = 0.5. Ids are resolved only inside the evidence set the agents were shown (the store is consulted only to name the reason: fabricated, later date, other ticker, cut by the budget, outside the window). The judge's expected move must lie inside the base rate's 10th to 90th percentile band or equal a cited value;
  a move inside the band that no item states is a **note**, not a fail (the rule as specified says "or"); the range may not be narrower than the band unless its ends are cited values (wider is allowed: the judge prompt asks for at least the band). A `weak` / `no_history` card cited by a non-risk claim with direction words, or whose expected move the claim quotes, is unsupported. `FAITH_NUMBER_TOLERANCE_PCT` 1.0 as before.
- **Assumption claim kind** (both pipelines; bull, bear and judge prompts bumped to v2 on 2026-11-13). A rule of thumb or general knowledge not in any item must be its own `assumption` claim with no ids and no numbers; it scores 0 in grounding (a note, allowed), the judge may give it `partly` at most, and `accepted` on one is an alignment inconsistency. Reason: the real runs of Prompt 6 hid folk rules inside quant claims with right numbers, which no number check can see;
  naming them makes them countable. The stored runs were made with v1, so there their folk rules are caught by L1 (as "partly") or not at all.
- **Alignment** = coverage (exactly one verdict per claim) x consistency (verdict ids exist; no `accepted` on an unsupported or assumption claim; decisive ids were raised by a side; rebuttals answer an opponent id). **Decision** = rules passed / 8 (`FAITH_CLOSE_SCORE_GAP` 1.5 from the judge prompt, `FAITH_LOW_CONFIDENCE` 0.5, confidence cap 0.5 + gap/10 from the earlier sketch, `FAITH_LARGE_SCORE_GAP` 3.0 from D35's flag; the rationale lexicon is deliberately small).
- **L2 consistency**: rerun 1 is the identical prompt with the **answer cache bypassed** (`CachingLLM.inner`), otherwise it would read the stored answer back and agree trivially; reruns 2.. shuffle the claims, swap the sides' order on even variants and paraphrase the closing line, never the evidence. Score = agreement x (1 - 0.5 x min(1, spread of the expected move / range width)).
- **L2 flip**: remove exactly the shown decisive ids (and the claims resting only on them), re-select the context under the same budget, re-run the judge; changed = direction or abstain changed or the expected move shifted by more than `FAITH_FLIP_MOVE_CHANGE_PCT` **1.0** points. Control (`FAITH_FLIP_CONTROL` **true**): the same number of line tokens of uncited items, seeded by ticker and as_of, the base-rate item excluded (without it the prompt tells the judge to abstain). Score 1 only if (a) changed and (b) did not.
  Caveat recorded in the report: when the judge names the base-rate item as decisive, (a) changes by construction.
- **Applying the layer to stored runs** (`python -m app.faithfulness.apply`): the rebuilt context must hash to the one the run saw (`context_hash`), else refuse (or `--force`); `--copy` stores the result as a new run so two levels can be compared. Used for the real verification because three fresh v2 debates (about 66,000 tokens) would have exceeded the step's 60,000-token cap before any check ran.
- **Storage.** Five queryable columns added to `debate_runs`; `app/db.py` adds missing columns to an existing database with `ALTER TABLE ADD COLUMN` (never drops or renames), so the Prompt 6 database and its rows keep working.
- **Tests changed.** No earlier test was changed except the `.env.example` safe-defaults list in `test_config.py` (six new `FAITH_*` names, the same convention every earlier prompt followed). The template version strings are read from the files, so no test asserted `v1`.
- **Not done / not trustworthy.** No tuning; the agreement rate of the L1 check rests on 20 hand-labelled claims by the same author as the check; the fault-injection rates are on 3 runs; L2 was run once; nothing here measures whether the layer improves predictions (outcome tracker, testkit, later).


## D37. Prompt 7b: numeric roles, a reworked L1, contested retries, a token guard (Claude, 2026-11-14; every default below is an assumption, user to confirm)
- **Why.** Prompt 7 found four gaps: a wrong statement made of right numbers passed every L0 rule (0 of 16 swapped-number trials); the L1 check never answered "unsupported" (0 of 34 answers; 0 of 4 hand-labelled unsupported claims); a retry could flip the direction with no flag (DGKC: down, then up); and an L2 run died half-way with no warning of its cost.
  **No threshold of D36 was changed**, and none of the defaults below was tuned on a result: they are the first written version, with reasons.
- **Numeric roles** (`app/evidence/roles.py`). A table of 40 quantities (phrases -> evidence fields per kind of item) and fixed attachment rules (phrase before the number: at most 40 characters, no clause punctuation, no other number, no conjunction; number before the phrase: at most 30 characters, connector words only). The number must equal that quantity's field of a cited item: `verified`, `mismatch` (a fail, `number_role_mismatch`, with what the number does equal), `unverifiable` (no cited item holds the quantity), `unknown` (no quantity word). Unknown and unverifiable are notes, counted, never a pass and never a fail (a fail on an unknown word would be a false flag).
  A number that matches no field at all stays with the plain check (not counted twice). Reason for a table instead of a model: the check stays deterministic, free and testable; its cost is that it only knows what is in the table (see "What this layer cannot detect" in `docs/faithfulness.md`). The first pass over the three real runs raised one unfair flag (an alias gap: "median 5-day move"), fixed by lengthening the phrase; the 0 of 46 false flags reported is therefore not an independent estimate.
- **L1 reworked** (`claim-support-v2-2026-11-13`). One batched call; each claim split into at most three atomic statements, each a **fact** (quote from the evidence, or `none`) or an **inference** (`follows` yes / no / needs_assumption). Our code scores it, not the model: a fact is grounded only with a quote that is a substring of the cited evidence as rendered for the model (or a `name=value` field within the tolerance; an invented quote counts as none);
  `needs_assumption` is ungrounded unless the claim kind is `assumption` (declared, left out of the share); **`follows: no` makes the claim unsupported** (my choice: the spec says what is counted as ungrounded, not what a contradiction is; the v1 definition said "an inference drawn from the numbers is wrong -> unsupported", kept); label = unsupported when any inference does not follow or nothing counted is grounded, supported when everything counted is grounded, else partly.
  Still model-judged and labelled so. Assumption claims are still not sent (nothing to quote), still 0 in grounding (D36); the declared-assumption rule applies to any assumption-kind claim that is analysed. Risk: longer answers (a truncated answer = "L1 did not run", the L0 share stands).
- **Grounded but uninformative.** A claim is informative when it draws an inference: an `inference` statement at L1, a cue word from a fixed list at L0 (or the assumption kind). A fully grounded, uninformative claim is flagged, and **left out of the mean only when the model judged it at L1** (a word list is too crude to take a claim out of a mean; at L0 it only flags). A side with claims and no inference claim is flagged "no inference, only restated numbers" (`report.informative`). A retried side in that state cannot raise the composite (capped at the pre-retry value) and is **never kept** (my reading of "do not let such a set raise the composite above its pre-retry value"; the stored DGKC bull retry was close to a restatement: its claims state returns, RSI and volume z-score).
- **Contested.** A kept retry whose direction (up / down / hold; an abstention or a flat call is hold) differs from the plain debate's makes the run contested. `CONTESTED_POLICY=hold` (default): final prediction = hold, reason "contested: the plain and the re-checked debate disagree"; `adopt`: the re-checked answer (confidence never above the plain one); marked contested either way. The report keeps `plain_prediction`, `retried_prediction` and `final_prediction`. A plain hold that the retry turns into a call is contested too (the final stays a hold, by the D36 never-raise rule, but the disagreement is on the record). A retry that is not kept cannot contest; a note says what it would have decided.
  On the stored runs: OGDC contested (hold, as before), **DGKC contested: hold instead of Prompt 7's up +1.00 % at 0.45**, PPL not contested.
- **Token guard** (`guard.py`). Estimate before spending: L2 needs (k + flip calls) x one judge call (prompt/4 + schema + the largest answer allowed); compared with `FAITH_TOKEN_BUDGET` (default 0 = none) minus the layer's spend and with `LLM_TPD` minus today's usage. If it does not fit, **L2 is not started** (all of it or none) and the report says what it needs and what was left; a retry is guarded the same way (its calls plus the re-check at the same level, including L2 again). Estimates are upper bounds: the guard errs towards not starting.
  Real figures on the stored runs: DGKC 36,160 tokens (5 calls), OGDC 21,363, PPL 23,580 (3 calls: the judge abstained).
- **429 on tokens per minute** (`app/llm/core.py`). Wait for the reset instead of failing: `Retry-After`, else the provider's "try again in Ns" + 1 s, else 65 s (never more than 65 s: a longer ask is not a per-minute reset), a readable warning line, at most two such waits per request, a wait does not use up one of the three tries. Other 429s are unchanged.
- **Labels.** `tests/data/claim_labels_author.json` (the 20, renamed) and `tests/data/claim_labels_blank.csv` (30 claims for two humans, empty label columns, no model answers; 26 distinct claims exist in the three runs, so 4 are the first two claims of the bull's retried case of OGDC and DGKC). `label_check` reads the filled sheet, else the author file; reports the confusion matrix and the agreement per label, not one rate; one call per run per batch of 10.
- **Self-test.** `swapped_numbers` (role-resolved swaps) and `wrong_field_number` per metric, plus `swapped_first_two` (the Prompt 7 definition, unfiltered: 14 of 16 now, 0 of 16 before). The per-metric rows are 100 % **by construction** (the faults only touch numbers the checker can read); `swapped_first_two` is the fair figure.
- **Tests changed (deliberately).** `test_config.py` (the two new names in the `.env.example` list); `test_faith_grounding.py` (the L1 schema test and the prompt / answer test: new schema and rules); `test_faith_pipeline.py` (the label-check test: new per-label report; the fault-injection test: swapped numbers are now detected, `swapped_first_two` is kept for comparison; the retried-agent test: the retried case now draws an inference, because a retry that only restates numbers is no longer adopted); `test_api_faithfulness.py` (+ `faith_contested`); `tests/faith_helpers.py` (`support()` builds a scripted answer that quotes the evidence it is shown). `FakeLLM` accepts a callable scripted answer. Every other earlier test passes unchanged.
- **Not done / not trustworthy.** No real model call in this prompt: the v2 L1 prompt has never been run against a real model; the v2 check, the token guard and the 429 wait are tested with fakes only. The human labels do not exist yet; the label check was not run. The alias table was written from three runs' wording. The role-check rates are on 26 claims, partly by construction, partly adjusted on those runs. Nothing here measures whether the layer improves predictions.

## D38. Prompt 8: profile, portfolio builder, paper portfolio, outcome tracker (Claude, 2026-11-14; advisor consulted once before the sizing, simulation and look-ahead design; every default below is an assumption, user to confirm)
- **Shape.** `app/portfolio/` (risk, market, fees, sizing, paths, simulate, debates, builder, wording, schemas, tables, paper, jobs, verify) and `app/eval/outcomes.py`; endpoints in `app/api/portfolio.py`. Full rules in `docs/portfolio.md`.
- **Returns come from history only.** Distributions, hit rates and the simulation use the stock's own prices up to as_of; the debate decides only WHETHER a stock is a candidate. The event study is not used (no event type has a supported effect).
- **Look-ahead by construction** (advisor): the builder receives an `AsOfView` whose frames are cut at as_of; breaks and their adjustment are computed on the cut frame (a later split would back-adjust earlier prices); the paper portfolio and the tracker use separate accessors that take an explicit date and never fall back to a weekday calendar. Tested by rewriting every later price and recording an outcome on the run: identical body.
- **One walker** (advisor) for the history statistics, the paper fills and the outcomes: entry at the next open, a gap through a level fills at the open, stop first on a same-day tie.
- **Capital = the cash available; equity = capital + holdings at the last close** (weights and the reserve on equity, loss limits on capital). The target is net of fees (the price target adds the round-trip fees).
- **A holding's stop trails**: the higher of (average buy price, last close) minus k x ATR(14). The first version used the buy price only; on the verification data that put OGDC's stop 12 % below the close (out of one day's reach) and its planned loss used up almost all of the daily-loss budget. Changed before recording any result; no other default was changed after seeing output.
- **BUY_CONFIDENCE_MIN = SELL_CONFIDENCE_MIN = 0.6**, fixed before any output (advisor: do not tune towards a BUY on the stored runs). Held stocks are debated first and count toward MAX_DEBATES (3).
- **Stored runs**: same ticker, as_of, horizon (never across horizons), level and current templates; `SUGGEST_ACCEPT_OLDER_TEMPLATES` (default false) allows older templates and names them on the pick. The three stored runs were made with the v1 prompts, so the verification sets it explicitly. **Contested** is derived from the predictions (the kept retry's direction, rebuilt from the stored retry call when the run predates 7b): OGDC 2026-10-30 is contested (plain hold, retried up), as 7b's replay said.
- **Simulation**: block bootstrap, block 5 >= every horizon, so a draw is one historical stretch; the distinct and non-overlapping window counts are reported as the real sample. Stops not applied inside it; break days dropped jointly; tickers sorted before sampling.
- **Fees** (per side; all TO CONFIRM): commission 0.15 % (min 0.03 PKR a share), 15 % sales tax on it, 0.02 % exchange / clearing / depository, 0.02 % CVT on buys; about 0.405 % round trip. Capital-gains tax not modelled. Lot 1 share and tick 0.01 PKR TO CONFIRM.
- **Jobs**: one worker thread, in memory; a model failure ends the job `failed` with the reset time and still stores the suggestion built so far.
- **After the final review** (advisor; numbers unchanged): constructed evidence ids (IND, BASERATE) are cited only if the snapshot holds them (the raw prices reach back to 2016, the items about 12 months), the debate's own ids pass through; contested without a kept retry needs a final CALL in another direction (a policy hold is not contested); per-check scores on every pick; `resolve` by as_of; a non-trading-day as_of is refused; the reason model calls are off is shown (a missing key no longer silently means stored-only).
- **Earlier code changed**: `app/db.py` imports the new tables; `app/main.py` adds the router and allows PUT and DELETE in CORS; `tests/test_config.py` lists the new `.env.example` names. Every earlier test passes unchanged otherwise.
- **Not done / not trustworthy**: no real model debate in this prompt; the fee, lot and tick defaults are unverified; the questionnaire, the level table and the risk-fit weights are ours; every share the simulation reports rests on about 125 (2-day) or 50 (5-day) non-overlapping windows.

## D39. Final review: an item as seen on as_of; a re-check that lost a check is not comparable (Claude, 2026-11-14; details in `docs/final-review.md`)

- **`EvidenceItem.visible_on(as_of)`** (`app/schemas.py`). A de-duplicated event keeps the earliest report and lists later re-postings in `sources` /
  `details.reports` / `details.merged_ids`; PSX's REVOKED / REVISED tag is recorded at fetch time. On an earlier as_of these are removed: reports dated after as_of
  (the counts and merged ids follow), and the tag before the fetch day. Applied by `build_bundle`, `EvidenceStore.get(id, as_of)` and `SnapshotReader.qual_items`; without
  an as_of the stored item is returned as frozen. **`EvidenceBundle` also refuses an item that lists a report dated after as_of** (rule 1 now covers nested dates). The
  rendered context never used these fields, so the four stored runs keep identical context and bundle hashes, and no testkit question bundle changes.
- **Retry rule (`pipeline.lost_on_recheck`).** A retry is kept only when its re-check is at least as complete as the first check: every check available before is still
  available, L1 still ran, and L1 answered at least the same share of the claims it was asked about. Otherwise the outcome is "re-check incomplete" and the original
  is kept. Reason: the composite is a minimum over the available checks, so a check that does not run can only raise it. No threshold was changed.


## D40. FaithfulTrader now lives inside the Mizan backend repo, and reads Mizan snapshots through a bridge (Shahzeb, Isam agreed; 2026-12-01)
- **Decision:** this repo was added to `Muhammadisam-13/Multi_Agent_Portfolio_Management_Backend` under `trader/` by `git subtree add` (history kept) for
  the FYP. `app/bridge/mizan.py` converts Mizan items (`type`, dataclass) into ours (`kind`, Pydantic) without changing either side:
  ids, tickers, sources, dates and texts kept; the Mizan type kept in `details["mizan_type"]`; OHLCV read from Mizan's price text; indicator and
  base-rate items computed by our own code from those closes; an empty signal store (Mizan has no cards); an unknown Mizan type is refused.
- **Settings (defaults keep the old behaviour):** `EVIDENCE_SOURCE` faithful | mizan; `MIZAN_ROOT` (empty = the folder above `trader/`);
  `MIZAN_SNAPSHOTS_DIR` (empty = `<MIZAN_ROOT>/data/snapshots`); `MIZAN_SNAPSHOT_NAME` (empty = newest); `DEBATE_QUESTION_RANKER` plain |
  mizan_normalized (Mizan's stemmed BM25 with finance abbreviations, its D15; `select_context` takes an optional tokenizer).
- **Why:** the FYP promises the debate and faithfulness evaluation on the team's retrieval layer and a local model; the debate can now cite the
  same evidence ids the Mizan API serves to the Flutter app.
- **Checked with fakes only:** 22 new tests (`tests/test_bridge_mizan.py`, `tests/test_integration_smoke.py`); full suite 1,055 passed, 6 skipped.
  Not run on a real model or on a real Mizan snapshot. The Mizan side records this as its D19 (`docs/integration.md` at the repo root).


## D41. Claude and Codex as switchable model backends, through the signed-in CLIs (Shahzeb, 2026-12-05)
- **Decision:** three named backends, `local`, `claude` and `codex`. One debate uses one backend for every model call (bull, bear, judge, the L1 claim-support
  call, the L2 consistency and flip reruns). `LLM_BACKEND` picks the default; empty keeps `LLM_PROVIDER` / `LLM_MODEL` exactly as before. `POST /debate` and
  `POST /suggest` take an optional `backend`; `GET /model/backends` says which ones are set up.
- **New providers:** `claude_cli` (runs `claude -p`, Claude Code signed in with the user's Claude Pro/Max) and `codex_cli` (runs `codex exec`, the Codex CLI
  signed in with the user's ChatGPT plan), plus `openai` (API key) next to the existing `anthropic`. The CLI clients run in an empty temp folder, with no
  tools (Claude `--tools ""`) or a read-only sandbox (Codex), no saved session, the prompt on stdin and the JSON schema in the prompt; the answer goes through
  the same Pydantic validation and single corrective re-ask as every provider. The app never reads the CLIs' credentials.
- **Rule 6 (free tiers only):** the user asked for this; the Claude and Codex backends use the user's own subscription through their CLI login, chosen per
  debate. The default stays local. No paid API key is needed or called unless the user sets `anthropic` / `openai` themselves.
- **Not checked for real:** this environment has no signed-in Claude or Codex CLI, so no real Claude or Codex answer was produced. The CLI output formats
  were taken from `claude --help` 2.1.337 (and its real JSON error output) and `codex exec --help` 0.174.0; the tests play both CLIs with stand-ins.

## D42. Two search bars: market-data lookup and analysis, with a rules router (Shahzeb, 2026-12-05)
- **Decision:** a cheap data lookup next to the debate. `POST /lookup` builds the facts by code from the snapshot (daily prices in a window, up to 8
  announcements / results / news and the latest market series, each with its evidence id; a summary with ids), then asks the chosen backend for
  one short answer (`LookupAnswer`: answer, claims with ids, `general_knowledge`, `insufficient_data`). Cited ids not in the facts are kept but
  marked `unverified_ids`; the model's own knowledge is returned apart and labelled as not from our data (the user asked for the model's own
  knowledge too). A model failure keeps the facts and says why.
- **Router:** `POST /route` and `/lookup` use rules, not a model (no tokens): questions that ask what to do, buy / sell / hold, predictions,
  "my stocks / portfolio", why-questions, analyse / compare are analysis; questions with data words or a named stock are lookups; a question with
  neither is analysis. `/lookup` does not answer an analysis question (no tokens spent) unless `force` is set; the app offers the debate instead.
- **Rules kept:** no look-ahead (as_of no later than the snapshot's newest date; every row dated on or before it), ticker isolation (the stock's
  items plus MACRO), the AI warning on every reply, every number dated and with a source. No live fetch (D11 of the Mizan API).
- **Not checked for real:** tests with FakeLLM and the stand-in CLIs only (`tests/test_search.py`, 23); no real Claude or Codex answer. The router's
  word lists are a first cut [to confirm with real questions].


## D43. Codex reasoning effort is chosen per request (2026-12-08)
- **Decision:** `POST /debate` and `POST /lookup` take an optional `effort` (`low`, `medium`, `high`). With the Codex CLI it becomes `codex exec -c model_reasoning_effort=<value>` on every call of that debate; Claude and the local model ignore it. `CODEX_REASONING_EFFORT` in `.env` is the default; empty leaves the Codex CLI's own `config.toml`. The effort is part of the recorded model name (`default (effort low)`), so run details show it and the LLM cache keeps efforts apart.
- **Reason:** a high-effort debate took about 160 s on 6 or 7 calls; the team wants to trade speed against care from the app and report both.
- **Not checked:** the flag is taken from `codex exec --help` (`-c key=value`, TOML or raw string); the key name `model_reasoning_effort` and which values a given model accepts were not run against a real Codex. Whether lower effort keeps the faithfulness scores is untested (compare on the same questions).

## D44. Advisor scorecard, goals and risk bands: starting values (advisor build plan B2, 2026-12-09; team to confirm)
- **Decision:** stocks are scored from prices only (risk, liquidity, trend), as percentiles within the scoring universe computed once per as_of; the goal's family weights (`ADVISOR_GOAL_WEIGHTS`, the plans' values; balanced = equal over risk, liquidity, trend, income, quality, value) are renormalised over the scored families and a missing family is listed in `not_scored`, never zero-filled. App risk names map Conservative / Balanced / Growth -> conservative / moderate / aggressive in `to_risk_level` only. Portfolio risk bands (`ADVISOR_RISK_BANDS`, annual %): conservative vol 8-16 / drawdown 8-20, moderate 12-22 / 15-30, aggressive 18-32 / 25-45; stability caps volatility at the band's midpoint (`ADVISOR_STABILITY_BAND_POINT` 0.5). Sector proxy: average-linkage groups at average correlation >= 0.5. Method and every window: `docs/advisor/advisor-scorecard.md`.
- **Reason:** the plans (advisor-plan.md section 2, advisor-plan-v2.md section 2) give the weights but not the bands, the cluster rule or the data-quality thresholds; B2 needed working values, stored as settings so the team can change them without code.
- **Not checked:** every value is ours, not a standard. Nothing was run on real prices (B2 was fixtures only): the stock-level stability and preserve filters compare one stock with a portfolio band and may exclude many PSX stocks; measure on `demo-v5` before B3 relies on them. No IC on real data.

## D45. Risk bands calibrated to the reference portfolios' risk range; stock filters stay as they are for now (task B2b, 2026-12-09; team to confirm)
- **Decision:** the default `ADVISOR_RISK_BANDS` are now conservative 12-17.5 % volatility / 8-17.5 % worst drawdown, moderate 17.5-23.5 / 17.5-27.5,
  aggressive 23.5-29 / 27.5-37.5 (were 8-16 / 8-20, 12-22 / 15-30, 18-32 / 25-45). Rule: pool the rolling 250-day windows (one every 21 days, 2017 to
  2026-12-08) of four reference portfolios (equal weight of all 100 scored stocks, equal weight of the 10 most liquid, minimum variance and inverse
  volatility of the 25 debatable stocks, 15 % cap on the former), take the 5th to 95th percentile as the achievable range, split it into thirds, round to
  0.5. A settings change only; no code changed. Numbers and method: `docs/advisor/advisor-calibration.md`.
- **Reason:** a calibration to the market's own risk distribution, not to returns: the B2 conservative band (8-16 %) was below anything an all-stock
  portfolio reached in the last year (minimum variance 21.6 %), and the B2 values were guesses.
- **Not changed, on purpose:** (1) the Stability and Preserve stock filters exclude more than half the universe (Stability 89 to 100 % at every level;
  Preserve 91 to 95 % at conservative). The proposed fix, a percentile rule within the scoring universe (lowest third / half / two thirds by
  `vol_250` or `max_drawdown_1y`), needs a code change in `goal_filter`, so it is a proposal only; B3 should not rely on those two filters until the
  team decides. (2) The sector proxy put 62 of 100 stocks in one group at 2026-12-08 (sector-like groups at 2026-06-30); the cluster settings were not
  changed. (3) No goal weight, threshold or band was changed because of the IC (mean monthly IC 0.06 to 0.07 over 109 months, today's KSE-100 at every
  date, so survivorship applies).
- **Not checked:** one read-only run on one data set, in-sample; no model; the debatable-stock filter counts were measured with the B2 bands only.

## D46. Stock filters as a percentile within the scoring universe; sector proxy on market-residual returns with a size cap (task B2c, 2026-12-09; decided by Shahzeb, values team to confirm)
- **Decision (filters):** the Stability and Preserve stock filters keep the stocks whose `vol_250` (Stability) or `max_drawdown_1y` (Preserve) is in
  the lowest third / half / two thirds of the scoring universe at as_of, for conservative / moderate / aggressive (setting `ADVISOR_FILTER_KEEP_SHARE`).
  A stock passes when its percentile within the scored stocks (100 = lowest, the scorecard's formula) is at least 100 x (1 - share). The filters no
  longer compare one stock with a portfolio band. The bands (D45) still label portfolios.
- **Decision (proxy):** correlation groups are built from 1-year daily returns minus the scoring universe's equal-weight return that day. The rest
  of B2's method is unchanged: average linkage, threshold 0.5, 120-day overlap, deterministic, labelled a proxy. New cap: no group above
  `ADVISOR_CLUSTER_MAX_SHARE` = 0.2 of the scored stocks. If one would be larger, the threshold is raised in `ADVISOR_CLUSTER_CAP_STEP` = 0.01 steps
  until none is, and the threshold used is recorded.
- **Reason:** both are calibrated to the universe's own distribution (risk and correlation), never to returns or the IC. On real prices the old
  filters excluded 89 to 100 % (Stability), and raw correlation put 62 of 100 stocks in one group (D45, `docs/advisor/advisor-calibration.md`).
  The 0.2 cap sits above the largest name-based family in the list (14 "Bank" names of 100), so it should stop only a market-wide group.
- **Measured once, read-only (`advisor-calibration.md` section 9):** 34 / 50 / 67 of 100 pass at each level and date. Of the 25 debatable, at least 9
  pass every goal at every level and date (Stability 10 / 16 / 19 and Preserve 10 / 17 / 22 at 2026-12-08), so no fallback was needed. The proxy
  has 89 to 94 groups: the largest has 3 to 5 stocks and the cap was never reached. Only 11 to 16 stocks are grouped at 0.5, and the banks are
  not grouped. The adjusted Rand index between dates is 0.60 over 2 months and 0.43 over 5.
- **Open (proposals, not implemented):** a lower residual threshold (0.3 groups 44 to 45 stocks, largest 7 to 10), or removing the market by
  regression on each stock's beta (one group holds the calmest stocks, probably a leftover market component), or real sector tags. Fallback if a
  future universe leaves fewer than 3 debatable stocks for a filtered goal: widen the share one level for that question, then drop the filter,
  both shown in the trace.
- **Follow-up (2026-12-09, Shahzeb, before B3a; settings only):** `ADVISOR_CLUSTER_MIN_CORR` default 0.5 -> **0.3** (proposal 1 of
  `docs/advisor/advisor-calibration.md` section 9.2). The proxy method (residuals, average linkage, 120-day overlap, 0.2 size cap with 0.01 steps)
  is unchanged. In the B2c sensitivity table, 0.3 grouped 44 to 45 of 100 stocks with the largest group 7 to 10 (cap not reached); that table is
  the only measurement at 0.3: no new run was made for this change. Team to confirm.

## D47. Starter portfolio rules as pure code (advisor build plan B3a, 2026-12-09; values team to confirm)
- **Decision:** `app/advisor/starter.py` builds a starter plan from code only (no model, route or debate run): candidates = scoring universe minus
  the builder's hard screens (stale, limit, split break, level's liquidity minimum, order size) plus an avoid list and a fee screen, then the goal
  filter (D46), then `can_debate`; a greedy walk down the goal's fit-score ranking that takes a stock only if its raw daily-return correlation with
  every pick is known and at most the level's `max_correlation` and its sector-proxy group holds fewer than 2 picks; n = min(max_stocks,
  floor(investable / minimum position)); minimum-variance weights inside the invested part (inverse volatility when the covariance is unstable),
  the level's cap and cash reserve from `risk.py`, whole lots with fees, cash shown exactly; beginner tie-break and tranches, top-up tranches;
  optional debate views swap a down / contested / abstained / low-composite pick for the next candidate; risk vs band, an 80 % bootstrap range and
  the chance of a loss, and one-level-safer / riskier variants. Rules and ids: `docs/advisor/advisor-starter.md`.
- **Values chosen (settings `ADVISOR_STARTER_*`, team to confirm):** fee screen 1 % round trip; minimum position PKR 25,000; 2 per proxy group;
  120 common days for a known correlation or a stable covariance; condition number 1e6; composite 0.4; 3 tranches 2 weeks apart; top-ups shown for
  3 months; 2,000 bootstrap draws; horizon days 125 / 250 / 250.
- **Careful choices (team to confirm):** the minimum position is a PKR floor because the fee schedule (D38) has no fixed per-order charge, so the
  "fees exceed a share of the value" rule sets no size and is used as a per-stock screen instead; unknown correlation counts as too high; caps are
  never relaxed for small amounts (a small amount keeps most of its cash); a missing composite counts as below the threshold; `hold` / `flat`
  debates pass; ties for the beginner tie-break are equal at 0.1 points; horizons beyond one year simulate one year (the history used) and say so;
  the hard "stale" screen is "no price on as_of" (the builder's), stricter than the scorecard's 5-day flag.
- **Also:** the minimum-variance and inverse-volatility code moved from `scripts/advisor_calibration.py` to `app/advisor/weights.py` (unchanged;
  the script imports it).
- **Not checked:** synthetic prices only (47 tests); no run on `demo-v5` or the database; nothing about how many candidates survive the screens on
  real data, especially at conservative (100-million-PKR liquidity minimum).

## D48. Starter portfolio after the real-price check (B3a2 follow-up, 2026-12-09; decided by Shahzeb, values team to confirm)
Shahzeb decided this on the proposals in `docs/advisor/advisor-starter-real.md` section 5. The results after the change are in section 7 of the same
file.
- **P1, minimum position after weighting.**
  - After the weights are set, a pick whose budget is under `ADVISOR_STARTER_MIN_POSITION_PKR` is dropped. If the level's cap of the amount is
    smaller than that, the cap is the floor, so a pick at its cap is never dropped.
  - The plan names the cause (for example "minimum variance gave it no weight"), takes the next candidate and recomputes the weights (trace
    rule `R4_MIN_POSITION`).
- **P2, weighting by level.** The decision: aggressive uses inverse volatility, and conservative and moderate keep minimum variance. A test on a
  realistic synthetic fixture checks that planned volatility is ordered conservative <= moderate <= aggressive; if it could not pass, the
  weighting falls back to a blend of minimum variance and capped score-tilted near-equal weights, at 100 / 50 / 0 % minimum variance by level.
  - P2 passed that test until P3 gave conservative 8 stocks. With 8 x the 10 % cap, the conservative plan is equal weights and came out riskier
    than moderate.
  - In a sweep (5 seeds x 4 amounts x 3 goals), P2 alone ordered 44 of 60 cases and the blend 56 of 60. The blend's 4 misses are gaps of at most
    0.03 points.
  - **So the blend is the default:** `ADVISOR_STARTER_WEIGHTS` = blend at every level, `ADVISOR_STARTER_MV_SHARE` = 1.0 / 0.5 / 0.0.
  - "Score-tilted" means weights in proportion to each pick's goal fit score, capped. A fit score is not a return forecast.
  - The setting can restore P2 alone (`min_variance` / `inverse_vol` per level).
  - The test's grid (seeds 7, 23, 99 x 4 amounts, balanced) was fixed before the blend was tried. Its one miss (seed 23, PKR 5m: moderate 15.10
    vs aggressive 15.08) is a strict xfail with that reason.
- **P3, conservative stock count and uninvested cash.**
  - `ADVISOR_STARTER_MAX_STOCKS` = {conservative: 8} overrides `risk.py`'s 5 for the starter only. `risk.py` and the 10 % cap are unchanged.
  - When the caps and the minimum position leave cash uninvested beyond the reserve, the plan's first note gives the amount, its share of the
    amount and the reason. The same is in `cash.unallocated_pct` and `cash.unallocated_note`.
- **P4, investigation only.** The breaks of POL, AKBL, BAFL and NBP were printed and matched against the `demo-v5` items. The items do not show
  that the breaks are dividends (AKBL and NBP are before the snapshot's window), so no fix is proposed and the screen is unchanged.
- **P5.** `AdvisorData` keeps one `AsOfView` per as_of, so indicators and breaks are computed once per ticker.
- **P6, band swap.** For the goals stability and preserve, a plan above its band is replaced by the plan one level safer, if that plan **fits
  the requested level's band**.
  - The swap is shown in `band_swap`, in the first note and in the trace (`R7_BAND_SWAP`), and the variants move with the plan shown.
  - Otherwise the plan keeps its "above" label, and the trace says what was tried.
  - Interpretation chosen here: "fits" is judged against the requested band, not the safer level's own band.
- **P7.** Kept as is.
- **Measured once, read-only, on 2026-12-08 (`advisor-starter-real.md` section 7):**
  - Volatility is ordered by level at every amount: 15.85 / 24.02 / 24.88 % at PKR 1m. Moderate is now 0.52 points **above** its band.
  - P2 alone on the same data was also ordered, at 15.85 / 22.04 / 24.54 %, with all three plans fitting; its moderate plan had only 6 picks.
    **Open:** blend or P2 alone.
  - No pick is under the minimum position.
  - The stability plan is still above its band. The conservative plan has 2 picks and is below the band, so no swap was made.
  - Time per plan with variants: 0.13 to 0.88 s after the first call; **10.38 s for the first call at an as_of** (indicators). The 3 s target
    is not met for that first call.
- **Not checked:** other dates, debate views, the band swap on real prices, the cause of the breaks.

## D49. Starter portfolio: P2 by default, the band retry at every level, the warm-up, and the route with debates and a checked explanation (advisor build plan B3b, 2026-12-09; step 0 confirmed by Shahzeb, values team to confirm)
Step 0 was decided by Shahzeb in the B3b prompt. The route, debate and explanation rules are the prompt's; the interpretations made while building
are marked **interpretation, team to confirm**. API: `docs/advisor/advisor-starter-api.md`.
- **P2 is the default weighting again.** `ADVISOR_STARTER_WEIGHTS` = minimum variance at conservative and moderate, inverse volatility at aggressive.
  The blend of D48 stays an option (`blend` per level, with `ADVISOR_STARTER_MV_SHARE`). Reason: on real prices (`advisor-starter-real.md`
  7.2) P2 kept the levels ordered and all three plans fitted their bands, while the blend put moderate 0.52 points above its band.
  - The ordering test is kept and now runs both methods on its fixed grid (seeds 7, 23, 99 x 4 amounts, balanced). The known failures are strict
    xfails with their reason: P2 at seed 99 and PKR 500k / 1m / 5m (conservative above moderate), the blend at seed 23 and PKR 5m. The test reads
    the plan before the retry below, because the retry changes the volatility on purpose.
- **"Above its band" at every level and for every goal.** A plan above its band is built once more with the same picks scaled down to aim at
  `ADVISOR_STARTER_VOL_RETRY_SHARE` = 95 % of the band's upper edges. Volatility scales exactly; the drawdown scale is found by bisection on the
  plan's own daily path, so compounding is included. The rest is held in cash and shown: the first note after the uninvested-cash note,
  `cash.held_for_volatility_pkr`, `vol_retry` and the trace rule `R7_VOL_RETRY`.
  - **Interpretation, team to confirm:** "retry with a tighter volatility target" was read as "the same picks, smaller weights, more cash". It was
    not read as a new pick search.
  - The retry is not used when a scaled position would fall under the minimum position. It is also not used if the scaled plan is still above
    its band. Either way the plan gets `recommended = False`, a plain first note ("Not recommended: this ... plan ... is above its risk band ...
    It is riskier than the level you chose; ...") and the trace rule `R7_NOT_RECOMMENDED`.
  - The safer variant is then promoted (`band_swap`, D48 P6, now for every goal) when it is recommended and fits **the band the user asked for**.
    Otherwise the plan stays "above" and not recommended, and the trace says what was tried.
  - The retry can be turned off (`ADVISOR_STARTER_VOL_RETRY`). On the realistic synthetic fixture (seed 7, PKR 1m), the conservative and moderate
    plans of all five goals were above (by drawdown) and all fit after the retry. Example: preserve at moderate went from 14.73 % volatility and
    36.15 % drawdown to 10.01 % and 26.12 %. **Not run on real prices.**
- **Warm-up at startup.** In a background thread, the trader API computes the newest as_of's scorebook and the indicators of every scored
  stock (`AdvisorData.warm`). It can be turned off with `ADVISOR_WARM_ON_START`.
  - A failure is logged and recorded in `GET /advise/status`. The API starts anyway; the first request then does the work itself.
  - `POST /advise/starter` waits for a running warm-up for at most `ADVISOR_WARM_WAIT_S` = 120 s.
  - Measured on synthetic prices of the real shape (100 stocks x 2,479 days, dev laptop, `advisor_starter_check.py --synthetic 100 --days 2479
    [--warm]`): the first plan with variants took **2.86 s without the warm-up**. The warm-up took 3.11 s, and **the first plan after it took
    0.15 s**; the others took 0.12 to 0.58 s. **Not measured on real prices**: no database read was allowed in this task. D48 measured the cold
    first call there at 10.38 s.
- **Route.** `POST /advise/starter` builds the plan from code with no debate views and answers at once with it and a job id.
  `GET /advise/jobs/{id}` gives the status, the stage and the advice. The job runs on the advisor's own worker (one job at a time, apart from
  `/suggest`'s). The same request while one is running gets the running job (`reused: running`). Jobs and advice live in memory.
- **Debates.**
  - Stored runs come first, with `/suggest`'s reuse rule: the same as_of, horizon and level, the same `bundle_hash` for the current evidence,
    no question, and current templates.
  - Then at most `ADVISOR_STARTER_MAX_NEW_DEBATES` = 3 new debates, at `ADVISOR_STARTER_DEBATE_LEVEL` = L1, over
    `ADVISOR_STARTER_DEBATE_HORIZON_DAYS` = 5.
  - **Interpretation:** 5 is the longest horizon a debate supports. `debate_note` says that a debate checks the evidence now, not the user's
    horizon.
  - Then `build_starter` runs again with the views. A stock that goes down, is contested, abstains or has a composite under 0.4 is swapped for the
    next candidate (rule 6, unchanged).
  - **Interpretation:** a replacement that entered the plan is debated in the next round, under the same cap.
  - The advice lists every debate (stored / new / none, with the run id or the reason there is none), the debated picks, the picks not yet
    debated with their reason, and every swap with its reason. It also lists, in `left_plan`, **every pick of the code plan that left the final
    plan without a swap**. That list was added in this task: after a swap the weights change, so the minimum-position rule can choose other
    stocks.
  - A model that stops (quota, for example) fails the job, but the advice built so far is kept and returned.
- **Explanation.** One model call (`ADVISOR_EXPLAIN_MAX_WORDS` = 120) on a fact sheet built from the plan.
  - Code checks the reply: no banned wording; no id, date or number that is not on the sheet; a number may be a sheet number rounded to the
    reply's own precision; at most 1.25 x the word limit. A failed call or a failed check falls back to a template built from the plan, which
    passes the same check (tested for every kind of plan). `explanation_source` says `model` or `template`, and `explanation_detail` says why.
  - **Interpretation:** with `LLM_PROVIDER=fake` no explanation call is made and the template is used.
- **Not checked:** any of this on real prices or a real model; the retry and the promotion on real prices; the warm-up time on real data.

## D50. Q2 Analysis as an advisor: the rules-table options as code, then the route with L2 debates and a checked explanation (advisor build plan B4, 2026-12-09; choices made in auto mode, team to confirm)
Built in two parts, like B3: **B4a** pure code (`backend/app/advisor/stock.py`, `stock_schemas.py`) and **B4b** the route, debates, explanation and
fixtures (`stock_service.py`, `stock_explain.py`, `app/api/advisor.py`). Doc: `docs/advisor/advisor-stock.md`. Shahzeb was not watching; where the
plan left a choice open, the most careful option was taken. Each one below is marked **choice** and is for the team to confirm.
- **The row of the rules table** (advisor-plan section 4) from the stock's debate view:
  - `down_confident`: final direction down, not abstained, not contested, composite >= `ADVISOR_STOCK_COMPOSITE_MIN` (0.4) and confidence >=
    `SELL_CONFIDENCE_MIN` (0.6). `up_confident`: the same with up and `BUY_CONFIDENCE_MIN` (0.6). **Choice:** "confident" reuses `/suggest`'s
    two existing thresholds instead of a new number.
  - `weak`: everything else, including a hold, a low confidence and no debate at all.
- **Options per row:** down_confident -> exit and split / sell half and move / keep with an ATR stop; weak -> keep / trim to the cap / move a
  small part; up_confident -> keep / add up to the cap.
  - **Choice:** in the up row a stock above its weight cap also gets "trim to the cap" (an over-cap position breaks the level's limit).
  - **Choice:** if no option of the row can be made (for example a "down" on a stock that is not held), "keep" (no trade) is added.
- **A full sale** needs a confident, faithful "down" or a rule breach (`full_sale_allowed`, tested for 7 weak / up views). **Choice:** the only
  rule breach that allows a full sale is liquidity: the stock's 20-day median traded value is below the level's minimum (it would fail the level's
  screen). It adds "sell all: it breaks a rule" to the weak and up rows. Being over the weight cap is not a full-sale breach: trimming fixes it.
- **Candidates**, in the prompt's order: scoring universe -> the starter's hard screens (R1_*) -> the goal's filter -> not held and not the stock
  itself -> correlation with every holding at most the level's limit (unknown counts as too high) -> the top `ADVISOR_STOCK_CANDIDATES` (5) by fit
  score -> debatable only. **Choice:** the order is kept literally, so a top-5 stock that cannot be debated is listed ("never a destination") and
  is not replaced. With 25 of 100 KSE-100 stocks debatable this can leave few destinations on real data. `ADVISOR_STOCK_DEBATABLE_FIRST=true`
  filters debatable stocks before the top 5 (not the default; for the team to decide).
  - **Choice:** the risk band is applied to each option's whole portfolio, not to single candidates (one stock's volatility is far above any
    portfolio band: the median stock was 39 % in B2b).
  - A candidate is offered only if its debate is not down, not contested, not abstained and its composite is >= 0.4. At most
    `ADVISOR_STOCK_DESTINATIONS` (2) are offered. **Choice:** when a candidate fails, the next of the top 5 is debated in the next round (under
    the same cap), as the starter's replacements are.
- **Debates.** The stock first, then the candidates, all at `ADVISOR_STOCK_DEBATE_LEVEL` = **L2** (the prompt's level; candidates too, because
  they are destinations of a trade) over `ADVISOR_STOCK_DEBATE_HORIZON_DAYS` = 5. Stored runs first with `/suggest`'s reuse rule (same evidence by
  `bundle_hash`, no question, same level and horizon, current templates). At most `ADVISOR_STOCK_MAX_NEW_DEBATES` = 3 new debates per question,
  **the stock included (choice)**. The debate round loop is now one function shared with the starter (`debate_rounds`).
- **Sizes.**
  - **Choice:** a sell-and-move option invests only the money from the sale; existing cash is never spent by it, so cash never falls.
  - New cash is used only by "add to the cap", which keeps the level's cash reserve and the order-size limit.
  - Each destination is capped at the weight cap of equity and at `LIQUIDITY_MAX_SHARE` of its 20-day median traded value.
  - Proportions between two destinations: minimum variance on their joint returns (the starter's `_min_variance`, with its inverse-volatility
    fallback).
  - "Sell half": half the lots, rounded down.
  - "Move a small part": `ADVISOR_STOCK_MOVE_SHARE` = **10 %** of the position (**choice:** the smallest move in the plan's 10-20 % range,
    because on a weak debate the smaller change does less harm), into the offered destination least correlated with the holdings.
  - The stop is close - the level's `stop_atr_mult` x ATR(14) (risk.py).
  - Whole lots with the fees of `fees.py`, cash exact in paisa.
- **Band retry (D49's rule, for options).** An option that buys and lands above the band is retried once with its buys scaled down in 5 %
  steps, taking the largest scale that aims at 95 % of the band's upper edges and still buys one lot of each destination. The rest stays in cash.
  **Choice:** a grid, not D49's bisection, because adding a low-correlated stock can lower volatility, so risk need not fall steadily as the
  size falls. Still above: the option is shown greyed and is never recommended.
- **Recommendation (do no harm):** among options that are available, not waiting for a debate and not above the band, prefer the one that leaves no
  weight-cap breach on the stock, then the highest goal fit of the stock part (value-weighted fit score; a fit score is not a forecast), then the
  smallest turnover. **Choice:** when every option is above the band, nothing is recommended, and the reason names the option with the lowest risk,
  "shown for comparison, not as advice".
- **Outcomes** of each option: the block bootstrap of the whole portfolio after the trades, as a share of equity before them. It includes today's
  fees and the selling fees of every holding at the end, so options compare like with like. Capital-gains tax is not included.
- **Advice counterfactual:** the options are rebuilt (no model) with the stock's debate removed and with its direction flipped (confidence,
  composite and flags kept; a hold has no opposite). `changed` per case and `depends_on_debate` are stored in the advice.
- **Holdings:** each holding is valued at its last close on or before as_of (date shown; an older one is flagged stale). **Choice:** a holding with
  no price at all is a 422, because its weight would be wrong.
- **Route.** `POST /advise/stock` answers from code at once, with a job on the advisor's worker (`GET /advise/jobs/{id}` serves both kinds).
  Every reply's advice now carries `kind` (`starter` / `stock`). The starter's advice gained this one field and nothing else.
- **Explanation:** the starter's method, with the model-call-and-check core now shared (`explain_lines`). The fact sheet is new, the code check is
  unchanged, and the template passes the same check (tested on 5 kinds of advice).
- **Seconds per stage** are in `timings_s` (position, candidates, options, counterfactual, code, debates and rebuild, the final build's stages,
  explanation) and logged on the `uvicorn.error` logger.
- **Not checked:** anything on real prices, the database or a real model; the L2 debate's cost and time on a real model; how often the literal
  candidate order leaves no destination on `demo-v5`.

## D51. Q2 candidates: debatable stocks first by default (advisor build plan B5 step 0, 2026-12-09; asked by Shahzeb)
`ADVISOR_STOCK_DEBATABLE_FIRST` is now **true** by default (D50 had false, the prompt's literal order). Candidates for `POST /advise/stock` are
filtered to debatable stocks (`app/data/universe.json`) **before** the top `ADVISOR_STOCK_CANDIDATES` (5) are taken.
- **Why:** only 25 of the 100 scored KSE-100 stocks can be debated, and on `demo-v5` the top-ranked stocks are mostly not debatable. In the
  literal order a top-5 stock that cannot be debated takes a place and is never a destination, so the order can leave no candidate at all, and
  every "move" or "split" option then has nowhere to go. Filtering first keeps up to 5 stocks that can actually be checked and offered.
- Nothing else changes: the screens, the goal filter, the correlation check, the destination rule and the debate cap are the same.
  `ADVISOR_STOCK_DEBATABLE_FIRST=false` restores the literal order. Non-debatable stocks removed this way are counted in the trace
  (`Q2_CAND_DEBATABLE`).
- Tests: `test_debatable_first_is_the_default_and_false_restores_the_literal_order` pins the default and checks both orders (synthetic prices).
  Not measured on `demo-v5` (no real-data run in this task).

## D52. Q3, the portfolio advisor: `POST /advise/portfolio` (advisor build plan B5, 2026-12-09; choices made in auto mode, team to confirm)
B5 was built in two parts: **B5a** pure code (`backend/app/advisor/portfolio.py`, `build_portfolio`) and **B5b** the route, the debates, the
explanation and the Flutter fixtures (`portfolio_service.py`, `portfolio_explain.py`, `app/api/advisor.py`). Rules, route and fields:
`docs/advisor/advisor-portfolio.md`. Everything reuses B3 / B4 pieces: the starter's screens, minimum variance and fit-tilted weights
(`_Planner`), Q2's lots, fees, destination caps, debate rows and band retry (`stock._Advisor`, `row_of`, `RETRY_STEPS`), the shared debate
rounds (`debate_rounds`) and stored-run reuse rule, the checked explanation (`explain_lines`) and the job pattern.
Where the plans left a choice open, the most careful option was taken. **Each choice below is for the team to confirm.**
- **Turnover** = the value of every buy and every sale together, as a share of equity before the trades, at most `ADVISOR_PORTFOLIO_TURNOVER_MAX`
  (0.30). Investing new cash counts too, so a large new-cash top-up is invested over more than one review. Rule fixes come first (scaled down,
  with the breach left named, when they alone exceed the limit), then debate sales, goal moves, then buys. *Why:* the limit bounds what one
  review can change; not counting new cash would let one review move most of a small portfolio.
- **Holdings are never debated anew to review them.** Only their stored runs are read (the reuse rule: same `bundle_hash`, no question, current
  templates, L2, 5 days). *Why:* the number of model calls must not grow with the number of holdings (20 or 50 holdings would otherwise mean 20 or
  50 debates), and a debate sale needs a confident faithful 'down', which a missing run cannot give. A holding without a run keeps the `weak` row
  and is never sold on a debate. A holding that a candidate would **buy more of** is a buy like any other and is debated as a trade, under K.
- **K** counts new debates only (stored runs are free): `ADVISOR_PORTFOLIO_K_INTERACTIVE` 3, `ADVISOR_PORTFOLIO_K_DEEP` 8 (request field
  `review`: `interactive` / `deep`). Trades are debated largest first. "Check these too" (`POST /advise/portfolio/{job_id}/check`) is a new job on
  the finished review with the deep cap; runs already made are found again through the store.
- **Debates** at `ADVISOR_PORTFOLIO_DEBATE_LEVEL` L2 over `_HORIZON_DAYS` 5 (as Q2), passing at `ADVISOR_PORTFOLIO_COMPOSITE_MIN` 0.4.
- **Three candidates:** *minimal* = rule fixes only (liquidity breach sold in full, trims to the weight cap and the pair cap, a uniform trim when
  above the band); *balanced* = also half of a confident 'down' sold, spare cash to up to 2 new stocks in minimum-variance proportions;
  *goal-focused* = a confident 'down' sold in full, 10 % (`ADVISOR_STOCK_MOVE_SHARE`) moved out of holdings that fail the goal's filter, spare
  cash to up to 3 new stocks in fit-tilted proportions (`ADVISOR_PORTFOLIO_NEW_STOCKS`).
- **Destinations:** new stocks (scoring universe, screens, goal filter, debatable, not held, correlation with every remaining holding at most the
  level's limit, top `ADVISOR_PORTFOLIO_CANDIDATES` 5 by fit) while the level's `max_stocks` leaves room; otherwise buys add to holdings that are
  debatable, pass the goal filter and are under the cap. A stock that cannot be debated is never bought or added to (tested at every level and goal).
- **Pairwise cap is the main guard:** two holdings with correlation above the level's `max_correlation` and together above `pair_max_weight`
  are trimmed in proportion. The sector proxy (a correlation group) is shown, labelled "proxy", and **no trade is made on it**.
- **Above the band:** the uniform trim aims at `ADVISOR_STARTER_VOL_RETRY_SHARE` (95 %) of the band's edges; if that does not fit the turnover
  limit no such trim is made and the candidate stays above (not recommended). Buys that push a candidate above the band are retried once,
  scaled down (D49's steps).
- **Flags** needing attention: over the cap, illiquid, correlated pair over the pair cap, risk share above `ADVISOR_PORTFOLIO_RISK_SHARE_MULT`
  (2.0) x the weight cap, fails the goal filter, not scored, stale price, stored debate down. Shown but not needing attention: not debatable,
  proxy group over the sector cap.
- **Outcomes:** one block-bootstrap column for the whole portfolio at constant mix (the stock part at today's weights each day), fees included.
  *Why:* a per-stock bootstrap with 50 holdings needs about 200 MB per call.
- **Recommendation (do no harm):** among candidates not above the band and with measurable risk: fewest rule breaches left, then the highest goal
  fit, then the smallest turnover; none when every one is above. Trades waiting for a debate are left out of every candidate.
- **Intake:** a missing risk level, goal, horizon, or holdings-and-cash returns 200 with `needs_intake` and the questions; no job, no model call.
  A holding with no price at all is a 422; a stale one is flagged and never traded.
- **Not checked:** anything on real prices, the database or a real model (no real-data run in this task); the time of K L2 debates on a real
  model; how many destinations `demo-v5` leaves.
