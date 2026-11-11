# Progress

## Handoff

- **Status:** Prompt 1 done; next: Prompt 2 (LLM layer); keys not yet in backend/.env.
- **Current prompt:** none in progress (Prompt 1 committed as `chore: scaffold backend, frontend, docs and reuse map`).
- **Done:** backend scaffold (settings, LLM Protocol + FakeLLM, schemas with no-look-ahead / ticker-isolation
  validation, `GET /health`, CORS, 57 tests); frontend scaffold (warning banner + first-visit gate, health card,
  light/dark); docs (CLAUDE.md, architecture, faithfulness, qual-quantization skeleton, testkit, data-sources
  skeleton, reuse map, decisions D1-D13); `.claude/settings.json` deny rules.
- **Half-done:** nothing.
- **Files touched:** everything under `backend/`, `frontend/`, `docs/`, `testkit/README.md`, `CLAUDE.md`, `README.md`,
  `.gitignore`, `.claude/settings.json`, `data/*/.gitkeep`.
- **Test commands (PowerShell, repo root):**
  `.venv\Scripts\Activate.ps1; cd backend; python -m pytest; cd ..` and `cd frontend; npm run lint; npm run build; cd ..`
- **Known problems:** Starlette warns that `httpx` is deprecated for TestClient (prefers `httpx2`), see D5.
  `npm install` reports 8 moderate advisories in the generated frontend dependencies (not reviewed). No browser
  check of the first-visit dialog or dark mode yet (only build + HTML smoke test). `.claude/settings.json` deny rules
  not yet confirmed with `/permissions`.
- **Exact next step:** Prompt 2: add real providers behind `app/llm/base.LLM` (`groq`, `gemini`, `openrouter`,
  `anthropic`, `ollama`) per `docs/reuse.md` (adapt `mizan/llm/ollama.py` and `selftest.py`), extend `get_llm()`, tests
  with fake HTTP transports only; user puts keys in `backend/.env`.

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
