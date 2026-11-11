# Testkit: comparing the app with plain chat models

Done **after the app is built**, in `testkit/`, not in the app.

## Protocol

1. **Same question for everyone.** For a case (holdings, capital in PKR, horizon, constraints, as_of), the app's
   suggestion and plain chat models (Claude, ChatGPT; free tiers or the user's own chat accounts) get the same
   holdings, money and horizon. The chat prompt template is fixed and stored with the results.
2. **Recorded at answer time.** Each answer is stored as `Prediction` records (`app.schemas.Prediction`) per ticker plus
   the portfolio actions, with the UTC time, model name / version, and the exact prompt. Answers are never edited
   afterwards. A chat answer that cannot be parsed into a Prediction is recorded as unparseable, not dropped.
3. **No look-ahead.** Cases are asked before the horizon starts; the scoring script refuses any answer recorded after
   `as_of`, and uses only prices dated after `as_of` for outcomes.
4. **After the horizon,** a script fetches the actual closes and scores every source:
   - **MAE of % move:** mean |predicted expected_move_pct − actual move %| per ticker;
   - **direction hit rate:** share with the right direction (flat = |move| < a stated band), abstentions counted
     separately;
   - **range coverage:** share of actual moves inside [range_low_pct, range_high_pct];
   - **realised average portfolio return**, fees included, vs. the stated expected average and worst case.
5. **Reporting:** sample size (cases, tickers, horizons) is always shown next to every number; results are reported as
   they come out, including where the app does worse; no claim beyond the data (no "beats ChatGPT" from a handful of
   cases).

## Layout (planned)

```
testkit/
  cases/       case definitions (inputs only)
  answers/     recorded answers, one JSON file per (case, source)
  score.py     scoring after the horizon
  report.md    generated tables with sample sizes
```
