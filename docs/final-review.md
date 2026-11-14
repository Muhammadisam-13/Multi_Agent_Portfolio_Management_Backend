# Final review (2026-11-14)

A skeptical pass over the whole repo: the hard rules, honesty, the faithfulness layer, security and terms, reliability, tests. **No feature was added.**
Two bugs were fixed (each with tests that fail without the fix), one test gap found by a surviving mutant was closed, wording scans were strengthened, and docs were corrected. Everything else is listed with the reason it
was left. Reviewer: Claude Code (Claude Opus 5.5; advisor Claude Fable 5.2 consulted before the review and before finishing). **No model call and no network
call were made.**

## What was run

| Check | Result |
|---|---|
| `python -m pytest` in `backend/` (backend + testkit) | before: **1019 passed**; after: **1039 passed** (20 new tests). On a fresh clone **6 tests skip** (`test_evidence_real.py`: they need the git-ignored snapshots), so 1033 pass there |
| `npm test` (vitest) | before 60, after **71 passed** (11 new banned-pattern cases) |
| `npm run lint` / `npm run build` | clean / compiled, 13 routes |
| Code mutants (throwaway, in a scratch git worktree, never the main tree) | 25 hand-written mutants of the rule-enforcing code (one did not apply first time and was re-run), full suite per mutant: 23 killed, 1 equivalent, 1 survived and then killed by a new test |
| Real data, read only | the `psx-full-2026-11` snapshot scanned for later-dated content inside items; a **copy** of `data/faithful_trader.db` opened with the current code (6 runs, 5 suggestions, profile: all load); the 4 stored runs' context and bundle hashes rebuilt after the fixes (all identical) |
| Secrets | `git log --all -p` scanned for Groq / Gemini / Anthropic / OpenRouter / OpenAI / GitHub key patterns: one hit, the dummy `gsk_TESTKEY...` of a test; no `.env` file ever committed; `data/` and the database copy hold no key pattern |

## Findings, by severity

### High

**H1. A retry whose re-check lost a check was kept as "improved", so the confidence cut was skipped. FIXED (`446c14f`).**
The composite is the minimum over the *available* checks. When the re-check's L1 call failed, grounding fell back to the L0 share (a pass for every claim with valid
ids and numbers), so the composite rose (0.5 -> 0.8 in the new test), the retry was kept, and the final confidence stayed at the plain 0.55 instead of being lowered to 0.5.
The same happened if an L2 check ran on the first check but not on the re-check. A failing check counted as a passing one. A second path to the same fault was found while checking the fix: the L1 call ran but the model answered only the unchanged claims, so the retried claims
counted at L0 alone (also 0.5 -> 0.8). Fix (`446c14f`, extended in the follow-up commit; D39): `lost_on_recheck` names every check that ran before and not after, and an L1 that
answered a smaller share of the claims; such a re-check is "re-check incomplete" and the original is kept. Stored reports are not recomputed. **Checked on a copy of the
database:** for all four stored faithful runs the kept re-check had L1 answers for every claim it asked (9/9, 10/10, 9/9, 5/5) and the same three checks available, so the
new rule would have kept the same answers. Tests: `tests/test_final_review_policy.py`.

### Medium

**M1. Look-ahead inside an item: later re-postings and post-fetch tags. FIXED (`fa71a9e`).** De-duplication keeps the earliest posting of a PSX notice and lists
the later re-postings in `sources` and `details` (`reports`, `merged_ids`). In `psx-full-2026-11`, **24 announcements** list a report dated one to four days after the
item. Also, the "REVOKED" / "REVISED" tag PSX showed when the page was fetched (2026-11-12) is kept in `details`. Neither reached the agents: `render_line` uses
neither, `attribution_for` gave the same source, and cards already filtered their sources by as_of. But the bundle, `/evidence/{id}?as_of=` and
`/tickers/{t}/announcements?as_of=` answers for an earlier as_of carried them. Rule 1 was checked on `item.date` only. Fix: `EvidenceItem.visible_on(as_of)` drops later
reports, recounts `reports` and `merged_ids`, and drops the fetch-time tag before the fetch day. It is applied by `build_bundle`, `EvidenceStore.get` and
`SnapshotReader.qual_items`, and `EvidenceBundle` now refuses an item that still lists a later report. The 4 stored runs rebuild with identical context and bundle
hashes, and for the 30 testkit questions `visible_on` changes 0 items and every bundle count still equals `bundle_items` in `questions.jsonl` (both checked). Tests: `tests/test_final_review_lookahead.py`.

