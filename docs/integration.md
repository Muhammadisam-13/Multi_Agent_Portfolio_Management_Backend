# Integrated backend: Mizan retrieval + FaithfulTrader debate and faithfulness

Written 2026-12-01 on branch `claude/project-thread-5s7d6l` (decision D19). Data-layer decision of the same day, a central Postgres run by Isam: D23 in `docs/decisions.md` (built, see `docs/evidence-schema.md`; teammates read from the database). Everything here was checked with fake models only:
**no real model, no GPU, and no real snapshot data were used.**

## What is where

| Part | Folder | Owner | What it does |
|---|---|---|---|
| Retrieval layer | `mizan/` | Isam | PSX fetchers, snapshots with manifests, as-of bundles (no look-ahead, ticker isolation), normalised BM25, context selector, `ask()` |
| Mizan API | `api/` (port 8000) | Isam, Shahzeb (`/model/test`, `/ask`) | `/health`, `/tickers`, bundles, evidence, prices, `/model/health`, `/model/test`, `POST /ask` |
| FaithfulTrader | `trader/` | Shahzeb (earlier work, brought in with its 58 commits by `git subtree add`) | bull / bear / judge debate, the faithfulness layer (grounding, flip scoring, cross-agent alignment, decision consistency; levels L0 to L2), portfolio builder, paper trading, outcome tracker, testkit, Next.js UI |
| The bridge | `trader/backend/app/bridge/mizan.py` | new | Mizan items and snapshots into FaithfulTrader's evidence store; Mizan's normalised BM25 for debate questions |

FaithfulTrader was built from this repo's code (its `docs/reuse.md` lists every file it copied, with the source commit `ac2b73f`). Its data
contract is a superset of `mizan/schemas.py`: Pydantic instead of dataclasses, a fixed `kind` instead of the free `type`, plus `market`,
`value`, `values` and optional qualitative fields. The bridge converts in both directions without changing either side's code:

- ids, tickers, sources, dates and texts are kept exactly, so an id cited in a debate is the id `GET /evidence/{id}` on the Mizan API serves;
- `type` -> `kind`: price -> price; announcement -> announcement; financial_results, report_section, presentation_section -> filing;
  fundamentals -> fundamental; news -> news; policy_rate, inflation, exchange_rate, macro -> macro (MACRO ticker). Any other type is refused
  with a readable error (add it to `TYPE_TO_KIND` on purpose);
- open, high, low, close and volume are read from Mizan's price text, and FaithfulTrader's own code computes the indicator and base-rate
  items from those closes (each item for a day uses closes up to that day only; a test cuts the snapshot and compares);
- Mizan has no signal cards, so the store gets an empty signal store; the debate works without cards;
- SBP macro items, when Mizan's loader produces them, need no extra work: their types already map to `macro`.

Both repos' hard rules still hold: FaithfulTrader's `EvidenceBundle` refuses a later-dated item or another ticker's item, and the API never
fetches live.

## Run both APIs (PowerShell, from the repo root)

One-time set-up, two virtual environments (the two apps pin different FastAPI and Pydantic versions):

```powershell
python -m venv venv;        .\venv\Scripts\Activate.ps1;  pip install -r requirements.txt;  deactivate
python -m venv trader\.venv; .\trader\.venv\Scripts\Activate.ps1; pip install -r trader\backend\requirements.txt; deactivate
```

Copy `.env.example` to `.env` and set the values (or set them in the shell). Then, in two terminals:

```powershell
# terminal 1: Mizan API, port 8000 (Flutter: --dart-define=MIZAN_API_URL=http://localhost:8000)
.\venv\Scripts\Activate.ps1
$env:MIZAN_SNAPSHOT="demo-v3"; $env:MIZAN_OLLAMA_MODEL="qwen3:8b"
# database settings: MIZAN_EVIDENCE_SOURCE=database and MIZAN_DATABASE_URL=<reader URL from Isam> in .env (root)
uvicorn api.main:app --host 0.0.0.0 --port 8000

# terminal 2: FaithfulTrader API on the same Mizan snapshot, port 8001 (Flutter: --dart-define=MIZAN_DEBATE_URL=http://localhost:8001)
.\trader\.venv\Scripts\Activate.ps1; cd trader\backend
$env:EVIDENCE_SOURCE="mizan"; $env:MIZAN_SNAPSHOT_NAME="demo-v3"; $env:DEBATE_QUESTION_RANKER="mizan_normalized"
# the same two lines go in trader\backend\.env (this API does not read the root .env)
$env:LLM_PROVIDER="ollama"; $env:LLM_MODEL="qwen3:8b"; $env:OLLAMA_URL="http://<gpu-box>:11434"; $env:LLM_TIMEOUT_S="180"
$env:CORS_ORIGINS='["http://localhost:3000","http://localhost:5000"]'   # the Flutter web app's origin (see below)
uvicorn app.main:app --host 0.0.0.0 --port 8001
```

