# Data sources

Free tiers and free public sources only. Polite fetching: rate limit, clear User-Agent, local cache, robots.txt and
site terms respected, `LIVE_FETCH=false` by default; no CAPTCHA bypass, no anti-bot proxies. "To check" means the terms
have not been read yet for this project: read them before the first live fetch and record the date here.

| Source | Market | Quant / qual | Access method | Status (dates are 2026) |
|---|---|---|---|---|
| PSX Data Portal `dps.psx.com.pk`, `POST /historical` (daily OHLCV, per symbol, whole history) | PSX | quant | our `PsxDpsSource` (copied `PoliteClient` + `DpsSession`), or the `psxdata` package | **Used (Prompt 3).** 11 Nov: 20 of 20 stock fetches ok, identical rows from both implementations. Terms: see "Compliance" below |
| PSX indices (KSE100, BKTI, OGTI) via the same `/historical` endpoint | PSX | quant | same | **Used, `psx_dps` only.** In the comparison run both sources' KSE100 and OGTI fetches were rejected by our validator (duplicate dates); BKTI was not probed. After the validator learned to drop identical duplicate rows, the build fetched all three through `psx_dps` (KSE100 2,478 rows from 2016-11-11, BKTI and OGTI 871 rows from 2021-10-25; the cache records the dropped duplicates: 1, 2 and 2). psxdata was never retried for an index |
| PSX Data Portal company announcements, company page tabs, financial results table | PSX | qual | `POST /announcements` through `DpsSession`; `GET /company/<T>`; static HTML table | **Used (Prompt 4a); permission received** (written, 2026-11-12, as relayed; `docs/permissions.md`). The published terms forbid robots, see "Qualitative sources" below |
| Frankfurter API, provider SBP (`api.frankfurter.dev/v2/providers/sbp/rates`) | macro | quant | plain GET, `base=USD&quotes=PKR&from=&to=` | **Used.** 11 Nov: worked, but the newest SBP rate was 2026-10-30 (12 days old, reported as STALE) |
| US Treasury daily par yield curve, 10 Yr (`home.treasury.gov/.../daily-treasury-rates.csv/<year>/all?type=daily_treasury_yield_curve...`) | global context | quant | keyless CSV, one file per calendar year | **Used (Prompt 3 fix).** Terms read 11 Nov: robots allows all, no restriction found. See "Macro and global sources" |
| EIA Europe Brent spot price FOB (`www.eia.gov/dnav/pet/hist_xls/RBRTEd.xls`) | global context | quant | keyless Excel (.xls) file, read with `xlrd` | **Used.** Terms read 11 Nov: public domain with acknowledgement, no robots rule against `/dnav/`; the API needs a key and is not used |
| Federal Reserve H.10 nominal broad dollar index, daily (`www.federalreserve.gov/releases/h10/summary/jrxwtfb_nb.htm`) | global context | quant | keyless HTML table | **Used.** Terms read 11 Nov: public domain, cite the Board; no robots.txt (404) |
| Cboe VIX history (`cdn-api.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv`) | global context | quant | keyless CSV | **Not used.** Cboe's terms forbid storing the content or index values without written permission |
| FRED (Brent, VIX, broad dollar, 10-year) | global context | quant | free API key | **Removed from the defaults (D27).** Terms forbid caching. Switch `FRED_ENABLED=false` kept in config; it does nothing |
| State Bank of Pakistan website (`www.sbp.org.pk`, `easydata.sbp.org.pk`) | macro | quant | pages / EasyData | **Not used.** Every automated fetch got HTTP 403 on 11 Nov; robots.txt and the disclaimer could not be read. Not retried, not worked around |
| yfinance: EEM, FM (emerging / frontier proxies) | global context | quant | optional package, not in `requirements.txt` | Built, off by default (`YFINANCE_ENABLED`), allowed to fail. Never called live |
| State Bank of Pakistan EasyData | PSX (macro) | quant | public download / API | not built; to check |
| Dawn business RSS; GDELT DOC 2.0 tone | PSX / global | qual | RSS; keyless JSON API | **Used (Prompt 4a)**, see "Qualitative sources" below. Tribune, Business Recorder, Profit, Mettis, The News and the NCCPL / scstrade flows are skipped, with reasons there |
| Reddit, YouTube, Bluesky | PSX | qual | free APIs | not built (social posts are not part of Prompt 4a or 4b; the credibility table has `social` 0.2 ready) |
| Loughran-McDonald master dictionary (sraf.nd.edu) | - | word lists | your own download | **Not used by default** (`QUAL_LM_PATH`). Page read 2026-11-12: "free for use in academic research. For commercial licenses, please contact us"; no redistribution terms, so it is never copied into the repository |

Credibility defaults for qualitative sources (used by `docs/qual-quantization.md`) are in "Qualitative sources" below.

## Qualitative sources (Prompt 4a, read 2026-11-12, D29)

Terms and robots.txt were read on 2026-11-12 through helper `web-fetch` agents (one request per URL, no retries). Where a page was
truncated or a model summary stood in for text it is marked. This is a reading, not legal advice. `app/data/qual/registry.py` holds the
same table in code: a source with `allowed=False` is never called (a test proves it), and `QUAL_DISABLED_SOURCES` switches any other off.

