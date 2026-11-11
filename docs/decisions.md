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

## D6. Only `fake` LLM provider until Prompt 2 (Claude, 2026-11-11)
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