**Switching to `demo-v5` (KSE-100, data to 2026-12-08), only by editing `.env`:** after `git pull`, set
- root `.env`: `MIZAN_SNAPSHOT=demo-v5` and `MIZAN_TICKERS_FILE=data/kse100_names.json` (the API reads both from `.env` since 2026-12-08);
- `trader\backend\.env`: `MIZAN_SNAPSHOT_NAME=demo-v5`.

Then restart both APIs from a **new** terminal, or skip the two `$env:MIZAN_SNAPSHOT...` lines above: a shell variable wins over `.env`.
Check with `/health` on both. To go back, put `demo-v3` in both files and remove the `MIZAN_TICKERS_FILE` line. The trader's debate
accepts only the 25 tickers in its `universe.json`.

The Flutter app reaches both: `flutter run -d chrome --web-port 5000 --dart-define=MIZAN_API_URL=http://localhost:8000
--dart-define=MIZAN_DEBATE_URL=http://localhost:8001` (Flutter repo, plan step 10, its D14). The Mizan API already allows any
`localhost` port; the FaithfulTrader API only allows the origins in `CORS_ORIGINS` (default: the Next.js UI on port 3000), so
without the line above the browser blocks every debate call and the app says "Backend not reachable".

With `LLM_PROVIDER=fake` the FaithfulTrader API starts and serves evidence, and `POST /debate` answers 503 saying what to set. The
snapshot `demo-v3` is read from the database (D23): get the reader URL from Isam; no data files are needed. FaithfulTrader's `/health` has no
source field; its log line `Mizan snapshot 'demo-v3' read from the database` shows it.

FaithfulTrader can still run on its own snapshots (`EVIDENCE_SOURCE=faithful`, the default, with `trader/data/snapshots/...` on Shahzeb's
PC) and its Next.js UI still works against port 8001 (`trader/frontend`, `NEXT_PUBLIC_API_URL=http://localhost:8001`).

## Model backends: Local, Claude, Codex (2026-12-05, trader D41)

Every debate can run on one of three backends; the Flutter app's menu switch sends the choice with each debate (`backend` in `POST /debate`).
Set them up in `trader/backend/.env` (names in `.env.example`); with nothing set, the old `LLM_PROVIDER` / `LLM_MODEL` are used as before.

```powershell
# Local (Ollama): as today
$env:LOCAL_LLM_PROVIDER="ollama"; $env:LOCAL_LLM_MODEL="qwen3:8b"
# Claude through your Claude Pro login: install Claude Code (npm i -g @anthropic-ai/claude-code), run `claude` once and /login
$env:CLAUDE_LLM_PROVIDER="claude_cli"; $env:CLAUDE_LLM_MODEL="sonnet"
# Codex through your ChatGPT plan: install the Codex CLI (npm i -g @openai/codex), run `codex login`
$env:CODEX_LLM_PROVIDER="codex_cli"; $env:CODEX_LLM_MODEL=""      # empty = the CLI's default model
$env:CLI_TIMEOUT_S="300"
# optional default for requests without `backend`: local | claude | codex
$env:LLM_BACKEND="local"
```

Sign in as the same Windows user that runs uvicorn. If uvicorn cannot find the CLI, set `CLAUDE_CLI_PATH` / `CODEX_CLI_PATH` to the full path
(`where.exe claude`, often `...\AppData\Roaming\npm\claude.cmd`). Check: `GET http://localhost:8001/model/backends`.

Short end-to-end test with your logins (one debate per backend, L1, about 4 model calls each):