| Source | Decision | What was read (2026-11-12) | Credibility default |
|---|---|---|---|
| PSX company announcements (`POST dps.psx.com.pk/announcements`) | **Used; permission received** (`docs/permissions.md`; the terms quoted here are the published ones the permission replaces) | The dps footer "Terms of Use" (read verbatim): no "spiders, robots, avatars, agents, tools or other devices ... except where you have prior written permission", no "systematic retrieval to create collections, compilations, databases", copying only "for your personal, non-commercial use", "PSX & CS prohibit caching" (Use of Links), data licences from marketdatarequest@psx.com.pk. dps.psx.com.pk/robots.txt: 404. www.psx.com.pk/psx/terms-of-use: first 39,952 characters verbatim, the rest a summary (same wording reported) | 0.95 |
| PSX company page (`GET dps.psx.com.pk/company/<T>`), tabs Financial Results / Board Meetings / Others | **Used; permission received** | Same terms. Read only for the tab each announcement is listed under (PSX's category) | 0.95 |
| PSX financial results table (`www.psx.com.pk/psx/announcement/financial-announcements`) | **Used; permission received** | `www.psx.com.pk/robots.txt`: `User-agent: *`, `Disallow:` (empty), `Disallow: /cgi-bin/`. Same Terms of Use. One page per refresh | 1.0 |
| Dawn business RSS (`www.dawn.com/feeds/business`) | **Used; permission received** (written, date to be added, as relayed; `docs/permissions.md`). Every Dawn card and item shows "Source: Dawn" | robots.txt: no rule on feeds, no crawl delay. `dawn.com/terms/` (verbatim): "You shall not copy, reproduce, republish, disassemble, decompile, reverse engineer, download," ... "except for your own personal, non-commercial use. Any other use of the content of this website requires the prior written permission of DAWN." Nothing on feeds, scraping or robots. Feed fresh (newest item 2026-11-12); the descriptions hold the full article, so we cut them to 200 characters. The republication clause above is what the permission covers (as relayed: use of its articles in our app). | 0.7 |
| Express Tribune business RSS | **Skipped** | `tribune.com.pk/copyrights` (verbatim): "Re-use of The Express Tribune content is NOT permitted without prior written consent"; footer: "This material may not be published, broadcast, rewritten, redistributed or derived from." The feed itself was reachable and fresh | - |
| Business Recorder | **Skipped** | robots.txt read (no rule against feeds). The home page answered the automated fetch with HTTP 403; terms and feed not read; not retried | - |
| Profit by Pakistan Today | **Skipped** | `/feed` returned 404, no RSS link, no terms page found; robots.txt allows `/` | - |
| Mettis Global | **Skipped** | `/feed` returned 404, no RSS link, no terms page found | - |
| The News International | **Skipped** | `/rss` lists feeds by category: no business or economy feed, only a general News feed. No terms page found. robots.txt blocks named AI crawlers, not our User-Agent | - |
| FIPI / LIPI flows | **Skipped** | `nccpl.com.pk` answered HTTP 403 (its robots.txt carries content signals including `ai-train=no`); `pakistan.scstrade.com` does not exist in DNS (checked with nslookup); `www.scstrade.com/FIPILIPI.aspx` has no robots.txt (404) and no automated-access terms (only "Users are advised to use the data for the purpose of information only"), but its rows load by JavaScript from an undocumented endpoint, and we do not reverse-engineer one. `GET /market/flows` says so | - |
| GDELT DOC 2.0 API (`api.gdeltproject.org/api/v2/doc/doc`) | **Used** (the API refused once, see below) | `gdeltproject.org/about.html` (verbatim): "available for unlimited and unrestricted use for any academic, commercial, or governmental use of any kind without fee"; "any use or redistribution of the data must include a citation to the GDELT Project and a link to this website". Every item's text carries "Source: The GDELT Project (https://www.gdeltproject.org/)". The 2017 DOC 2.0 post: last 3 months only; daily steps for spans over a week; no rate limit stated. `api.gdeltproject.org/robots.txt` could not be read (connection refused) | 0.5 |

What is stored: for news, headline, link, date (Pakistan day of the pubDate), source and at most 200 characters of the feed's own description
(`snippet_chars`: 200 for Dawn). For PSX: title, time, category, link to the PDF, and the table's numbers. No article and no PDF text in any item.
PDFs are downloaded only with `QUAL_FETCH_PDFS=true` (default false, at most `QUAL_MAX_PDFS` per run), read with the copied extractor, and their text stays in
`data/cache/qual/announcement_pdfs/` (git-ignored). The copied `reports.py` (narrative chunks of long reports) is **not wired in**: its chunks are document text.

### Live check (once, 2026-11-12; OGDC, HBL, LUCK, FFC, HUBC; window 2026-10-13 to 2026-11-12; 5 s spacing)

| Source | Result | Items kept (after merging) |
|---|---|---|
| psx_announcements | ok: 5 list requests and 5 company pages, no refusal | 47 announcements (OGDC 12, HUBC 11, FFC 10, LUCK 10, HBL 4); one repeated posting merged; 39 of 47 carry PSX's tab (Financial Results 11, Board Meetings 10, Others 18); the 8 without a tab are older than the few rows each tab shows |
| psx_results | the first attempt **timed out** (30 s, with the client's retries); one more attempt with a 90 s timeout and no retries worked (1,342 rows, 2026-05-15 to 2026-11-11); the code now asks that page with a 90 s timeout | 10 filings (two per ticker: unconsolidated and consolidated, or "unspecified"); 531 rows of 403 companies outside the universe were counted, not guessed |
| dawn_business | ok: one request, 30 entries, newest 2026-11-12 09:09 | 30 news items, **all MACRO**: none of the 30 headlines names one of the five tickers |
| gdelt_tone | **refused: HTTP 429 on the fifth request** (the "IMF Pakistan" query), after the client's backoff retries; stopped, nothing else tried. GDELT now gets a 10 s gap (`GDELT_MIN_INTERVAL_S`), **untested live** | 27 tone items from the two queries that had finished: "Pakistan economy" 13, "State Bank of Pakistan" 14. "IMF Pakistan" and the five company queries were not fetched |
| tribune, brecorder, profit, mettis, thenews, fipi_lipi | never called (registry) | 0 |

Blocked or refused: GDELT (429); NCCPL (403) and the Business Recorder home page (403), both in the helper's read. Nothing was solved, bypassed or retried by another route.
In total 114 qualitative items. The snapshot `qual-5tickers-2026-11` (5 tickers, 2026-10-13 to 2026-11-12) has 387 items with prices and indicators, `items_sha256` `7ed23ddd...`,
rebuilt cache-only to the same hash.

### Ex-dividend dates: derived, not shown

PSX's results table shows the book closure ("12/11/2026 - 13/11/2026") but no ex-dividend date. The item stores `book_closure_start` / `book_closure_end` as shown and an
`ex_dividend_date` that is **derived** (it says so in `ex_dividend_date_basis` and in its text): the last PSX trading day before the closure starts. Checked on 2026-11-12
against the cached prices of 27 cash payouts of 18 tickers (the table has 29; two closures are too recent to have prices; percent of an assumed face value of Rs 10 gives the expected drop): on that day the median realised one-day move is
0.85 times the expected dividend drop (22 of 27 at least half of it); on the other days, from 3 trading days before to 1 after, the median is between -0.32 and 0.01. So the rule fits; it is
not proven. One payout (OGDC, closure from 2026-11-11) fits the closure-start day better; PSX's "XD" mark on the company page is not a clean test (EFERT and MCB still carried it eight days
after their closures); and the face value of Rs 10 is assumed. The payout codes are read with an **assumed legend** (D cash, B bonus, R right, F final, i / ii / iii interim): PSX shows none.
Percentages are of face value, so no per-share amount is computed from the table (the PDF text, when downloaded, may state it).

### Known limits of the qualitative data

- The results table covers about six months (from 2026-05-15). A 12-month window has no filings for the older half. The announcements list reaches back further (up to `QUAL_MAX_PAGES_PER_TICKER` pages of 50 rows).
- A news feed holds only its newest entries: history builds up as the cache collects copies of the feed. The 12-month snapshot has no news history yet. GDELT reaches back 3 months at most.
- Items are dated by the day the source published them in Pakistan time. As-of D means after the PSX close on D, so an announcement posted at 17:00 on D is visible at as_of D. Whether a decision is really taken after every such posting is an assumption.
- Matching news to tickers is by name, ticker in capitals and a hand-written alias list (`app/data/universe.json`); misses are possible (all 30 live headlines were market-level).

## Announcement backfill for the event study (Prompt 4b, 2026-11-12)

Command: `python -m app.data.qual.backfill --tickers-file app/data/universe.json --from-year 2012 --end 2026-11-12 --live` (from `backend/`).
One calendar year per request window, 50 rows a page, 5 s apart, project User-Agent, PSX's own token, stop on any refusal, going back stops after two empty years.
A past year is cached once and never fetched again. Under PSX's written permission (`docs/permissions.md`; the published terms forbid robots and database building without it); this run is far larger than the 4a check, see the numbers below.

Run on 2026-11-12, 07:43 to 08:28 UTC, after one probe request (07:43, OGDC from 2000) to see how far PSX goes back: **459 live list requests, no refusal, no 429, no failure.** 14,369 announcements (after per-ticker de-duplication by
PSX document id) for the 25 tickers, oldest 2012-01-02. PSX shows more: OGDC has 743 announcements from 2000 on, so 2012 is our choice, not PSX's limit;
prices start on 2016-11-11, so nothing older can enter the event study anyway. Per ticker (items, oldest): OGDC 613 (2012-01-03), PPL 677, POL 482, MARI 694,
PSO 373, SNGP 673, ATRL 466, HUBC 598, LUCK 580, DGKC 280 (2012-04-10), MLCF 416, FCCL 472, FFC 829, EFERT 652 (2014-01-20; nothing in 2012-2013), FATIMA 488,
MCB 605, UBL 1,049, HBL 1,025, MEBL 669, NBP 343, AKBL 408, BAFL 1,023, SYS 405 (2015-03-12), TRG 402, **ENGROH 147 (2025-01-06 only: earlier history is under the
old symbol ENGRO, not fetched)**. The report is `data/cache/qual/backfill-2026-11-12.json` (git-ignored). Old rows have no PSX category (the tabs show only the newest
few), so the classifier works from the title; many old titles are only the company's name or "Material Information" and cannot be typed (see `docs/signal-usefulness.md`).

**The results table was not back-filled:** it is one static page holding about six months (from 2026-05-15 on 2026-11-12), with no archive link. EPS history
before May 2026 is therefore not available from PSX's table; daily runs add to it from now on (every cached copy is read).

## Daily collection (Prompt 4b)

`python -m app.data.qual.collect_daily --live` (from `backend/`, with the virtual environment active). One run asks: PSX announcements of the 25 tickers for the
last 30 days and their company pages (about 50 requests), the results table (1), Dawn business RSS (1) and GDELT for "Pakistan economy", "State Bank of Pakistan" and
"IMF Pakistan" (6 requests, 10 s apart); `--gdelt-companies` adds two GDELT requests per ticker. About 60 requests, roughly 6 minutes. Everything is appended to
`data/cache/qual/` and a log is written to `data/cache/logs/collect-<date>.json`. A refusal stops that operator's sources for the run. Without `--live` (and with
`LIVE_FETCH=false`) it fetches nothing. Then rebuild the signal store from the cache: `python -m app.signals.build --name sig-<date> --tickers-file app/data/universe.json
--start 2016-11-11 --end <date> [--llm]`.

