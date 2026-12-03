# FaithfulTrader

> **This is AI. It can be wrong and you can lose money. Decision support and paper trading, not financial advice.**

A web app that suggests stock portfolios for the **Pakistan Stock Exchange (PSX)**, sized to your money, with a
bull / bear / judge debate behind every pick and up to five checks of how faithful that reasoning is to the evidence
(grounding, alignment and decision consistency at L0 / L1; judge consistency and flip tests at L2; `docs/faithfulness.md`).
Returns are shown as averages with a range and a worst case, fees included. Some picks will lose. Nothing here
guarantees a profit.

**Status (2026-11-14):** backend (data, evidence, debate, faithfulness layer, portfolio, paper portfolio, outcome tracker),
frontend (every screen) and the testkit are built and tested. **No accuracy claim exists:** the testkit has not been run on a
real model or a real chat, the stored debates are three real runs made with older prompts, and fees, lot and tick are
defaults to confirm. Where things stand: the Handoff block of `docs/progress.md`; the final review: `docs/final-review.md`.

## Requirements

- Windows with PowerShell, Python **3.12** (`py -0` should list it), Node.js 22+ and npm.

## Setup (PowerShell, from the repo root)

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r backend\requirements.txt
Copy-Item backend\.env.example backend\.env      # then fill in only the keys you use; never commit it

cd frontend
npm install
Copy-Item .env.example .env.local                # NEXT_PUBLIC_API_URL=http://localhost:8000
cd ..
```

If `Activate.ps1` is blocked, allow local scripts once for your user:
`Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned`.

## Run

Two terminals, both from the repo root.

**Backend** (http://localhost:8000, API docs at http://localhost:8000/docs):

```powershell
.venv\Scripts\Activate.ps1
cd backend
uvicorn app.main:app --reload --port 8000
```

**Frontend** (http://localhost:3000):

```powershell
cd frontend
npm run dev
```

Check the backend alone: `Invoke-RestMethod http://localhost:8000/health`

## Tests and build

```powershell
.venv\Scripts\Activate.ps1
cd backend; python -m pytest; cd ..
cd frontend; npm run lint; npm run build; cd ..
```

Tests use a fake model only: no network, no keys, and they ignore `backend\.env`.

## Configuration

`backend\.env` (git-ignored; names in `backend\.env.example`):

| Name | Meaning |
|---|---|
| `LLM_PROVIDER` | `fake` (default), later `groq`, `gemini`, `openrouter`, `anthropic`, `ollama` |
| `LLM_MODEL` | model name for the provider |
| `*_API_KEY`, `REDDIT_*`, `BLUESKY_*` | free-tier keys, only for the sources you use |
| `OLLAMA_URL` | local Ollama server |
| `CONTACT_EMAIL` | optional, added to the scraper User-Agent |
| `LIVE_FETCH` | `false` (default): use only cached data; `true`: polite live fetching |

## Limits of use

PSX and Dawn gave written permission by email (as relayed by the team lead; see `docs/permissions.md`). Their wording does not mention redistribution, a public launch or a paid tier, so:
raw cached data and snapshots are **not** redistributed in this repo (only manifests are committed), the app is a **private demo** for now, and a public launch or a paid tier
must be re-confirmed in writing with PSX and Dawn first. Dawn items show "Source: Dawn".

## Docs

`CLAUDE.md` (rules for every session) · `docs/architecture.md` · `docs/faithfulness.md` ·
`docs/qual-quantization.md` · `docs/testkit.md` · `docs/data-sources.md` · `docs/reuse.md` · `docs/decisions.md` ·
`docs/permissions.md` · `docs/progress.md` · `docs/ai_usage_log.md`
