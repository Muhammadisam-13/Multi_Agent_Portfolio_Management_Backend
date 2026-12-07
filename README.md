# Ikhlaas (formerly Mizan) backend

Backend for **Ikhlaas** (formerly Mizan), our FYP (FAST NUCES Islamabad): portfolio decision support for the Pakistan Stock Exchange (PSX),
with a faithfulness evaluation of the AI reasoning. The code and the docs still use the name Mizan in many places. This repo holds three things:

1. **The PSX retrieval layer** (`mizan/`): collects PSX data, turns it into dated evidence items, and returns an *as-of* bundle for a
   ticker (only what was public on or before a date).
2. **A FastAPI backend** (`api/`, port 8000): exposes that data over HTTP so the Flutter app can show it, and answers questions with `POST /ask`.
3. **FaithfulTrader** (`trader/`, its own API on port 8001): the bull / bear / judge debate and the faithfulness checks, joined to the retrieval
   layer by a bridge. It has its own rules in `trader/CLAUDE.md` and its own README. How to run both APIs together: `docs/integration.md`.

The local model (Qwen3-8B on Ollama) runs on a separate GPU machine. **It has not been run for real yet**: the tests use fake models, and the mid
demo used a smaller 4B model. Current status and limits: `docs/status.md`.

---

## 1. Set up (Windows, about 10 minutes)

You need **Python 3.12** and **git**.

```powershell
git clone https://github.com/Muhammadisam-13/Multi_Agent_Portfolio_Management_Backend.git backend
cd backend
python -m venv venv
venv\Scripts\pip install -r requirements.txt
```

`psxdata` pulls in some large packages, so the install takes a few minutes and needs internet.

### Get the data (from the database)
PSX data is never committed (team rule). It lives in the private `evidence` schema of the team's Supabase Postgres (decision D23).
**Get the read-only reader URL from Isam** (privately; never commit or post it). Copy `.env.example` to `.env` in the `backend` folder and set:

```
MIZAN_EVIDENCE_SOURCE=database
MIZAN_DATABASE_URL=<the reader URL from Isam>
```

The API reads these two from `.env`; a variable set in PowerShell wins over the file. For the FaithfulTrader API put the same two lines in
`trader\backend\.env`.

There is nothing to download or unzip.

---

## 2. Run the API

From the `backend` folder:

```powershell
venv\Scripts\python.exe -m uvicorn api.main:app --host 0.0.0.0 --port 8000
```

Then open:
- **http://localhost:8000/health**: should show `"status":"ok"`, `"evidence_source":"database"` and the snapshot `demo-v3` with 976 items.
- **http://localhost:8000/docs**: every endpoint, with a "Try it out" button. This page is the contract between the backend and the app.

Add `--reload` while you are changing backend code. Stop the server with `Ctrl+C`.

### Endpoints (reference: `docs/api.md`; field-level guide: `docs/api-guide.md`)
| Method and path | What it gives |
|---|---|
| `GET /health` | backend status, version, the snapshot in use |
| `GET /tickers` | the six tickers with company names |
| `GET /tickers/{ticker}/bundle?as_of=YYYY-MM-DD` | the ticker's evidence dated on or before `as_of` |
| `GET /evidence/{id}` | one evidence item |
| `GET /tickers/{ticker}/prices?start=&end=` | daily prices (open, high, low, close, volume) |
| `GET /model/health` | whether the Ollama model server answers (503 if not, which is expected on a laptop without it) |
| `POST /model/test` | one schema-valid JSON reply from the local model (needs the model server) |
| `POST /ask` | a grounded answer to a question about a ticker and date, with claims citing evidence ids (needs the model server) |

Try: http://localhost:8000/tickers/OGDC/bundle?as_of=2026-09-08 and then the same with `as_of=2026-09-01`. The annual results
(announced 8 Sep) disappear. That is the "no look-ahead" rule, and it is the core of the demo.

Every evidence item has the same six fields: `id`, `ticker`, `source`, `type`, `date`, `text`.

---

## 3. Connecting the Flutter app

- **Base URL:** `http://localhost:8000` when the app and the backend run on the same machine. From another machine on the same network:
  `http://<backend machine's IP>:8000`, and allow inbound port 8000 in Windows Firewall on the backend machine.
  Keep the base URL in **one** config value in the app.
- **Errors:** every error comes back as `{"detail": "<one readable sentence>"}`. Show `detail` as it is.
  - 404: unknown ticker (the message lists the valid ones) or unknown evidence id
  - 422: bad input, e.g. a date not in `YYYY-MM-DD` format
  - 503: the data or the model server is not available (the message says why)
  - connection refused: the backend is not running. Show "backend not reachable".
- A ticker with no data returns **200 with an empty list**, not an error.
- A Flutter **desktop** build needs no CORS settings. A Flutter **web** build would, and a **macOS** build needs the network-client entitlement.
  The Mizan API already allows any `localhost` port; the FaithfulTrader API only allows the origins in `CORS_ORIGINS` (see `docs/integration.md`).
- The FaithfulTrader API (debate, faithfulness, portfolio) is a separate server on port 8001, not part of the endpoints above.
- Both APIs have **no authentication**. Keep them on your own machine, a firewalled LAN or Tailscale, never exposed to the internet.