Windows Task Scheduler (nothing is scheduled by the code; these are the steps if you want it):
1. Open Task Scheduler, Action > Create Task. General: name `FaithfulTrader daily collect`, "Run only when user is logged on".
2. Triggers > New: Daily, at 18:00 (after the PSX close and the evening announcements), Enabled.
3. Actions > New: Program `powershell.exe`, Arguments
   `-NoProfile -ExecutionPolicy Bypass -Command "Set-Location C:\dev\faithful-trader\backend; ..\.venv\Scripts\python.exe -m app.data.qual.collect_daily --live"`,
   Start in `C:\dev\faithful-trader\backend`.
4. Conditions: tick "Start only if the following network connection is available: Any connection". Settings: "Stop the task if it runs longer than 1 hour",
   "Do not start a new instance" if one is running.
5. Check the log file of the day in `data/cache/logs/`; exit code 2 means a source refused (look at `blocked` in the log).

## Price source comparison (run once, 2026-11-11, 17:12 to 17:14 UTC)

Command: `python -m app.data.quant.compare_sources --live --out <file>` (requires an explicit `--live`; spacing 5 s between
requests; stops on any refusal). Ten tickers (OGDC, PPL, PSO, HUBC, LUCK, ENGRO, FFC, MCB, UBL, HBL), each fetched once with
each source, then the index probes last. 24 history requests plus the token page loads, 2 min 17 s in total, no refusal, no 429.