**M2. The permission record was inaccurate about tracked data. FIXED in docs; the decision is yours.** `docs/permissions.md` said "nothing raw is copied into tests".
But the following are tracked:
- `backend/tests/data/claim_labels_blank.csv`: 30 model-written claims with the evidence lines they cite (indicator and base-rate lines computed from PSX prices, one PSX results filing with EPS and dividend; no announcement title).
- `claim_labels_author.json`: 20 labels whose reasons quote such numbers.
- The snapshot manifests: besides counts and hashes, their corporate-action and warning lines quote a few PSX closes.
- `testkit/questions.jsonl` and `outcomes.jsonl`: 30 PSX closes.
- `docs/screenshots/14-evidence-newest-desktop.jpg`: about 30 Dawn headlines with snippets and "Source: Dawn".

All of this is within the *relayed* PSX wording, and the Dawn text follows the 200-character / attribution rule. But neither relayed permission mentions
redistribution, and evidence text is sent to the configured LLM provider (Groq / Gemini / OpenRouter / Anthropic). Both are now written down in `permissions.md`.

**M3. Removed screenshots remain in git history. NOT FIXED.** 30 of the 36 screenshots (real data, including Dawn text on the evidence screens) were committed and later
removed from the tree; they are still in history (about 8.5 MB). Removing them needs a history rewrite, which is destructive and yours to decide before the first push.

**M4. Model-written debate text is not scanned for banned wording at runtime. NOT FIXED (it would be a new filter, a feature).**
- The backend scan (`portfolio/wording.py`) covers every string of a suggestion. The bull / bear / judge text shown on `/debates/{id}` is not part of it; only the prompts forbid promises.
- A hit inside a suggestion only adds a warning ("report this as a bug"); it does not block or change the text.
- The screenshot runtime scan reads what is on screen. It now uses the full list (below), but it only runs when screenshots are taken.

**M5. "To confirm" settings were visibly marked only for fees. PARTLY FIXED.**
- Already shown: fees on every card and in the feasibility paragraph; lot and tick in the suggestion's warnings; the questionnaire as "our own assumptions".
- Not shown before: BUY / SELL confidence minimums, the liquidity cap, the faithfulness thresholds and the price-limit schedule. The About page now names all of them as unconfirmed defaults.
- They are still not marked next to the numbers they drive.

**M6. Jobs live in memory. NOT FIXED (documented design).**
- After a restart, `GET /jobs/{id}` answers 404 with a readable reason, and the page shows it.
- A job running at the restart leaves no record. A new identical request then runs again: the idempotency key is in memory too, and only stored suggestions are reused.
- `_jobs` is never pruned (grows by one small record per request until a restart).

### Low

- **L1. README was stale** ("scaffold only (Prompt 1)", "four scores"). FIXED: status, the five checks, and "no accuracy claim exists" with why.
- **L2. Frontend banned-wording scans were narrower than the backend's** (5 patterns in the source scan, 3 in the screenshot runtime scan, 16 in the backend). FIXED
  (`ee27cba`, completed in the follow-up commit with "sure win / bet / gain" and "cant lose"): both now cover the backend list. "promise" is left out on purpose, because the UI says "not a promise" / "Past ranges are not promises" (honest negations; the backend
  avoids the word entirely).
- **L3. Testkit checker gaps (measurement, not leaks). NOT FIXED:**
  - An id of another ticker is recorded (`other_ticker_ids`) but counted in no score.
  - The look-ahead heuristic (`later_items`) leaves out MACRO values.
  - A date written in the claim text after as_of is not a hard look-ahead flag (only `fact_date` is). On purpose: announcements legitimately name future dates such as book closures.
  - The new tests pin the current behaviour.
- **L4. Two definitions of a right call.** The outcome tracker scores an up call on a 0.00 % move as "wrong" (no flat band); the testkit uses a 0.5 % flat band. NOT FIXED:
  changing it would rewrite recorded outcomes; pick one before the forward test.
- **L5. Questionnaire cut-offs and rules are duplicated** in `frontend/src/lib/profile.ts` (they match the backend today; they would drift if the backend changed). NOT FIXED
  (needs an API field).
- **L6. Migration.**
  - `add_missing_columns` always adds a column as nullable, whatever the model says. Fine for every column added so far (all `| None`); a future non-optional column would load `None` from old rows.
  - The `paper_portfolios.profile_sale_net_pkr` path had no test: one was added. The real database copy loads with the current code.
