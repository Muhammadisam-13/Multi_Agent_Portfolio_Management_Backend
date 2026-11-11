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

## D6. Only `fake` LLM provider until Prompt 2 (Claude, 2026-11-11) — superseded by D14 in Prompt 2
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

## D14. Swappable LLM layer (Claude, 2026-11-11)
`get_llm(settings)` returns `fake`, `groq`, `gemini`, `openrouter` (one OpenAI-compatible httpx client), `anthropic`
(Messages API, forced tool call) or `ollama`. Switch by `LLM_PROVIDER` and `LLM_MODEL` in `backend/.env`; no model name is
hard-coded. A missing key raises `AuthError`, an empty `LLM_MODEL` or unknown provider a clear `LLMUnavailable`. Every call
returns the object plus `LLMMeta` (`complete_json_with_meta`); `complete_json` returns only the object. A wrong model name
raises `ModelNotFound` listing what the provider offers (from its models endpoint) and the server's own reason.

## D15. Model names in use (Claude chose from the live model lists; user to confirm, 2026-11-11)
Self-test passed with Groq `openai/gpt-oss-120b` (770 ms) and Gemini `gemini-3.5-flash` (3.4 s); `gemini-3.1-flash-lite`
also passed. Not usable: Gemini `gemini-2.5-flash` (listed, but Google answers 404 "no longer available to new users") and
`gemini-3.8-flash` (no answer within 60 s in the self-test nor within 120 s in a direct probe, 2026-11-11; may be a
temporary overload). Put the chosen names in `backend/.env` yourself.
Model lists change often, so the names are config, never code.

## D16. Structured output order and retries (Claude, 2026-11-11)
OpenAI-compatible providers: JSON-schema `response_format` (`strict: false`, because Pydantic schemas are not
strict-mode compatible), then JSON mode, then plain text with the schema in the prompt; a 400/422 that is not about the model
steps down one level for the life of that client. Output is validated with Pydantic; on invalid output one retry with the
validation error appended, then `InvalidOutput`. HTTP: retry only 429 and 5xx, max 3 tries, backoff 1 s then 2 s, `Retry-After`
honoured but never waited for beyond 30 s (then `RateLimited`). Timeouts and connection errors are not retried.

## D17. Rate limit and cache (Claude, 2026-11-11)
`LLM_RPM` (default 10, 0 = off) is a sliding 60 s window per provider shared by the whole process. `LLM_CACHE=true` answers
repeats from `data/cache/llm/`. The key is provider, model, system, user, schema name, temperature, plus the schema JSON
(so editing a schema is a miss). Only validated successes are written. The `/model/health` check caches successes for 30 s and
never failures, so a fix shows immediately.

## D18. Keys are masked (Claude, 2026-11-11)
Keys are `SecretStr` in settings, held privately by the client, absent from `repr` and `name`, and removed from every error
message by exact match plus key-shaped patterns (`gsk_`, `AIza`, `sk-`, `Bearer ...`). Nothing is logged.

## D19. Token budgets, per model (Claude, 2026-11-11)
Free tiers limit tokens as well as requests (Groq `openai/gpt-oss-120b`: 30 requests and 8,000 tokens per minute, 1,000
requests and 200,000 tokens per day; every model has its own quota). `LLM_TPM` (default 6000, below the 8,000 so estimates
can be a little off) is a sliding 60 s window per provider and model. Before a call the tokens are estimated as (system +
user + schema JSON characters) / 4 plus `LLM_MAX_OUTPUT_TOKENS`; after it the estimate is replaced by the provider's real
`usage`. A used-up budget waits (info log line with the wait) instead of failing. A single call bigger than the whole budget
is clamped to it, so it goes when the window is empty and never waits forever. `LLM_RPM` stays per provider (shared by the
fallback models, which is the safe side). Ollama is local and gets no token budget.

## D20. Daily counter and QuotaExhausted (Claude, 2026-11-11)
`LLM_TPD` (default 150000, below 200,000; 0 = off) is counted per provider and model in `data/cache/llm_usage.json`
(git-ignored), so a restart keeps the count. "Today" is the UTC day, a client-side approximation: providers reset on their own
clock, so treat the reset time as "about". The check runs before each model answer: when used >= `LLM_TPD`, `QuotaExhausted`
names the model, the numbers and the reset time (next 00:00 UTC). A call may overshoot by one answer; the provider's own 429
then becomes `RateLimited`, which also triggers the fallback. Requests counted are model answers asked for (a corrective
re-ask counts as one more), not HTTP retries. Calls answered from the response cache cost nothing and are not counted.

## D21. Fallback models stay inside one provider (Claude, 2026-11-11)
`LLM_FALLBACK_MODELS` (comma-separated) are tried in order on `QuotaExhausted`, `RateLimited` (after the HTTP retries) and
`ModelNotFound`; any other error is raised as before. `FallbackLLM` refuses to be built from two providers, so there is no
silent cross-provider fallback (switching provider stays a manual change of `LLM_PROVIDER`). The answering model is
`meta.model`, the failed ones are `meta.fallback_from`; each switch is a warning in the log, and the response cache keeps the
record. If every model fails, the error lists each model with its reason. `LLM_MAX_OUTPUT_TOKENS` (default 1200) is sent on
every call (`max_tokens`, Anthropic `max_tokens`, Ollama `num_predict`); a reasoning model may need more.
