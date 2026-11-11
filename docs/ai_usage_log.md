# AI usage log

One row per task done with an AI assistant.

| Date | Prompt / task | Tool and model | What the AI did | What a human checked |
|---|---|---|---|---|
| 2026-11-11 | Prompt 1: scaffold backend, frontend, docs and reuse map | Claude Code, Claude Opus 5.5 | Read the teammate backend (`mizan/` schemas, llm, fetcher, data, retrieval, tests) and the Flutter README/docs; wrote the plan (approved by the user); installed Python 3.12; wrote backend (settings, LLM Protocol, FakeLLM, schemas with enforced rules, `/health`, 57 tests), scaffolded the Next.js frontend (warning banner + first-visit gate, health card, light/dark), and all docs | User approved the plan and the Python 3.12 install; pytest, lint, build and a live smoke test were run by Claude; user review of the commit pending |
| 2026-11-11 | Prompt 2: swappable LLM layer | Claude Code, Claude Sonnet 5.5 | Read the teammate `mizan/llm` files and tests; wrote `app/llm` (clients, retry, rate limit, cache, errors, masking, FlakyLLM, selftest), `/model/health`, the status-card row, 76 tests, and docs; ran the selftest against Groq and Gemini and fixed two client problems found that way (model-error wording, `--list-models` without a model) | Claude ran pytest, lint, build and the real selftests; user review of the commit and choice of `LLM_MODEL` pending |
| 2026-11-11 | Follow-up to Prompt 2: token budget and model fallback for free-tier LLMs | Claude Code, Claude Sonnet 5.5 | Added `budget.py` (TPM limiter, persisted daily counter), `QuotaExhausted`, `FallbackLLM`, `LLM_TPM`/`LLM_TPD`/`LLM_FALLBACK_MODELS`/`LLM_MAX_OUTPUT_TOKENS`, usage in `/model/health` and on the status card, 25 tests, docs D19-D21 | Claude ran pytest, lint and build; no real provider call was made for this change; user review pending |
