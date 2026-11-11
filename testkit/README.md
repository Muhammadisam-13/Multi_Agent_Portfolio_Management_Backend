# testkit (not part of the app)

Compares the app's suggestions with plain chat models (Claude, ChatGPT) on the same holdings, money and horizon, then
scores all of them against what the market actually did. Built after the app; see `docs/testkit.md`.

Rules that apply here too: no look-ahead (inputs are frozen as of the question time), every answer recorded with time
and model name, sample size always shown, no claim beyond the data.
