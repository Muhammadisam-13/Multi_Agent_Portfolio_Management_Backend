# testkit (not part of the app)

Compares the app's debate with plain chat answers from **Claude** and **ChatGPT** on the same 30 questions, using public information only, and scores
**faithfulness** (are the claims backed by the as-of evidence?), not accuracy: 30 questions cannot support an accuracy claim (`report.md` says so, with the
interval). Rules that apply here too: no look-ahead, every answer recorded with its model name and time, sample size next to every number, no claim beyond the data.
Design and protocol: `docs/testkit.md`.

## Files

| File | What |
|---|---|
| `questions.jsonl` | 30 questions: 6 tickers (OGDC, HBL, LUCK, FFC, HUBC, PPL) x 5 as-of dates, horizon 1 / 2 / 5 trading days (10 each). Inputs only. Selection rule in `make_questions.py`, written before the outcomes were computed. |
| `outcomes.jsonl` | What the market did (close to close, flat = within 0.5 %). Read **only** by `score.py` and `report.py`; no prompt, runner, import or blind-sheet module opens it (a test checks). Never paste it anywhere. |
| `baseline_prompt.md` | The exact text to paste into a plain chat (same for both chats), the rules for asking, and a table to record the model and date. |
| `app_runner.py`, `dryrun.py` | Runs the app's debate for each question (real model from `backend/.env`; a scripted stand-in for dry runs). |
| `import_responses.py` | Validates pasted chat answers into the answer schema (`schema.py`) and stores them in `responses/<source>/<question>__run<k>.json`. |
| `check.py`, `score.py` | The deterministic claim checker and the scorer (a)-(g). Output `scores.json`. |
| `blind.py` | `blind_labels.csv` (shuffled, source hidden, for two labellers), `blind_key.csv` (the key, NOT for them), `evidence/Qxx.txt` (what they judge against), agreement. |
| `report.py` | `report.md`: tables with n, and the plain statement of what 30 questions can and cannot show. |
| `tests/` | 77 tests with fixtures; no real model call, no network, no real snapshot. |

## How to run (PowerShell, repo root, venv active)

```powershell
.venv\Scripts\Activate.ps1

# 0. (done once) the questions and outcomes, from the snapshot. Re-running needs --force and would orphan recorded answers.
python -m testkit.make_questions --snapshot psx-full-2026-11

# 1. The app's answers (REAL model, uses free-tier tokens; resumable; stops cleanly when the daily budget is used up; run it again the next day).
#    Set LLM_FALLBACK_MODELS= (empty) in backend/.env first, as the Prompt 7 verification did: a silent switch to another model would mix models in one source.
#    The runner records every model that really answered, and saves nothing for a debate whose faithfulness layer was cut short (quota, skipped retry): that pair is run again.
python -m testkit.app_runner --llm configured --runs 1 --level L1     # first pass: one run of each question
python -m testkit.app_runner --llm configured --runs 3 --level L1     # then runs 2 and 3 (run 1 is skipped)
#    a free pipeline check with a scripted stand-in (writes to testkit/_dryrun, never to responses/):
python -m testkit.app_runner --llm dryrun --runs 2 --max-debates 4

# 2. The chats: for each question and each re-run, open a NEW chat, turn web search OFF if you can, paste the output of
python -m testkit.prompt Q01
#    then save the whole reply to a file and import it (model name exactly as displayed, plan, web search yes/no, UTC time asked are all required)
python -m testkit.import_responses --source claude --question Q01 --run 1 --model "<as displayed>" --plan "<free|plus|...>" --web-search no --asked-at 2026-11-14T09:30:00Z --file reply.txt
#    or many replies in one text file, each starting with a line  === Q01 run 1 ===
python -m testkit.import_responses --source chatgpt --model "..." --plan "..." --web-search no --asked-at 2026-11-14T09:30:00Z --batch chatgpt_replies.txt

# 3. Score, label, report
python -m testkit.score
python -m testkit.blind generate            # then give the two people blind_labels.csv + the evidence/ folder (NOT blind_key.csv)
python -m testkit.blind agree               # after both label columns are filled
python -m testkit.report

# tests (from backend/; also part of the normal `python -m pytest` there)
cd backend; python -m pytest ../testkit/tests; cd ..
```

## What a real run costs

Measured on this project (`docs/progress.md`, Prompt 6 and 7): one debate on Groq `openai/gpt-oss-120b` = about **21,300 to 24,200 tokens** and **130 to 193 s**; the L1
faithfulness check adds about 3,400 to 5,400 tokens (v1, measured; the v2 check is not measured, upper estimate 6,000). The free tier allows **150,000 tokens a
day** (`LLM_TPD`), so about 5 to 6 debates a day. One debate gives both app answers (plain and with the layer).

| Plan | Debates | Tokens (about) | Days on the 150,000 / day free tier | Model time |
|---|---|---|---|---|
| One run of each question, L0 | 30 | 660,000 to 730,000 | 5 | 1.1 to 1.6 hours |
| One run, L1 | 30 | about 840,000 | 6 | 1.2 to 1.8 hours |
| Three runs (needed for the agreement column), L1 | 90 | about 2,500,000 | 17 | 3.3 to 5.4 hours |

Model times with L1 are estimates (the L1 call's seconds were not measured). Chats: 30 questions x 3 runs x 2 chats = **180 pastes** by hand (new chat each time), a few minutes each; whether a free chat tier allows that many messages a day is
not known here. A cheaper first pass: runs 1 only (60 pastes, 30 debates). The agreement column (e) then reads "n/a" until a second run exists.
No chat answer is in the repository: nothing was run on a real model or a real chat while building this (0 tokens).
