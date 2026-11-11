# Progress

## Handoff

- **Status:** Prompt 2 done plus its follow-up (token budget and model fallback); next: Prompt 3. Keys for Groq and Gemini are
  in `backend/.env` and work.
- **Current prompt:** none in progress (follow-up committed as `feat: token budget and model fallback for free-tier LLMs`).
- **Done:** `app/llm`: `base.py` (Protocol + `LLMMeta`/`LLMResult`/`ProviderHealth`; `LLMMeta.fallback_from`), `errors.py`
  (6 typed errors incl. `QuotaExhausted`, key masking), `core.py` (rate limiter, 429/5xx backoff, corrective retry, budgeted
  call), `budget.py` (`TokenLimiter`, `UsageStore`), `fallback.py` (`FallbackLLM`), `openai_compat.py` (Groq, Gemini,
  OpenRouter), `anthropic_client.py`, `ollama.py` (copied + adapted), `cache.py`, `testing.py` (`FlakyLLM`), `selftest.py`,
  `get_llm()` factory; `GET /model/health` with today's usage and limits; frontend status card shows them; settings
  `LLM_TIMEOUT_S`, `LLM_RPM`, `LLM_TPM`, `LLM_TPD`, `LLM_FALLBACK_MODELS`, `LLM_MAX_OUTPUT_TOKENS`, `LLM_CACHE`,
  `LLM_TEMPERATURE`; docs (D14-D21, reuse, architecture).
- **Half-done:** nothing. Not exercised against a real provider: OpenRouter, Anthropic, Ollama, and the new budget and fallback
  code (mocked-transport tests only; no real call was made for the follow-up).
- **Files touched (follow-up):** `backend/app/llm/{budget,fallback,core,errors,base,cache,openai_compat,anthropic_client,ollama,__init__}.py`,
  `backend/app/api/model.py`, `backend/app/core/config.py`, `backend/.env.example`, `backend/tests/test_llm_budget.py` (new),
  `test_config.py` and `test_model_health.py` (one assertion each adjusted), `frontend/src/lib/api.ts`,
  `frontend/src/components/health-card.tsx`, `docs/*`.
- **Test commands (PowerShell, repo root):**
  `.venv\Scripts\Activate.ps1; cd backend; python -m pytest; cd ..` and `cd frontend; npm run lint; npm run build; cd ..`.
  Real-provider check (by hand, uses the network): `cd backend; python -m app.llm.selftest` (and `--list-models`).
- **Known problems:** set `LLM_MODEL` in `backend/.env` before switching off `fake` (suggested: Groq `openai/gpt-oss-120b`,
  Gemini `gemini-3.5-flash`; see D15). Gemini `gemini-2.5-flash` is refused for new users and `gemini-3.8-flash` timed out.
  Default `LLM_RPM=10` is conservative; raise it per your free tier. `LLM_MAX_OUTPUT_TOKENS=1200` may cut off reasoning models
  (the corrective retry then runs; raise it if `InvalidOutput` mentions the token limit). The daily reset is the UTC day, an
  approximation of each provider's own clock (D20). When `/model/health` answers 503 the status card shows only the message,
  not the usage. Starlette `httpx` deprecation warning (D5) and the 8 moderate npm advisories remain. No browser check of
  the status card yet (lint + build only).
- **Exact next step:** Prompt 3 (per the provisional list in `docs/reuse.md`: quant data loaders, polite fetcher with
  `LIVE_FETCH` off by default). Read this block, `CLAUDE.md`, `docs/reuse.md` and `docs/data-sources.md` first.

---

## Prompt log

### Prompt 1: scaffold backend, frontend, docs and reuse map (2026-11-11)

**Done**
- Python 3.12.10 installed (winget) and `.venv` created; `backend/requirements.txt` pinned to resolved versions.
- `backend/app/core/config.py` (pydantic-settings, absolute `backend/.env` path, faithfulness thresholds),
  `app/llm/base.py` (Protocol `complete_json` + `name`, errors), `app/llm/fake.py` (scripted FakeLLM),
  `app/llm/__init__.py` (`get_llm`), `app/schemas.py` (EvidenceItem, EvidenceBundle, Prediction), `app/api/health.py`,
  `app/main.py` (CORS for localhost:3000), package stubs with docstrings.
