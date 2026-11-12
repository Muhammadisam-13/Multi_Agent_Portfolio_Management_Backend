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
| US Treasury daily par yield curve, 10 Yr (`home.treasury.gov/.../daily-treasury-rates.csv/<year>/all?type=daily_treasury_yield_curve...`) | global context | quant | keyless CSV, one file per calendar year | **Used (Prompt 3 fix).** Terms read 11 Nov: robots allows all, no restriction found. See "Macro and global sources" |
| EIA Europe Brent spot price FOB (`www.eia.gov/dnav/pet/hist_xls/RBRTEd.xls`) | global context | quant | keyless Excel (.xls) file, read with `xlrd` | **Used.** Terms read 11 Nov: public domain with acknowledgement, no robots rule against `/dnav/`; the API needs a key and is not used |
| Federal Reserve H.10 nominal broad dollar index, daily (`www.federalreserve.gov/releases/h10/summary/jrxwtfb_nb.htm`) | global context | quant | keyless HTML table | **Used.** Terms read 11 Nov: public domain, cite the Board; no robots.txt (404) |
| Cboe VIX history (`cdn-api.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv`) | global context | quant | keyless CSV | **Not used.** Cboe's terms forbid storing the content or index values without written permission |
| FRED (Brent, VIX, broad dollar, 10-year) | global context | quant | free API key | **Removed from the defaults (D27).** Terms forbid caching. Switch `FRED_ENABLED=false` kept in config; it does nothing |
| State Bank of Pakistan website (`www.sbp.org.pk`, `easydata.sbp.org.pk`) | macro | quant | pages / EasyData | **Not used.** Every automated fetch got HTTP 403 on 11 Nov; robots.txt and the disclaimer could not be read. Not retried, not worked around |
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
  `Multi_Agent_Portfolio_Management_Backend/docs/sources-and-compliance.md`); the team's decisions D3 and D7 accept low-volume
  retrieval with the page's own token. This layer follows those limits: low volume (about 35 requests in the whole of Prompt 3),
  5 s spacing, project User-Agent, cache first, `LIVE_FETCH=false` by default, no CAPTCHA handling, no proxies, stop on refusal.
- **Finding:** psxdata's default User-Agent imitates Chrome, which is not what D7 allows ("project-identifying User-Agent").
  It is overridden to the project's in `PsxdataSource`; a test asserts it.
- Raw PSX data is never committed: `data/cache/` and everything inside `data/snapshots/<name>/` except `manifest.json` are git-ignored.