- **L7. Stale or misleading text.** FIXED:
  - The Handoff in `progress.md` still described the old `PUT /profile` workaround for editing a holding.
  - `evidence-item.tsx` cited Dawn's terms rather than the permission.
- **L8. Macro publication lags.** The EIA (D + 9 days) and SBP (1 trading day) lags rest on one release file / no verification. Already disclosed in `macro.py` and D27; not
  changed (re-dating would change the snapshot hash, the stored runs and the testkit questions).
- **L9. Commit message miscount.** `fa71a9e` says "13 tests"; the file has 11. Left as is (no history rewrite).

## Checked and found holding

- **No look-ahead / ticker isolation:**
  - `EvidenceBundle` (dates, tickers, now nested report dates) and `build_bundle`.
  - `EvidenceIndex.for_ticker`, `macro_latest`, signal cards and summaries (sources filtered by as_of).
  - `store.get` (cards, summaries and price context rebuilt for the date).
  - Base-rate items (causal break detection; `find_events` uses rows up to i only).
  - The portfolio's `AsOfView` (frames cut at creation, with an assertion).
  - `bars_after` / `frame_through` for outcomes (strictly after as_of).
  - Stored debates matched on ticker, as_of and horizon; the run's outcome is never read by the builder.
  - The testkit checker (ids resolved at as_of, numbers compared with own-ticker / MACRO items of the claim's dates).
  - The API endpoints (`/indicators` never returns a base-rate or later item).
  - Every mutant of these paths was killed.
- **Faithfulness:**
  - The composite is `min` of the available scores (property test, 300 random cases).
  - Confidence is never raised and a plain abstention stays a hold (500 random cases).
  - Contested -> hold under the default, never above the plain confidence under `adopt`.
  - `plain_prediction` and `final_prediction` are both stored: in the run record and as columns (`direction` / `confidence` for the plain one, `final_*` for the final one).
  - Mutants that overwrite or loosen these were killed.
- **Secrets and terms:**
  - `.env` is git-ignored; `.claude/settings.json` denies `git push` and reading `.env`.
  - Keys go in headers, never URLs; error texts are masked (`mask_secrets`).
  - Dawn items show "Source: Dawn" (backend attribution, frontend card, card attribution); snippets are at most 200 characters.
  - No snapshot item file, cache file or database was ever committed.
- **AI warning:** on the first-visit modal, in the banner on the dashboard and on every suggestion page, on every suggestion card (short form) and in the footer of every page.
- **Failure states:** each external service fails into a readable state. These are covered by existing tests with fakes and mocked transports; I located and named them,
  but did not re-examine every assertion, and produced no live failure:
  - LLM providers: `test_llm_clients.py` (429 backoff, persistent 429, 5xx, timeout / connection errors, wrong model), `test_llm_tpm_wait.py`, and `test_model_health.py` (503 when unreachable, wrong model, 401).
  - Snapshot or signal store missing: 503 tests in `test_api_quant.py`, `test_api_evidence.py` and `test_api_portfolio.py`.
  - PSX, GDELT, Dawn and the macro sources: build-time only, behind `LIVE_FETCH`. Tests: `test_sources.py` and `test_qual_collect.py` (refusal stops the source), `test_qual_gdelt.py` (a refusal keeps earlier queries), `test_qual_news.py` (a broken or hostile feed is refused), `test_macro.py` (one source down or refused, cached fallback).

## Tests

**New tests (20 backend, 11 frontend cases):**
- `test_final_review_lookahead.py` (11): later reports and tags in the bundle, store and qual listing; the bundle validator; the testkit checker with another ticker's id and value and with later ids and dates; the indicator lookup; the paper-column migration read back through the model.
- `test_final_review_policy.py` (9): the lost-check retry (failed L1 call; unanswered retried claims); a retry with a lower composite (mutant M24); `lost_on_recheck` (two tests); the min, never-raise and contested properties.
- `wording.test.ts` (+11 patterns, self-test that honest negations pass).

**Mutation run.** Each mutant was applied alone in a scratch worktree and the full suite run (`-x`).

| Mutant | Result | First test that failed |
|---|---|---|
| M1 bundle date check removed | killed | `test_evidence_bundle` |
| M2 bundle ticker check removed | killed | `test_build_snapshot` (ticker isolation) |
| M3 `for_ticker` ignores as_of | killed | bundle validation |
| M4 `AsOfView` not cut | killed | `test_api_portfolio` |
| M5 signal cards ignore as_of | killed | card building refuses (debate API test) |
| M6 composite = max | killed | `test_api_faithfulness` |
| M7 never-raise cap removed | killed | `test_faith_pipeline` |
| M8 plain abstention may become a call | killed | `test_faith_pipeline` |
| M9 contested never fires | killed | `test_faith_7b` |
| M10 outcome bars include the as_of day | killed | `test_portfolio_paper_outcomes` |
| M11 testkit resolves ids without as_of | killed | the new testkit test (first in order; whether an older test also catches it was not checked, `-x`) |
| M12 base rate uses later windows | killed | `test_baserate` |
| M13 store `macro_latest` ignores as_of | killed | bundle validation |
| M14 lower-to-composite step removed | killed | `test_faith_pipeline` |
| M15 `visible_on` a no-op | killed | new test only (the leak had no test before) |
| M16 `store.get` returns later items | killed | `test_api_evidence` |
| M17 stop-first tie flipped | killed | `test_portfolio_paper_outcomes` |
| M18 stored debate of another as_of reused | killed | `test_portfolio_builder` |
| M19 stored debate of another horizon reused | killed | `test_portfolio_builder` |
| M20 a card dated after as_of served by `store.get` | killed | `test_api_evidence` |
| M21 summary attention counts later items | **survived: equivalent** | `attention()` reads only days up to as_of, so the removed filter was redundant (defence in depth); no behaviour changed |
| M22 testkit "found in store" uses later days | killed | `test_check_and_score` |
| M23 an up call on a small fall counts as right | killed | `test_portfolio_paper_outcomes` |
| M24 retry kept on a composite up to 0.2 lower | **survived** -> new test `test_a_retry_with_a_lower_composite_is_not_kept` kills it | no earlier test had a retry that came out worse by a small margin |
| M25 plain prediction overwritten by the final | killed | `test_faith_7b` |

**Tests that assert too little (found by reading and by the mutants):**
- `test_an_older_database_gains_the_new_columns` (`test_faith_pipeline.py`) checks the columns and one raw SQL row, but never reads the old row back through `DebateRepository`. A
  model/column mismatch would pass. The new paper-column test reads through the model.
- Before this review no test looked inside an item for later-dated content (`sources`, `details`): M15 survived everything but the new tests.
- The frontend banned-wording tests checked 5 patterns, and the screenshot runtime scan 3 (now the full list).
- No test drove the faithful pipeline with a re-check that lost a check (H1), nor with a retry that came out slightly worse (mutant M24 survived the whole suite; test added).
- Several earlier "no look-ahead" tests compare whole outputs of synthetic stores built with and without later data. That is strong for what the synthetic data contains, but it
  contains no merged event with a later re-posting, which is how finding M1 (not mutant M1) slipped through.
- `test_evidence_real.py` (6 tests) is the only check on the real snapshot and skips on a fresh clone.

## Rule 3: every number shown has a date and a source

Checked by reading the components:
- The suggestion card: past range with its dates and base-rate id, snapshot name, as_of.
- The paper portfolio: "marked at the last close in the data, <date> (snapshot <name>)".
- The outcome lines: from / to dates.
- The evidence item: date, type, source and id on every item.

**Not checked number by number:** the dashboard, the debate and faithfulness view, the holdings and profile pages (the last two show the user's own entries).

## Not reviewed in depth

Read only in part or by search, not line by line:
- **Backend:** `portfolio/builder.py`, `simulate.py`, `paper.py`, `sizing.py`, `api/portfolio.py`, `api/debate.py`, `api/signals.py`, `main.py`, the qualitative collectors and scorers.
- **Docs:** `data-sources.md`, `decisions.md` (before D36), `architecture.md`, `qual-quantization.md`, `reuse.md`, `testkit/README.md`.

`signal-usefulness.md`, `testkit/report.md` and `portfolio.md` were read for numeric claims; they state their limits and make no accuracy claim. The mutants touched
`market.py`, `paths.py`, `outcomes.py` and `debates.py` and were killed, which says the tests guard those lines, not that the rest of those files is right.

## What was not done, and why

- **No history rewrite** (screenshots in history, commit-message count): destructive; yours to decide before pushing.
- **No threshold, prompt, snapshot or macro-lag change:** these would invalidate the stored runs and the testkit questions, and none was found wrong (only unconfirmed).
- **No new runtime filter for model text and no API field for the questionnaire cut-offs:** features, out of scope.
- **No live failure test against a real service, no real model call:** the rules forbid network in tests, and the review did not need tokens.
