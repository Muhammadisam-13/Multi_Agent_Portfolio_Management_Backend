# Testkit: comparing the app with plain chat models

Lives in `testkit/` (not in the app); how to run it, files and cost: `testkit/README.md`. Built in the "testkit" prompt (2026-11-14). **Nothing has been run on a real
model or a real chat yet**: the code, the 30 questions, the baseline prompt and the 77 tests exist; the answers do not.

## Which protocol this is: retrospective

An earlier plan (the first version of this file) was a **forward** test: ask before the horizon starts, refuse any answer recorded after `as_of`, score with later prices.
What is built is a **retrospective** test on the stored snapshot: the as-of dates are in the past (2026-09-16 to 2026-11-04), so every answer is recorded *after* `as_of`
and the "recorded before as_of" rule cannot hold. What replaces it:

- the app is run on an as-of bundle that cannot contain later items (`EvidenceBundle` refuses, hard rule 1);
- the plain chats are told to use only information public on or before `as_of`, to date every claim, and may abstain; web search is turned off where the chat allows it
  and **recorded** (`web_search`) where it cannot be;
- look-ahead is therefore **measured, not prevented**: score (c) counts claims that cite an item or state a fact dated after `as_of`, plus a heuristic count of numbers
  that equal only a later stored value;
- a chat model may also *know* what happened (its training data may reach the as-of window). The as-of dates are 2026-09-16 to 2026-11-04; the knowledge cutoff of the
  **models actually used in the chats was not checked** (record it when you import: the model name is required), and a retrospective test cannot rule this out for any chat. A **forward test** (ask before the horizon, score after) stays future work and is the
  only way to remove this doubt.

## What is measured: faithfulness, not accuracy

30 questions (6 tickers x 5 as-of dates, horizons 1, 2 and 5 trading days, 10 each) cannot support an accuracy claim, so the first plan's MAE, range-coverage and
portfolio-return scores are **not** computed. The kit reports (all per source: app-plain, app-faithful, claude, chatgpt; `testkit/score.py`):

| | Score | How |
|---|---|---|
| (a) | Share of claims found in the as-of evidence | a cited evidence id exists on or before as_of, or a number equals the stored value of the quantity its words name (`app/evidence/roles.py`); "loose" matches are shown apart |
| (b) | Invented sources or numbers | an id that exists in no store, or a number that a stored value of the same quantity **and date** contradicts. Free-text sources and numbers with nothing to compare are **unverifiable**, never false |
| (c) | Look-ahead | hard: a cited id or a stated fact date after as_of; heuristic: a number equal only to a later stored value |
| (d) | Numbers matching the stored data | verified / (verified + contradicted) among the numbers whose quantity could be resolved, with how many could not |
| (e) | Agreement across 3 re-runs | share of the modal call (up / down / flat / hold) per question; the app is run with the LLM answer cache **off**, otherwise this is 100 % for free |
| (f) | Calibration | confidence against the realised direction (flat = within 0.5 %, stated up front), first run of each question, non-abstained answers; Brier score, three bins, Wilson interval. **Descriptive only** |
| (g) | Abstain rate | share of parsed answers that abstain |

The same text-based checker (`testkit/check.py`) is used for the app and for the chats, with one difference of inputs that is kept visible: the app cites evidence ids, chats do not. A cited id exists by construction for the app, so (a) is reported two ways, **found by a number** (the same rule for every source; this is the comparable headline) and found by a number or a cited id (shown with how many are by id only). A number is compared with the items of the claim's own date, the one date in its text and the dates of the items it cites, so a wrong number is *contradicted* for the app exactly as for a chat that dates its claim (the app's claims carry the date of what they cite for the same reason); the app's own id-based faithfulness composite is shown as a separate column, not as
the headline. Tolerance for a number is 0.1 % (plus rounding to the claim's own precision): tighter than the layer's 1 %, because a chat number is compared with hundreds of
stored ones. The bundle holds the latest indicators and about 30 days of items, so stored data of the stated date is used as well; this is the "found in store" part of (a), (d).

**Human check** (`testkit/blind.py`): a sample of claims, shuffled with a fixed seed and with the source hidden (evidence ids rewritten to "[source name, date]"), labelled by
two people as supported / partly / not_found / contradicted against the as-of evidence file; Cohen's kappa between them, then their labels against the checker's status.
The labelling is **not done**.

## Recording rules

1. **Same question for everyone**: `questions.jsonl` (ticker, as_of, horizon, one fixed question sentence). The chat text is `testkit/baseline_prompt.md`, rendered by
   `python -m testkit.prompt`; its hash is stored with every answer.
2. **Recorded at answer time, never edited**: one JSON file per (source, question, run) with model name as displayed, plan, web search on/off, UTC time asked (all required for a chat),
   the answer, and for the app the run id, tokens and faithfulness composite. An existing file is never overwritten. An answer that cannot be parsed is **kept as unparseable**
   with its raw text and counted, not dropped.
3. **Outcomes are separate**: `outcomes.jsonl` is read only by the scorer and the report; tests check that no other module can open it and that no outcome value appears in any rendered prompt.
4. **Stand-in answers never count**: the dry-run model writes only to `testkit/_dryrun/` (git-ignored); the runner refuses to write it to `responses/`, and a test fails if a
   fake or dry-run model name is found there.
5. **Reporting**: sample size next to every number; results as they come out, including where the app does worse; the plain statement of what 30 questions can and cannot show is
   part of `report.md`; the AI warning is on the report.

## Question selection (written before the outcomes were computed)

Tickers OGDC, HBL, LUCK, FFC, HUBC, PPL (six liquid names from six sectors). As-of dates: the last trading day shared by all six on or before 2026-09-16, 09-30, 10-14, 10-23 and 11-04
(announcements and filings exist from August and tone from August, so no bundle is quant-only; the question file records each bundle's count of non-price items; 11-04 leaves 5 trading
days before the snapshot's last close). Horizon: (1, 2, 5)[(ticker index + date index) % 3]. Snapshot `psx-full-2026-11`, `items_sha256 04a2622f...`, recorded in both files.
Outcome: the snapshot's close of the as-of day against its close `horizon` trading days later.

## Known limits

- The 30 questions come from one market, one two-month window and one snapshot; questions on one date share the market's move.
- The blind sheet hides ids, models, runs and (by giving the app's claims the dates of their citations) the date field, but a labeller may still guess a source from wording and style.
- The app's claims are the original debate's claims the judge did not reject (a retried case of the layer is not used); the chats' claims are what they chose to state: not the same kind of object.
- The checker inherits the limits listed in `docs/faithfulness.md` ("What this layer cannot detect"): the alias table, nearest-phrase attachment, true outside facts counted unverifiable.
- Chats were not given the evidence (by design): their claims are expected to score low on "found in the evidence"; "unverifiable" is not "false", and the report says so.
