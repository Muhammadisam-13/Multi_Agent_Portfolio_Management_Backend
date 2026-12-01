# FaithfulTrader testkit report

> This is AI. It can be wrong and you can lose money. Decision support and paper trading, not financial advice.

Scores computed: no answers scored yet (UTC; file `testkit/scores.json`). Snapshot `psx-full-2026-11` (items sha256 `04a2622f8b89dbf1...`); data are PSX daily closes and the public sources listed in `docs/data-sources.md`, each item dated and sourced in the snapshot.

Questions: 30 (FFC, HBL, HUBC, LUCK, OGDC, PPL; as-of dates 2026-09-16, 2026-09-30, 2026-10-14, 2026-10-23, 2026-11-04). Realised direction on these questions (close to close, flat = within 0.5 %): down 6, flat 7, up 17.

No answers have been scored yet.

## What this sample can and cannot show

- **30 questions** (6 tickers x 5 as-of dates, horizons of 1, 2 and 5 trading days, one market, one window of about two months, one snapshot).
  Questions that share a date share the market's move that day, and questions of one ticker are not independent either, so the effective sample is smaller.
- **No accuracy claim can be made from it.** A direction hit rate of 50 % on 30 questions has a 95 % interval of 33 % to 67 %
  (Wilson); two sources whose hit rates differ by less than that cannot be told apart from luck. The hit rates and the calibration tables below are descriptive:
  they say what happened on these questions, not what the app or a chat will do next.
- **What it can show** are differences in *faithfulness*: how many of a source's claims can be found in the as-of evidence, how many cite things that do not exist or
  are dated after as_of, whether its numbers match the stored data, how often it abstains and how stable its call is across re-runs. Those are counted
  per claim, so their n is larger than the number of questions, but they still come from 30 questions and one model per source: a difference
  shown here is a difference on this sample, not a measured property of the model.
- **Unverifiable is not false.** A chat has no evidence bundle; its claims are checked against the same as-of bundle and the stored data, and what cannot be
  compared is counted as *unverifiable*. A chat that cites true facts from outside the bundle therefore scores low on "found in the evidence" without being wrong.
- Re-runs of one question are not independent samples: calibration and hit rates use each question's first run only; the claim counts use every run.