The two sources are two implementations of one feed (both call `POST /historical` on dps.psx.com.pk with PSX's `X-Req-Id`
token), so identical data is the expected result and the comparison measures the implementations, not two datasets.

| Measure | psxdata 1.2.0 (pinned) | `psx_dps` (ours, copied client + DpsSession) |
|---|---|---|
| Stock fetches that worked | 10 of 10 | 10 of 10 |
| Failures | 0 | 0 |
| Rows per ticker | 2,478 (OGDC, PPL, PSO, HUBC, FFC, MCB, UBL, HBL), 2,473 (LUCK), 2,018 (ENGRO) | identical |
| Date coverage | 2016-11-11 to 2026-11-11 (ENGRO: to 2025-01-03) | identical |
| Rows that differ between the two (open, high, low, close, volume) | 0 of 24,315 rows compared | 0 |
| Missing days against the union calendar of the ten | 0 for eight tickers, 5 for LUCK (same in both), 460 for ENGRO (it stopped trading in the data) | identical |
| Rows flagged inconsistent (open/high/low/close) | 0 to 4 per ticker | identical |
| Seconds per fetch | 2.5 to 8.8 (mean 5.8), includes our 5 s spacing wait | 3.5 to 10.0 (mean 5.9), same |
| User-Agent | **a Chrome 122 browser string by default**; we replace it on both of its sessions with the project's | the project's own, set by `PoliteClient`, cannot be overridden by callers |
| Spacing and retries | its own 2 requests per second and up to 3 attempts (1 s, 2 s) outside our throttle; token page load not spaced by us | every request, token page included, goes through our throttle and our retry rules |
| Proxies | reads `HTTP(S)_PROXY` from the environment unless told otherwise; we set `trust_env=False` | no proxy support at all |
| Runtime dependencies added | requests, pyarrow, diskcache, tqdm, lxml, bs4 | bs4 (and lxml, shared) |
| Index history (KSE100, BKTI, OGTI) | **not shown to work**: KSE100 and OGTI were rejected for duplicate dates in the comparison and never retried after the fix | fetched in the build after the fix (3 of 3); the comparison itself rejected KSE100 and OGTI |

