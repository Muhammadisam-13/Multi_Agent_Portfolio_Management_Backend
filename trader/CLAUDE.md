# CLAUDE.md: rules for every session in this repo

FaithfulTrader suggests PSX stock portfolios (stocks only) with bull / bear / judge debates whose reasoning is checked
for faithfulness. Decision support and paper trading, not financial advice.

**Start every session by reading this file and `docs/progress.md` (the Handoff block at its top says where we are).**

## Hard rules

1. **No look-ahead.** A bundle for `as_of` holds only items dated `<= as_of`. Enforced in code (`EvidenceBundle` in
   `backend/app/schemas.py` refuses to build otherwise) and in tests, including in the testkit.
2. **Ticker isolation.** A ticker's bundle holds only its own items plus market-level items (ticker `MACRO`).
3. **Every number shown to the user is dated and has a source.**
4. **All model calls go through `backend/app/llm`** (provider set by `LLM_PROVIDER` in `backend/.env`). Tests use
   `FakeLLM` only: no network, no keys. `tests/conftest.py` blocks non-loopback sockets and ignores `backend/.env`.
5. **Secrets only in `backend/.env`** (git-ignored). `backend/.env.example` has the names with empty values.
6. **Free tiers and free public sources only.** No paid API is called.
7. **Polite scraping:** rate limit, clear User-Agent, local cache (`data/cache/`), respect robots.txt and site terms,
   `LIVE_FETCH` switch (default false). Never bypass CAPTCHAs or use anti-bot proxies.
8. **The AI warning** ("This is AI. It can be wrong and you can lose money. Decision support and paper trading, not
   financial advice.") is shown on entry and on every suggestion. No guaranteed-profit wording anywhere. Returns are
   averages with ranges, fees included, and say that some picks will lose.
9. **Qualitative data is scored into numbers** (`docs/qual-quantization.md`) before agents use it; agents cite those
   scores (signal cards) and their evidence ids. Public information only: never seek or claim private inside information.
10. **Accuracy claims come only from testkit results**, reported as they come out, with sample size.
11. **Copied code keeps a header** naming its source repo and file, and its tests are copied too (`docs/reuse.md`).
12. **Small commits with clear messages.** Run `pytest` (and `npm run build` when the frontend changes) before each
    commit. **Never push** (the user pushes).
13. **After each task** update `docs/progress.md` (done / not done / how checked) and add a row to
    `docs/ai_usage_log.md`. Keep the **Handoff block** at the very top of `docs/progress.md` current: current prompt,
    done, half-done, files touched, test commands, known problems, exact next step, so a new session (possibly on
    another Claude account) can continue from it.
14. **Run in auto mode; never ask to bypass permissions.** `.claude/settings.json` denies `git push` and reading `.env`.
15. **Near a usage limit, or asked to stop:** finish or revert the current edit, run the tests, update the Handoff
    block and commit.

## Layout

- `backend/` Python 3.12, FastAPI, Pydantic v2, SQLModel on SQLite. `app/core` settings, `app/llm` model layer,
  `app/data/{quant,qual}` loaders, `app/evidence` store and bundles, `app/agents` debate, `app/faithfulness` scores,
  `app/portfolio` sizing, `app/eval` outcome tracker, `app/api` routers, `app/schemas.py` shared contract.
- `frontend/` Next.js 16 (App Router), TypeScript, Tailwind 4, shadcn/ui (Base UI). **Read `frontend/AGENTS.md`:
  this Next.js version differs from older training data; its docs are in `frontend/node_modules/next/dist/docs/`.**
- `testkit/` (not part of the app) compares the app with plain chat models after the fact (`docs/testkit.md`).
- `data/cache/`, `data/snapshots/` git-ignored except `.gitkeep`.
- `docs/` architecture, faithfulness, qual-quantization, testkit, data-sources, reuse, decisions, progress, AI usage log.

## Commands (PowerShell, from the repo root)

```powershell
.venv\Scripts\Activate.ps1
cd backend; python -m pytest; cd ..
cd frontend; npm run lint; npm run build; cd ..
```

## Design rules for the UI

White and near-black neutrals, one blue accent (`--primary`), green and red only for gains and losses (`--gain`,
`--loss`), Inter, generous spacing, light and dark mode. Like a standard brokerage app, easy for beginners; experience
level (beginner / intermediate / expert) changes how much the UI explains.

## Advisor feature plan
Plan for the advisor feature (starter portfolio, Q2 analysis, Q3 portfolio advisor): read trader/docs/advisor/advisor-build-plan.md first, then advisor-plan.md and advisor-plan-v2.md.
