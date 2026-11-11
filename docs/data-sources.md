# Data sources

Free tiers and free public sources only. Polite fetching: rate limit, clear User-Agent, local cache, robots.txt and
site terms respected, `LIVE_FETCH=false` by default; no CAPTCHA bypass, no anti-bot proxies. "To check" means the terms
have not been read yet for this project: read them before the first live fetch and record the date here.

| Source | Market | Quant / qual | Access method | Status (dates are 2026) |
|---|---|---|---|---|
| PSX Data Portal `dps.psx.com.pk`, `POST /historical` (daily OHLCV, per symbol, whole history) | PSX | quant | our `PsxDpsSource` (copied `PoliteClient` + `DpsSession`), or the `psxdata` package | **Used (Prompt 3).** 11 Nov: 20 of 20 stock fetches ok, identical rows from both implementations. Terms: see "Compliance" below |
| PSX indices (KSE100, BKTI, OGTI) via the same `/historical` endpoint | PSX | quant | same | **Used, `psx_dps` only.** In the comparison run both sources' KSE100 and OGTI fetches were rejected by our validator (duplicate dates); BKTI was not probed. After the validator learned to drop identical duplicate rows, the build fetched all three through `psx_dps` (KSE100 2,478 rows from 2016-11-11, BKTI and OGTI 871 rows from 2021-10-25; the cache records the dropped duplicates: 1, 2 and 2). psxdata was never retried for an index |
| PSX Data Portal announcements, company filings, financial results table | PSX | qual / quant | teammate's `DpsSession`, static HTML table, PDFs | Not built yet (Prompt 4); to check |
| Frankfurter API, provider SBP (`api.frankfurter.dev/v2/providers/sbp/rates`) | macro | quant | plain GET, `base=USD&quotes=PKR&from=&to=` | **Used.** 11 Nov: worked, but the newest SBP rate was 2026-10-30 (12 days old, reported as STALE) |
| FRED: Brent `DCOILBRENTEU`, VIX `VIXCLS`, broad dollar `DTWEXBGS`, 10-year `DGS10` | global context | quant | free API key (`FRED_API_KEY`) | **Built and tested offline, switched OFF** (`FRED_ENABLED=false`): the FRED terms forbid caching (see "Compliance"). Never called live |
| yfinance: EEM, FM (emerging / frontier proxies) | global context | quant | optional package, not in `requirements.txt` | Built, off by default (`YFINANCE_ENABLED`), allowed to fail. Never called live |
| State Bank of Pakistan EasyData | PSX (macro) | quant | public download / API | not built; to check |
| Business news sites, Reddit, YouTube, Bluesky | PSX | qual | RSS / free APIs | not built (Prompt 4); to check |

Credibility defaults for qualitative sources (used by `docs/qual-quantization.md`) will be added here: exchange filings
highest, anonymous social posts lowest.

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

**Adjusted for bonus and dividends? Not for splits and bonus issues (shown); cash dividends are probably not either (inferred, not shown).** Both sources return prices as PSX printed them. Evidence: LUCK closes 358.88 on
2025-04-28 after 1,751.45 the day before (-79.5 %, a share split) and UBL 261.81 on 2025-06-23 after 524.19 (-50.05 %, a bonus
issue). Across the ten tickers there are nine one-day moves beyond 11 % in ten years (PPL 2, PSO 3, HUBC, LUCK, ENGRO, UBL),
none of them explained by trading; they are flagged as suspected unadjusted events (`jump_20d`, `jump_252d`, and a sentence in
the price item). Smaller events (a 5 % bonus, most cash dividends) stay inside the daily limit and cannot be told apart from
trading; we do not try. Whether PSX adjusts its previous-close reference on ex-dividend dates was not checked.

**Daily price limit: the data says 10 %, not 7.5 %.** In the last three years the ten tickers have 33 close-to-close moves of
exactly 10.00 % (+-0.05), none between 10.05 % and 11 %, and the only larger moves are the LUCK and UBL events above. A 7.5 %
default would have flagged ordinary limit moves as corporate actions, so `PRICE_LIMIT_PCT` now defaults to 10. It is still a
setting for you to confirm against PSX's rules; earlier years may have had a smaller limit.

**ENGRO is stale**: its history stops on 2025-01-03 in both sources (677 days before the run). It is not in the universe
(`app/data/universe.json`, 29 stocks, of which only 9 have ever been fetched: see the note in that file) and the builder skips and reports any ticker whose newest row is more than 10 days old.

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
- **FRED.** The terms (fred.stlouisfed.org/legal, read 11 Nov through a helper agent, quoted there) say you may not "store, cache, or
  archive any portion of the FRED Services or FRED Content" and that the free API is for personal, non-commercial use; some
  series are third-party copyrighted. Our design caches every fetch and freezes snapshots, so FRED stays off until you decide
  (D24). Options: ask FRED for permission, drop FRED and use another source, or fetch FRED live without storing (which this
  design does not do). FRED's rate limit and `output_type=4` (initial release) behaviour were not documented on the pages read,
  so release dates are approximated by configured lags (D23).
- **yfinance (EEM, FM).** Unofficial, can break or be blocked; Yahoo's terms not read. Off by default.

## Compliance notes for this layer

- PSX's Terms of Use restrict automated retrieval without written permission (teammate's reading, 13 Oct, in
  `Multi_Agent_Portfolio_Management_Backend/docs/sources-and-compliance.md`); the team's decisions D3 and D7 accept low-volume
  retrieval with the page's own token. This layer follows those limits: low volume (about 35 requests in the whole of Prompt 3),
  5 s spacing, project User-Agent, cache first, `LIVE_FETCH=false` by default, no CAPTCHA handling, no proxies, stop on refusal.
- **Finding:** psxdata's default User-Agent imitates Chrome, which is not what D7 allows ("project-identifying User-Agent").
  It is overridden to the project's in `PsxdataSource`; a test asserts it.
- Raw PSX data is never committed: `data/cache/` and everything inside `data/snapshots/<name>/` except `manifest.json` are git-ignored.