*(Superseded in part by D27, see "Corporate actions" below: the jumps are now back-adjusted when a clean ratio explains them.)* **Adjusted for bonus and dividends? Not for splits and bonus issues (shown); cash dividends are probably not either (inferred, not shown).** Both sources return prices as PSX printed them. Evidence: LUCK closes 358.88 on
2025-04-28 after 1,751.45 the day before (-79.5 %, a share split) and UBL 261.81 on 2025-06-23 after 524.19 (-50.05 %, a bonus
issue). Across the ten tickers there are nine one-day moves beyond 11 % in ten years (PPL 2, PSO 3, HUBC, LUCK, ENGRO, UBL),
none of them explained by trading; they are flagged as suspected unadjusted events (`jump_20d`, `jump_252d`, and a sentence in
the price item). Smaller events (a 5 % bonus, most cash dividends) stay inside the daily limit and cannot be told apart from
trading; we do not try. Whether PSX adjusts its previous-close reference on ex-dividend dates was not checked.

**Daily price limit: the data says 10 %, not 7.5 %.** In the last three years the ten tickers have 33 close-to-close moves of
exactly 10.00 % (+-0.05), none between 10.05 % and 11 %, and the only larger moves are the LUCK and UBL events above. A 7.5 %
default would have flagged ordinary limit moves as corporate actions, so the limit defaults to 10 (now the dated `PRICE_LIMIT_SCHEDULE`, see "Price limit" below). It is still a
setting for you to confirm against PSX's rules; earlier years may have had a smaller limit.

**ENGRO is stale**: its history stops on 2025-01-03 in both sources (677 days before the run). It is not in the universe
(`app/data/universe.json`; all of its tickers were later checked live, see "Universe check" below: ENGRO trades as ENGROH) and the builder skips and reports any ticker whose newest row is more than 10 days old.

**Decision (D22):** primary `psx_dps`, fallback `psxdata`, setting `PRICE_SOURCE`. The data is a tie, so the choice is about
control: with our own source every request goes through one throttle, one User-Agent and one stop-on-refusal rule, and there is
no patching of a third-party client's private attributes. psxdata stays as the fallback because, if PSX changes its markup and
our parser breaks, a maintained library may be fixed first. The fallback is used for server errors, timeouts and changed pages,
**never after a refusal** (both talk to the same host, so switching would work around it).

What the comparison did not measure: how long each source stays correct (one day of observation), true per-request latency
(the 5 s spacing dominates the seconds above), behaviour under a real refusal (none happened; covered by tests with fakes).

## Macro and global sources

- **Frankfurter, provider SBP.** Docs read 11 Nov (frankfurter.dev, the v2 OpenAPI file). `GET /v2/providers/sbp/rates?base=usd&quotes=pkr&from=&to=`
  returns a JSON array of `{date, base, quote, rate}`. SBP coverage starts 2013-07-02, rate type "daily average banks' floating
  rate". Frankfurter says caching is encouraged and that rate limiting has no published numbers. The publication time of the SBP
  rate relative to the PSX close is **not stated anywhere**, so the value for day D is dated D plus `USDPKR_LAG_TRADING_DAYS`
  (default 1). First live run: 36 observations in the window, newest 2026-10-30. SBP's own terms
  (`sbp.org.pk/our-operations/disclaimer`) were not read: to check.
- **FRED: removed from the defaults (D27).** The terms (fred.stlouisfed.org/legal, read 11 Nov through a helper agent) say you may not
  "store, cache, or archive any portion of the FRED Services or FRED Content". Our design caches every fetch and freezes snapshots, so
  the four FRED series were replaced by their official publishers below. The FRED client code and its tests were deleted;
  `FRED_ENABLED=false` stays in config and has no effect (the loader says so if you set it).

### Terms read for the replacement sources (all on 2026-11-11, through helper agents, so quotes are as they reported them)

A reading of a terms page is not legal advice. Where a page was truncated or a model summary stood in for text, it is marked.

| Source | robots.txt | What the terms say | Verdict |
|---|---|---|---|
| **US Treasury** daily par yield curve | `home.treasury.gov/robots.txt`: `User-agent: *`, `Allow: /`, no Crawl-delay | Footer pages read: Site Policies and Notices (list of documents, nothing on reuse), Privacy Policy (the first 39,900 of 58,800 characters verbatim; the rest only as a summary: nothing on reuse), the interest-rate FAQ. **No page grants or restricts reuse of the data**; it is US government data. Contact on the FAQ: debt.management@treasury.gov | **Used.** Absence of a restriction is what was found, not an explicit licence. Source and date shown on every item |
| **EIA** Europe Brent spot (RBRTE) | `www.eia.gov/robots.txt`: `Allow: /`, many Disallow lines, none for `/dnav/` or `/petroleum/`, no Crawl-delay | Copyright and reuse page: "U.S. government publications are in the public domain"; you may use and distribute data and files, with an acknowledgement that includes the publication date; third-party material may need permission. Privacy and security policy: bots that "excessively access" are a problem (example: several requests per second) and EIA may block robots without contact information | **Used.** We make one request per build, 5 s apart. **Open points:** (1) the files carry a Thomson Reuters logo and no page read states a restriction on that source, so a Thomson Reuters limit is *unverified*; (2) EIA wants bots to identify an owner: our User-Agent names the project and only includes a contact if `CONTACT_EMAIL` is set in `backend/.env` (your decision; not set by us). The `api.eia.gov` API returned 403 and needs a key: not used |
| **Federal Reserve Board** H.10 broad dollar | `www.federalreserve.gov/robots.txt` returns **404** (no rules served; that it means "no restriction" is our inference) | `disclaimer.htm`, "Copyright/trademark": information on the Board's site "is in the public domain and may be copied and distributed without permission"; "Please cite to the Board as the source." No page read addresses automated access. The website-linking policy bans attempts to defeat security features | **Used.** Cited as "Federal Reserve Board, H.10". The Board's Data Download Program is being retired (the release page says so), so we read the daily table page `summary/jrxwtfb_nb.htm` |
| **Cboe** VIX history file | `www.cboe.com/robots.txt`: only `/book/` and volume reports disallowed. `cdn.cboe.com` and `cdn-api.cboe.com` robots: HTTP 403 (not readable) | `cboe.com/terms` section 2: one copy for personal non-commercial use; you "may not otherwise copy, reproduce, alter, store either in hard copy or in an electronic retrieval system" the Materials without prior written consent. `cboe.com/global-disclaimers`: no data or index values "may be ... stored in a database or retrieval system, without the prior written permission of Cboe". `cboe.com/use-of-content`: approval needed in advance | **Not used.** We cache every file and freeze it in snapshots, which is storing. The VIX item is left off and `availability` says why. To get it: ask permissions@cboe.com in writing, or accept a live-only, never-stored design (not built) |
| **SBP** (`sbp.org.pk`, `easydata.sbp.org.pk`) | HTTP 403 | Disclaimer page HTTP 403 | **Not used.** All four SBP URLs tried returned 403 to the helper's automated fetch (robots.txt, the disclaimer, `ecodata/index2.asp`, EasyData). Treated as a host-level refusal: not retried and no other SBP page tried. See the USD/PKR section |

