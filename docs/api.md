# API reference (endpoints that exist on `main`, checked against `api/main.py` on 2026-10-20 and again on 2026-12-03: the eight routes match)

This is the Mizan API (port 8000). The FaithfulTrader API (debate, faithfulness, portfolio) is separate, on port 8001: see `docs/integration.md`.
Field-level guide for the Flutter side: `docs/api-guide.md` (kept in place).

FastAPI app in `api/` (no business logic; it calls `mizan/`). The live contract is `/docs` and `/openapi.json` on a running server.
Field-by-field guide for the Flutter side: `docs/api-guide.md`. Original mid plan: `docs/archive/api-plan.md`. Decisions: D10, D11, D13.

## Run
`venv\Scripts\python.exe -m uvicorn api.main:app --host 0.0.0.0 --port 8000` (add `--reload` while developing). Settings are
environment variables, listed in `api/config.py` (snapshot `demo-v3` by default).
Shared set-up (D21, not set up yet): the API runs on the GPU box and teammates use `http://<box LAN or Tailscale address>:8000`.
The API has no authentication: keep it on the LAN or Tailscale, never exposed to the internet.

## Endpoints
| # | Method and path | Returns | Errors |
|---|---|---|---|
| 1 | `GET /health` | status (`ok` / `degraded`), app version, live-fetching flag, snapshot summary, `evidence_source` (`database` or `files`) | none |
| 2 | `GET /tickers` | configured tickers, company names, item count in the snapshot | 503 ticker list unreadable |
| 3 | `GET /tickers/{ticker}/bundle?as_of=` | `EvidenceBundle`: items dated on or before `as_of` (default: newest snapshot date) | 404 unknown ticker; 422 bad date; 503 snapshot not usable |
| 4 | `GET /evidence/{id}?as_of=` | one `EvidenceItem` (not found if dated after `as_of`) | 404; 503 snapshot not usable |
| 5 | `GET /tickers/{ticker}/prices?start=&end=&as_of=` | daily OHLCV rows from `evidence.prices` (`MIZAN_EVIDENCE_SOURCE=database`) (held in memory, `MIZAN_PRICE_CACHE_TTL_S`, default 3600) or the local price cache, oldest first (default: 90 days to the newest cached date; `as_of` caps `end`) | 404 unknown ticker; 422 bad range; 503 not available |
| 6 | `GET /model/health` | Ollama reachable, model pulled and loaded, quantization, VRAM | 503 |
| 7 | `POST /model/test` | one schema-valid JSON reply from the local model, with timings | 503 unreachable / not pulled; 502 bad output after one retry |
| 8 | `POST /ask` `{ticker, as_of?, question}` | answer, claims citing evidence ids, the evidence shown, timings, token counts, context budget used | 404; 422; 503; 502 invalid or ungrounded output after one retry |

## Rules (enforced in code and tests)
- No endpoint fetches from PSX during a request; everything is served from the snapshot and local caches (D11).
- No look-ahead and ticker isolation apply to every endpoint, including what `POST /ask` sends to the model.
- Errors carry a `detail` message the UI can show.
- CORS: `http://localhost` and `http://127.0.0.1` on any port, plus `MIZAN_CORS_ORIGINS`; GET and POST only (Flutter desktop does not need it).

## Not yet verified
- Endpoints 7 and 8 are tested with `FakeLLM` only. The first real `/ask` run (2026-10-16, `qwen3:4b-instruct`) failed with a cut-off
  reply; the fix has not been re-run on the real model (`docs/status.md`).