```powershell
foreach ($b in "claude","codex") {
  Invoke-RestMethod -Method Post http://localhost:8001/debate -ContentType application/json `
    -Body (@{ticker="OGDC"; horizon_days=2; level="L1"; backend=$b} | ConvertTo-Json) |
    ForEach-Object { "$b -> $($_.run.provider) $($_.run.model): $($_.run.final_prediction.direction), composite $($_.run.faithfulness.composite)" }
}
```

A login problem comes back as a 503 that says how to sign in; a plan's usage limit as a 503 "hit a usage or rate limit".

## Two search bars: market data and analysis (2026-12-05, trader D42)

`POST /route {"text"}` says whether a question is a data lookup or an analysis (rules, no model call). `POST /lookup {"text", "ticker"?, "as_of"?,
"window_days"?, "backend"?, "use_model"?, "force"?}` answers a data question from the snapshot: dated prices and items with their evidence ids, a
summary written by code, and (if the backend is set up) one short model answer whose cited ids are checked, with the model's own background
knowledge returned apart as `general_knowledge`. An analysis question sent to `/lookup` comes back as `redirect: "analysis"` with nothing looked up
and no model called; `force: true` answers it from the data anyway. The Flutter app's Market data bar calls `/lookup`; its Analysis bar calls
`/route` and then `/debate`.

```powershell
Invoke-RestMethod -Method Post http://localhost:8001/lookup -ContentType application/json `
  -Body (@{text="OGDC closing price last 5 days"; backend="codex"} | ConvertTo-Json) | ConvertTo-Json -Depth 6
```

## Tests (no network, no GPU)

```powershell
.\venv\Scripts\Activate.ps1; python -m pytest; deactivate                                # Mizan: 493 passed, 2 skipped (live-model tests)
.\trader\.venv\Scripts\Activate.ps1; cd trader\backend; python -m pytest; cd ..\..          # FaithfulTrader + bridge: 1057 passed, 6 skipped
```

The six skipped FaithfulTrader tests need its real snapshots, which are git-ignored. New tests: `trader/backend/tests/test_bridge_mizan.py`
(17: conversion, every type, look-ahead, isolation, MACRO, stable ids, derived items use earlier closes only, tampered snapshot refused,
Mizan BM25 ranking, a debate and the L0 faithfulness layer on a Mizan snapshot) and `test_integration_smoke.py` (5: both apps start on one
Mizan snapshot with fake models; `/health` on both, Mizan `POST /ask`, a bundle, `POST /debate` with the faithfulness layer and
`GET /debate/{id}/faithfulness`, and a readable 503 for a missing snapshot). Both apps were also started once with uvicorn on a synthetic
snapshot (2026-12-01): `/health` on both and a FaithfulTrader bundle answered; `/debate` and `/ask` answered with their readable "set the model" and
"Ollama not reachable" errors, as expected without a model.

## Checked in a browser (2026-12-01, fake model, synthetic snapshot)

The Flutter web build (`flutter build web --release` with both URLs) was opened in headless Chromium against both APIs
started with uvicorn on a synthetic Mizan snapshot, the FaithfulTrader API with a scripted fake model and `CORS_ORIGINS`
including `http://localhost:5000`. The Agents page showed the Mizan API as reachable with its ticker list, and a debate for
OGDC as of 2026-10-09 went through the browser to `POST /debate` and back: AI warning, plain prediction (down) and final
prediction (hold), the four faithfulness checks (flip "not run at L1"), the issues, both sides' claims with evidence ids and
verdicts, the judge and the run details all rendered. The fake model ran out of scripted replies for the judge retry, and the
page showed that failure as text. Recorded replies for the Flutter tests come from `trader/backend/tests/record_flutter_samples.py`.

## Not done or not verified

- **CORS default.** FaithfulTrader's default `CORS_ORIGINS` is the Next.js UI only; the Flutter web origin must be added (above).
- **No real model run.** The debate on Qwen3-8B through Ollama, its token counts, timing and whether the prompts fit its context are unknown.
  FaithfulTrader's debate prompts were sized for Groq's `gpt-oss-120b`; measure on the lab GPU before the demo.
- **No real data.** All tests use synthetic snapshots; `demo-v3` and FaithfulTrader's `psx-full-2026-11` are only on team laptops.
- **Duplicated code stays.** FaithfulTrader keeps its own copies of the fetcher, Ollama client and BM25 (copied from `mizan/` in November).
  Merging them into one is planned after the demo; nothing was deleted.
- **Two APIs, two ports.** Mounting FaithfulTrader's routers inside `api/main.py` was not done: the two apps pin different FastAPI and
  Pydantic versions, so one process would mean upgrading Mizan's pins first.
