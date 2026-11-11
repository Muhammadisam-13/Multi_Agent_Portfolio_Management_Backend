# Data sources (skeleton)

Free tiers and free public sources only. Polite fetching: rate limit, clear User-Agent, local cache, robots.txt and
site terms respected, `LIVE_FETCH=false` by default; no CAPTCHA bypass, no anti-bot proxies. "To check" means the terms
have not been read yet for this project: read them before the first live fetch and record the date here.

| Source | Market | Quant / qual | Access method | Terms note |
|---|---|---|---|---|
| PSX Data Portal (dps.psx.com.pk): prices, announcements | PSX | both | HTML / page AJAX with the page's own token (teammate's DpsSession) | to check; teammate repo stops on refusal (their decision D7) |
| PSX financial announcements table (psx.com.pk) | PSX | quant (results) | plain GET of a static HTML table | to check |
| psxdata (Python package) | PSX | quant (OHLCV) | library calls, cached once per ticker | to check (package licence and PSX terms) |
| Company filings / annual reports (PDF links from PSX) | PSX | qual | PDF download, cached, pymupdf text | to check |
| State Bank of Pakistan EasyData | PSX (macro) | quant | public download / API | to check |
| FRED (oil, VIX, rates) | global context | quant | free API key (`FRED_API_KEY`) | to check |
| Emerging-market index proxies (e.g. MSCI EM via free source) | global context | quant | TBD | to check |
| Business news sites (Business Recorder, Dawn, The News) | PSX | qual | RSS where offered | to check |
| Reddit (r/PakistanStockExchange etc.) | PSX | qual (social) | official API, free tier (`REDDIT_CLIENT_ID/SECRET`) | to check |
| YouTube Data API | PSX | qual (social) | free quota (`YOUTUBE_API_KEY`) | to check |
| Bluesky | PSX | qual (social) | AT Protocol with app password | to check |

Credibility defaults for qualitative sources (used by `docs/qual-quantization.md`) will be added here: exchange filings
highest, anonymous social posts lowest.