**Series details (checked live 2026-11-11 with our client).**
- Treasury: header `Date,"1 Mo",...,"10 Yr",...`, dates `MM/DD/YYYY`, `N/A` for a missing value. 2026 file: 01/02/2026 to 11/10/2026.
  The page says only that Treasury publishes "on a daily basis"; the time of day is not stated, so the one-day rule applies (D23).
- EIA: sheet `Data 1`, header rows then (Excel date, value). Workbook metadata: latest data 11/3/2026, release 11/4/2026, next release
  11/12/2026. This is the only evidence for the 9-day lag (D23); the EIA release schedule is not verified. The binary file is converted
  to a `date,value` text file before it is cached (the cache stores text).
- Fed: table rows `D-MON-YY`, value or `ND`; released Mondays 4:15 p.m. for the previous business week (11 Nov: last release 9 Nov).
  The series id (`JRXWTFB_N.B`) was inferred from the page name `jrxwtfb_nb`; it is not shown as text on a page we read.
- All three accept a project User-Agent and worked on the first request; none refused.

### USD/PKR: age and a fresher official source

- Frankfurter (provider SBP) stays, with the STALE flag. Each item now carries `values["age_days_at_item_date"]` and the text says
  "age at that date: N calendar days"; `GET /market/context` has a `series` list with `observation_date`, `visible_from`,
  `age_days` (as_of minus observation date) and `stale` per series, so a reader sees that the newest rate is 12 days old on 2026-11-11.
- **A fresher official SBP source: none found that we may use.** SBP's own pages (interbank rates, EasyData) all answered 403 to automated
  fetches, so we know neither their freshness nor their terms. A human can open them in a browser and read the disclaimer; EasyData
  needs an API key (our understanding, not confirmed by us). We do not scrape pages that refuse automated access. Frankfurter's
  newest SBP rate was 2026-10-30 on 2026-11-11; whether SBP itself had published later is unknown.

- **yfinance (EEM, FM).** Unofficial, can break or be blocked; Yahoo's terms not read. Off by default.

## Universe check (live, 2026-11-11)