### What the mid demo showed in the app (from `docs/archive/api-plan.md`)
1. Backend status from `/health`.
2. Pick a ticker (`/tickers`) and a date: list the evidence (date, type, source, id).
3. Move the date earlier: newer items disappear.
4. Unknown ticker, or backend stopped: a clear message, not a crash.
5. Model status from `/model/health`.

---

## 4. Run the tests

```powershell
venv\Scripts\python.exe -m pytest -q
```

Last recorded run (2026-12-07): 493 passed, 2 skipped (the skipped ones need a live model: `MIZAN_LIVE_OLLAMA=1`). No internet, no GPU. They use small
fake data, so they need no data and no database. The `trader/` tests run separately in `trader/backend` with its own virtual environment (last
recorded: 1,057 passed, 6 skipped); see `docs/integration.md`.

There is also a terminal walkthrough of the retrieval layer: `powershell -ExecutionPolicy Bypass -File scripts\demo.ps1 -Pause`
(see `docs/archive/demo-script.md`).

---

## 5. If something goes wrong

| Symptom | Cause and fix |
|---|---|
| `/health` says `"evidence_source":"files"` or `"degraded"` | the database was not read: check the two lines in `.env` (and that no PowerShell variable overrides them); `snapshot_error` or the server log says why |
| `failed to resolve host db.<ref>.supabase.co` | that is the IPv6-only direct URL; use the Session pooler URL (port 5432) |
| `/tickers/{ticker}/prices` gives 503 | the database cannot be reached, or has no prices for that ticker; the message says which |
| `/model/health` gives 503 | normal unless the Ollama server is running and reachable (`MIZAN_OLLAMA_URL`, default `http://localhost:11434`) |
| `ModuleNotFoundError: No module named 'api'` or `'mizan'` | run commands from the `backend` folder, using `venv\Scripts\python.exe` |
| port 8000 already in use | another server is running; stop it or use another free port such as 8002 (8001 is the FaithfulTrader API) and change the app's base URL |
| the app on another machine cannot connect | start with `--host 0.0.0.0`, check the IP, allow port 8000 in Windows Firewall |
| `scripts\demo.ps1` is blocked | run it with `powershell -ExecutionPolicy Bypass -File scripts\demo.ps1` |

Optional settings (environment variables): `MIZAN_EVIDENCE_SOURCE` (default `files`), `MIZAN_DATABASE_URL`, `MIZAN_SNAPSHOT` (default `demo-v3`), `MIZAN_OLLAMA_URL`, `MIZAN_OLLAMA_MODEL` (default
`qwen3:8b`). The API **never fetches from PSX** while answering a request; it only reads the database or local data.

---

## 6. What is in the repo

```
api/        FastAPI app (no business logic, it calls mizan/)
mizan/      the core: schemas.py (EvidenceItem, EvidenceBundle), fetcher/ (PSX fetchers), data/ (prices, PDFs, snapshots),
            retrieval/ (as-of bundles, search, the snapshot store), llm/ (model interface, Ollama client)
tests/      all tests (fixtures are hand-made fake data, never real PSX data)
trader/     FaithfulTrader: debate, faithfulness layer, portfolio, testkit, Next.js UI (its own CLAUDE.md and README)
scripts/    demo.ps1, the terminal demo
docs/       plans, decisions, status (see below)
data/       local only: snapshots and caches (git-ignored except snapshot manifests)
```

### The data, in one paragraph
Six tickers (OGDC, LUCK, HBL, FFC, HUBC, SYS), 2026-04-13 to 2026-10-12, 976 items: daily prices, PSX financial results, company
announcements with their PDF text, and passages from annual / quarterly reports and investor presentations. It is a one-time pull: nothing
refreshes automatically (decision D16). Decision D23 (2026-12-01) is to move to one central Postgres store run by Isam, with a refresh schedule he
controls; the store is built (snapshot items and daily prices), a refresh schedule is not. Not included yet: macro data (SBP, after the mid) and text for the 45 announcements that are scanned images
(no OCR, by decision).

### Read next
- `docs/api-guide.md`: the endpoints and responses in detail (for the app)
- `docs/status.md`: what is done, what is not, known limits (start here)
- `docs/api.md`: the Mizan API reference; `docs/integration.md`: running Mizan and FaithfulTrader together
- `docs/decisions.md`: why things are the way they are (D1-D23)
- `docs/rag-plan.md`: the RAG plan (written before D19 and D23, parts under review)
- `docs/sources-and-compliance.md`: where the data comes from and the PSX Terms of Use note
- `docs/archive/`: plans and material from before the FYP-1 Mid (demo script, mid plans, presentation, report source)

## Team rules (short)
- Work on a feature branch; do not commit directly to `main`. Merge when the team agrees.
- Never commit anything under `data\` except snapshot `manifest.json` files.
- Be honest in docs and logs about what is done.
- Commit messages carry no AI co-author trailer (D14); AI use is disclosed in `docs/ai_usage_log.md`.
- The app is a private demo: PSX data stays out of git and the APIs are never exposed publicly (D21, `trader/docs/permissions.md`).