- Tests: `test_health.py`, `test_fake_llm.py`, `test_schemas.py`, `test_config.py`; `conftest.py` blocks network and
  ignores `.env`.
- Frontend: Next.js 16 + Tailwind 4 + shadcn (Base UI) + next-themes; Inter; blue accent; `--gain` / `--loss`
  tokens; `src/lib/api.ts` (`NEXT_PUBLIC_API_URL`), `src/components/ai-warning.tsx`, `health-card.tsx`, `theme.tsx`.
- Docs listed in the Handoff block; `.gitignore`; `backend/.env.example`; `frontend/.env.example`.

**Not done**
- No browser (visual) check; no frontend unit tests (only lint + build).
- `/permissions` check of the deny rules is for the user.
- Nothing copied from the teammate repo yet (by design; see `docs/reuse.md`).

**How checked**
- `python -m pytest` in `backend/`: 57 passed, 1 warning (D5).
- `npm run lint`: no problems. `npm run build`: compiled, TypeScript passed, `/` prerendered.
- Smoke test: started uvicorn and `npm run start`; `GET /health` returned
  `{"status":"ok","version":"0.1.0","llm_provider":"fake","live_fetch":false}`; the page returned HTTP 200 and contained
  the warning text; `/health` with `Origin: http://localhost:3000` returned `access-control-allow-origin` for it.

### Prompt 2: swappable LLM layer (2026-11-11)

**Done**
- One `LLM` interface for `fake`, `groq`, `gemini`, `openrouter`, `anthropic`, `ollama`; every call can return metadata
  (`complete_json_with_meta`). Structured output with fallbacks, one corrective retry, retry on 429/5xx with backoff and
  `Retry-After`, per-provider rate limiter, disk cache (successes only), typed readable errors, key masking, `FlakyLLM`,
  self-test CLI, `GET /model/health` (503 when unreachable) and a row on the frontend status card.
- Copied (with header and tests): `ollama.py`, `selftest.py` from the teammate repo (see `docs/reuse.md`).

**Not done**
- OpenRouter, Anthropic and Ollama were not called for real (no keys / no server here); covered by mocked-transport tests.
- `ask.py` not copied (by instruction; planned for the debate prompt).
- No browser check of the status card.

**How checked**
- `python -m pytest` in `backend/`: 132 passed (57 earlier minus 1 removed obsolete test, plus 76 new), 1 warning (D5).
- `npm run lint`: clean. `npm run build`: compiled.
- `python -m app.llm.selftest` run for real: Groq `openai/gpt-oss-120b` ok (769.8 ms, 248 prompt / 101 completion tokens,
  1 attempt); Gemini `gemini-3.5-flash` ok (3384 ms, 56 / 16 tokens); also `gemini-3.1-flash-lite` ok (3591 ms). A wrong Groq
  model name produced the readable `ModelNotFound` message with the provider's model list. `gemini-2.5-flash` produced a
  `ModelNotFound` that quotes Google's own "no longer available to new users" text (client fixed to show it).

### Follow-up to Prompt 2: token budget and model fallback (2026-11-11)

**Done**
- `LLM_TPM` token-per-minute limiter (estimate before, real usage after, waits with a log line); `LLM_TPD` daily counter per
  provider and model in `data/cache/llm_usage.json` with a readable `QuotaExhausted`; `LLM_FALLBACK_MODELS` same-provider
  fallback with `meta.model` and `meta.fallback_from`; `LLM_MAX_OUTPUT_TOKENS` on every call; `/model/health` `usage` block and
  status-card rows; docs D19-D21.

**Not done**
- No real provider call for the new code; no browser check of the card; a 503 from `/model/health` carries usage in the JSON
  but the card does not show it.
- Requests per minute are still shared per provider, not per model.

**How checked**
- `python -m pytest` in `backend/`: 157 passed (132 earlier + 25 new), 1 warning (D5). Two earlier tests had one assertion
  adjusted: the `.env.example` safe-defaults list (3 new names) and the `/model/health` key set (new `usage`).
- `npm run lint`: clean. `npm run build`: compiled.