Command: `python -m app.data.quant.verify_universe --live --out <report.json> --extra ENGROH` (`app/data/quant/verify_universe.py`). For
each of the 29 tickers in the old universe plus the candidate ENGROH: the full history (the 10 histories already cached that day were
read from the cache; the other 20 were fetched) and the company page `dps.psx.com.pk/company/<SYMBOL>`, 5 s apart, one polite client,
stop on any refusal. **No refusal, no failure, no 429.** The company page (`.quote__name`, `.quote__sector`) gives the name and the
sector; it does **not** show index membership (KSE-100 and the others appear only in the page's market ticker), so **KSE-100 membership
is not recorded anywhere in the universe** and nothing claims it. The page appends `XD` to the name on an ex-dividend day; that is
stripped from `names` and kept in `name_as_shown`.

Findings:
- Every one of the 29 symbols trades through 2026-11-11 (none is stale) and every name matches what was written from memory. The
  stale symbol of the earlier comparison was **ENGRO**, which is not in the universe: it is now **ENGROH, Engro Holdings Limited**
  (sector shown: "INV. BANKS / INV. COS. / SECURITIES COS."), a holding company, so it behaves differently from the old ENGRO. Its
  history from 2016 is returned under the new symbol; the break on 2025-01-06 (-13.57 %, no clean ratio) is probably the restructuring and
  is excluded from the indicators as "not adjusted".
- Sectors now follow the source's wording (title-cased).
- Kept: a median daily traded value of at least 100 million PKR over the last 120 sessions, computed from the cached unadjusted
  prices. Dropped for liquidity (median in million PKR): CHCC (53.7), BAHL (57.6), EPCL (16.8), INDU (23.9), MTL (54.5). That leaves **25 stocks**, none "from memory"
  (`verified_on` = 2026-11-11 on each; the API `/tickers` shows it). The industry groups Automobile Assembler and Chemical are gone with them.
- The 100 million threshold is mine, not yours: change it by editing the file.

| Ticker | Name as shown by PSX | Sector as shown | First date | Last date | Rows | Median traded value, last 120 sessions (million PKR) |
|---|---|---|---|---|---|---|
| OGDC | Oil & Gas Development Company Limited XD | OIL & GAS EXPLORATION COMPANIES | 2016-11-11 | 2026-11-11 | 2,478 | 912.7 |
| PPL | Pakistan Petroleum Limited XD | OIL & GAS EXPLORATION COMPANIES | 2016-11-11 | 2026-11-11 | 2,478 | 821.9 |
| POL | Pakistan Oilfields Limited | OIL & GAS EXPLORATION COMPANIES | 2016-11-11 | 2026-11-11 | 2,478 | 111.8 |
| MARI | Mari Energies Limited | OIL & GAS EXPLORATION COMPANIES | 2016-11-11 | 2026-11-11 | 2,478 | 292.2 |
| PSO | Pakistan State Oil Company Limited XD | OIL & GAS MARKETING COMPANIES | 2016-11-11 | 2026-11-11 | 2,478 | 629.4 |
| SNGP | Sui Northern Gas Pipelines Limited | OIL & GAS MARKETING COMPANIES | 2016-11-11 | 2026-11-11 | 2,478 | 171.5 |
| ATRL | Attock Refinery Limited | REFINERY | 2016-11-11 | 2026-11-11 | 2,478 | 510.5 |
| HUBC | The Hub Power Company Limited XD | POWER GENERATION & DISTRIBUTION | 2016-11-11 | 2026-11-11 | 2,478 | 478.9 |
| LUCK | Lucky Cement Limited | CEMENT | 2016-11-11 | 2026-11-11 | 2,473 | 484.6 |
| DGKC | D.G. Khan Cement Company Limited | CEMENT | 2016-11-11 | 2026-11-11 | 2,478 | 705.2 |
| MLCF | Maple Leaf Cement Factory Limited | CEMENT | 2016-11-11 | 2026-11-11 | 2,478 | 949.6 |
| FCCL | Fauji Cement Company Limited | CEMENT | 2016-11-11 | 2026-11-11 | 2,478 | 236.3 |
| FFC | Fauji Fertilizer Company Limited XD | FERTILIZER | 2016-11-11 | 2026-11-11 | 2,478 | 479.9 |
| EFERT | Engro Fertilizers Limited XD | FERTILIZER | 2016-11-11 | 2026-11-11 | 2,478 | 144.1 |
| FATIMA | Fatima Fertilizer Company Limited | FERTILIZER | 2016-11-11 | 2026-11-11 | 2,475 | 100.6 |
| MCB | MCB Bank Limited XD | COMMERCIAL BANKS | 2016-11-11 | 2026-11-11 | 2,478 | 130.3 |
| UBL | United Bank Limited | COMMERCIAL BANKS | 2016-11-11 | 2026-11-11 | 2,478 | 607.6 |
| HBL | Habib Bank Limited | COMMERCIAL BANKS | 2016-11-11 | 2026-11-11 | 2,478 | 348.1 |
| MEBL | Meezan Bank Limited XD | COMMERCIAL BANKS | 2016-11-11 | 2026-11-11 | 2,460 | 446.6 |
| NBP | National Bank of Pakistan | COMMERCIAL BANKS | 2016-11-11 | 2026-11-11 | 2,478 | 435.7 |
| AKBL | Askari Bank Limited XD | COMMERCIAL BANKS | 2016-11-11 | 2026-11-11 | 2,477 | 204.4 |
| BAFL | Bank Alfalah Limited XD | COMMERCIAL BANKS | 2016-11-11 | 2026-11-11 | 2,477 | 121.5 |
| SYS | Systems Limited | TECHNOLOGY & COMMUNICATION | 2016-11-11 | 2026-11-11 | 2,465 | 150.2 |
| TRG | TRG Pakistan Limited | TECHNOLOGY & COMMUNICATION | 2016-11-11 | 2026-11-11 | 2,478 | 171.2 |
| ENGROH | Engro Holdings Limited | INV. BANKS / INV. COS. / SECURITIES COS. | 2016-11-11 | 2026-11-11 | 2,458 | 361.8 |

## Corporate actions (D27)

Unadjusted jumps are no longer treated as returns. A one-day move beyond the day's price limit plus 1 point is a "break". If one clean
ratio (1.25, 1.5, 2, 4, 5 or 10) explains a downward break to within 5 % and no second ratio also fits inside the limit, the earlier
prices are divided by that **inferred** factor (volumes multiplied) in the calculations and the items say "adjusted by inferred factor";
the raw printed close stays visible in the item. Any other break (no clean ratio, ambiguous, or upward) is not adjusted and every
indicator whose window crosses it is left out, and the item says so. Cash dividends are never adjusted. The adjustment is **inferred from
prices alone**: there is no corporate-actions record behind it, so a factor can be wrong.

Events found in the full histories of the 25 tickers (30 in ten years; also in the snapshot manifest under `corporate_actions`):
the two the user named come out as **LUCK 2025-04-28 -79.51 % -> factor 5 (residual move +2.45 %)** and **UBL 2025-06-23 -50.05 % -> factor 2 (residual -0.11 %)**; also
SYS 2025-06-02 factor 5 (residual -4.98 %, close to the 5 % limit), BAFL 2026-04-20 factor 2, NBP 2026-03-17 factor 1.25 and older 1.25 events
(PSO x3, POL, ATRL, HUBC). Left unadjusted (windows excluded): MARI 2024-09-16 (-88.24 %, ratio 8.5: no clean ratio, a 10-for-1 split plus a +17.6 % move
is impossible inside the limit, so the factor is something else), SYS 2022-03-31 (ratio 1.894, residual +5.6 % for factor 2, just over the limit of 5 %),
ENGROH 2025-01-06, and sixteen drops of 11 to 17 % that are probably large cash dividends (POL x3, PPL x2, AKBL x3, BAFL x2, SNGP x2, NBP, MEBL, SYS, ENGROH 2023).
Those are guesses about causes; the prices alone do not say.

## Price limit (D27, replaced by D28)

`PRICE_LIMIT_SCHEDULE` (config, JSON list of `[start date, percent]`) replaces the single `PRICE_LIMIT_PCT`. Default (D28):
`[["2023-11-11", 7.5], ["2024-05-27", 8.0], ["2024-06-10", 8.5], ["2024-06-24", 9.0], ["2024-07-08", 9.5], ["2024-07-22", 10.0]]`.

- **Source:** a PSX notice reported by ProPakistani on 2024-05-21 (the limit rises from 7.5 % to 10 % in five fortnightly steps, 27 May to
  22 July 2024). We read the news report, not the notice itself.
- **The 7.5 % before 27 May 2024 is the notice's "existing level".** Its start date, 2023-11-11, is only the start of the window we checked, **not
  the date PSX introduced it**. Older values are not guessed: an earlier date uses 7.5 and the item text says the date is outside the schedule.
- **No change after July 2024 has been checked.** What supports 10 % since then is the data. **Check against the cached histories of the
  25 stocks and the earlier ones, 2026-11-12:** moves within 0.06 points of the limit in force: 52 at 7.5 % (2023-11-11 to 2024-05-26), 1 at 8, 9 at
  8.5, 2 at 9, 0 at 9.5 (fortnights of few rows) and 144 at 10 % since 2024-07-22. Moves beyond the limit in force: 3 in the 7.5 % period
  (AKBL -10.13 % on 2024-03-20, BAFL -9.83 % on 2024-03-13, EFERT -8.53 % on 2024-04-29; probably ex-dividend days, which the price alone does not
  prove), none in the stepping fortnights, 11 under 10 % (the split and bonus events and large dividends listed under "Corporate actions").
  So the data fit the schedule; they do not prove it.
- Still for you: confirm the schedule against the PSX notice or rulebook.

## Compliance notes for this layer

- PSX's Terms of Use restrict automated retrieval without written permission (teammate's reading, 13 Oct, in
  `Multi_Agent_Portfolio_Management_Backend/docs/sources-and-compliance.md`); the teammate repo's decisions D3 and D7 accepted low-volume
  retrieval with the page's own token (**superseded for PSX prices too by PSX's written permission of 2026-11-12, as relayed: `docs/permissions.md`**). This layer keeps those limits: low volume (about 35 requests in the whole of Prompt 3),
  5 s spacing, project User-Agent, cache first, `LIVE_FETCH=false` by default, no CAPTCHA handling, no proxies, stop on refusal.
- **Finding:** psxdata's default User-Agent imitates Chrome, which is not what D7 allows ("project-identifying User-Agent").
  It is overridden to the project's in `PsxdataSource`; a test asserts it.
- Raw PSX data is never committed: `data/cache/` and everything inside `data/snapshots/<name>/` except `manifest.json` are git-ignored.

## The combined snapshot `psx-full-2026-11` (Prompt 6, 2026-11-13, D34)

Built once with `python -m app.data.build_snapshot --name psx-full-2026-11 --tickers-file app/data/universe.json --start 2025-11-13 --end 2026-11-12 --live --qual` (PSX price histories refreshed at 5 s spacing, no refusal; USD/PKR, Treasury, EIA and Fed H.10 from their caches; the Dawn feed and the PSX results table refreshed once; GDELT stopped by HTTP 429 on its second query, nothing retried).
34,084 items, `items_sha256` `04a2622f8b89dbf11a1e7cfd22b32565505080954df3a2325cd2db7e509bfd30`, rebuilt cache-only to identical bytes; log in `data/cache/logs/build-psx-full-2026-11.log` (git-ignored). Qualitative items are read from every cached copy: announcements from the 2026-11-12 backfill (1,162 over the year), 88 filings (the table holds about six months), 33 news items (Dawn keeps about a month), 67 tone items (market-level
series only; the per-company GDELT queries were never fetched). Signal cards and summaries are not in the snapshot: the evidence store builds them for any as_of from the signal store `sig-2026-11-12`.

