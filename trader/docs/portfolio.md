# Portfolio builder, paper portfolio and outcome tracker (Prompt 8, D38)

**Every number on this page is OUR assumption or default, not a rule of PSX, SECP or any standard, unless it says otherwise. Fees, the lot size and the tick are
marked "to confirm".** The app is decision support and paper trading, not financial advice. Every suggestion carries the notice: *"This is AI. It can be wrong and
you can lose money. Decision support and paper trading, not financial advice."*

## What it does, in one picture

```
 profile (capital, holdings, horizon 1/2/5, target, loss limits, risk level ...)       frozen snapshot prices (raw closes)       stored debate runs
        |                                                                                   |  cut at as_of (AsOfView)                 |
        v                                                                                   v                                          v
 screen the universe (no model)  ->  rank by risk fit (not a forecast)  ->  debates: held stocks first, then the shortlist, MAX_DEBATES in all
        ->  decide (BUY / SELL / TRIM / HOLD / NO ACTION)  ->  size (risk per trade, then caps, lots)  ->  history per pick (base rate + path walk)
        ->  block-bootstrap simulation of the portfolio  ->  PortfolioSuggestion (dated, sourced, notice, feasibility paragraph, warnings)
 accept  ->  paper orders, filled at the next trading day's open with fees  ->  stops and targets on later daily highs and lows
 resolve ->  once as_of + horizon trading days exist: realised returns, ranges, first hit, direction right / wrong / no call  ->  suggestion + debate runs
```

A debate only decides **whether** a stock is suggested. Every return number (distribution, hit rates, simulation) comes from the stock's own price history up to
as_of; the event study is not used (no event type has a supported effect).

## Definitions

- **Capital**: the cash you say is available (PKR). **Equity** = capital + your holdings at the last close on as_of. Weights, the cash reserve and the caps are
  shares of equity; the loss limits are shares of capital.
- **Reference price**: the last close on as_of as printed by PSX (labelled so). Paper fills happen at the **next** trading day's open, which can differ.
- **Horizon**: 1, 2 or 5 trading days. Daily data only: **intraday is not supported**.
- **Target**: `target_return_pct` is what you want *after fees*; the price target is last close x (1 + target + round-trip fees), rounded up to the tick.
- **Stop (new buy)**: last close - k x ATR(14), k by risk level, never further than one day's price limit (a stop beyond the lower limit is out of the next day's
  reach), rounded up to the tick. **Stop (holding)**: the higher of (your average buy price, the last close) minus k x ATR(14): it trails the price; the last close
  at or below it means SELL. **A stop is a planned exit, not a limit on the loss**: a gap or a limit-down day can fill below it.
- **Same-day tie**: daily data cannot tell whether the high or the low came first, so if a day touches both the stop and the target, **the stop is assumed first**.

## Risk questionnaire (`app/portfolio/risk.py`, `POST /questionnaire/score`)

Eight questions, each answered with an option worth 0 to 3 points:

| id | question | 0 | 1 | 2 | 3 |
|---|---|---|---|---|---|
| loss_tolerance | How much of this money could you lose without it hurting your daily life? | None of it | Up to 5 % | Up to 15 % | More than 15 % |
| time_horizon | When might you need this money back? | Within a month | Within a year | In one to three years | Not for more than three years |
| experience | How much have you invested in shares before? | Never | A little, through a fund or a friend | Traded shares myself for a while | Trade often and follow the market |
| reaction_to_fall | A stock you bought falls 10 % in a week. What would you most likely do? | Sell everything | Sell some | Wait and do nothing | Buy more |
| income_stability | How steady is your income? | No regular income | It changes a lot | Mostly steady | Steady, with savings for emergencies |
| share_of_savings | What share of your savings is this money? | Almost all | More than half | A quarter to a half | Less than a quarter |
| goal | What is your main goal with this money? | Keep it safe | A little more than a deposit | Grow it over time | Grow it as fast as possible, accepting large swings |
| target_realism | What return do you expect from a few days of trading? | More than 5 % every week | 2 to 5 % a week | 0.5 to 2 % a week, with losing weeks | No fixed return; some weeks lose |

Total 0 to 24: **0-9 conservative, 10-16 moderate, 17-24 aggressive**. Then two rules that can only lower the level: "none of it" on loss tolerance makes it
conservative; "sell everything" after a 10 % fall caps it at moderate. A *realistic* return expectation scores higher (expecting a lot is not tolerance for
risk); an expectation of 2 % or more a week adds a warning. Experience option 0-1 = beginner, 2 = intermediate, 3 = expert (the UI explains more to beginners).

## What a level sets (our assumptions)

| | conservative | moderate | aggressive |
|---|---|---|---|
| max weight of one stock (of equity) | 10 % | 15 % | 25 % |
| max stocks (the profile can lower it) | 5 | 8 | 10 |
| stop distance | 1.5 x ATR(14) | 2.0 x ATR(14) | 2.5 x ATR(14) |
| min 20-day median traded value | 100 M PKR | 50 M PKR | 20 M PKR |
| cash reserve (of equity) | 20 % | 10 % | 5 % |
| correlation above which two stocks are a "pair" | 0.6 | 0.7 | 0.8 |
| max combined weight of a correlated pair | 15 % | 22.5 % | 37.5 % |
| max weight of one sector | 25 % | 35 % | 50 % |
| comfortable daily volatility (20-day) | 0 to 1.5 % | 0 to 2.5 % | 0 to 4 % |

## Screening (no model)

From the 25-stock universe at as_of, a stock is excluded, with every reason listed, when: there is **no price on as_of** (stale); it closed within
`PRICE_LIMIT_NEAR_FRACTION` (90 %) of its **daily price limit** (it may not trade at a fair price the next day); a **suspected bonus / split break** lies inside the
250-day window (`corporate_actions.find_events`, the same detection as the indicators); there is **no ATR(14)** (no stop possible); its **sector** is one you avoid;
its 20-day median traded value is **below the level's minimum**; or the intended order (min(max weight x equity, capital - reserve)) is more than
`LIQUIDITY_MAX_SHARE` (5 %) of that median (**order too large**). Held stocks are never screened out (they are always evaluated). Lot size: `LOT_SIZE_PSX` = 1 share
(**to confirm against PSX rules**).

## Ranking (risk fit, NOT a return forecast)

`risk_fit = 0.4 x liquidity + 0.3 x volatility fit + 0.3 x diversification`, each in [0, 1]: liquidity = min(1, median traded value / (10 x the level's minimum));
volatility fit = 1 inside the level's band, falling linearly to 0 at twice its top; diversification = 1 - the highest correlation (last 250 daily returns, break
days dropped) with a stock you hold. Ties: ticker order. Held stocks are debated first and **count toward MAX_DEBATES** (default 3); the rest of the slots go to the
top of the shortlist.

## Debates (`app/portfolio/debates.py`)

For each stock: a **stored run** with status ok, the same ticker, as_of and **horizon** (a 5-day run is never used for 2 days), a faithfulness report at the same
**level**, and the **current** bull / bear / judge template versions; the newest wins. With `SUGGEST_ACCEPT_OLDER_TEMPLATES=true` a run made with older templates may be
used and the pick says which. Otherwise, if a model is configured and allowed (`LLM_PROVIDER` not `fake`, `SUGGEST_STORED_ONLY=false`), the faithful debate runs
and is stored. A model failure (quota, rate limit, unreachable, key, model name) stops model calls for the rest of the suggestion; the suggestion is still built.
**Contested** is derived from the predictions (the kept retry's direction against the plain one, rebuilt from the stored retry call for runs made before Prompt 7b),
not taken from the stored flag alone.

## Decision rules

| | rule |
|---|---|
| BUY | final prediction up, not abstained, not contested, confidence >= `BUY_CONFIDENCE_MIN` (0.6), and at least one lot after every cap |
| SELL (held) | the last close at or below the holding's stop; or final down, not contested, confidence >= `SELL_CONFIDENCE_MIN` (0.6). Sells the whole holding |
| TRIM (held) | weight above the level's max weight: sell down to the cap (rounded up to the lot so the cap holds) |
| HOLD (held) | everything else, with the reason (abstained, contested, low confidence, no debate; adding to a holding is not offered in this version) |
| NO ACTION | a candidate that did not pass the BUY rule, with the reason (no short selling) |

The run id, the plain, retried and final directions, the composite, the weakest check and every check's score go with every pick, with the note that the debate's own expected move and range are not used for any number (a test builds two suggestions whose runs differ only in those and gets the same sizes, history, statistics and words).

## Sizing (`app/portfolio/sizing.py`)

risk amount = `max_loss_per_trade_pct` x capital; shares = risk amount / stop distance; then the smallest of: **daily loss** (planned stop losses of the holdings and
the new buys together within `max_loss_per_day_pct` x capital), **weight** (max weight x equity minus what is held), **liquidity** (5 % of the median traded value),
**cash** (cash minus the reserve, buy fees included), **sector** (sector cap minus what the sector already holds), **correlation** (pair cap minus the partner's value
minus what is held, for every position above the level's correlation, last 250 days); rounded down to the lot. The cap that decided is recorded (`binding_cap`)
with every cap's share count. Existing holdings count toward every cap.

## Fees (`app/portfolio/fees.py`) — ALL TO CONFIRM with your broker

| per side | default | setting |
|---|---|---|
| broker commission | 0.15 % of value, at least 0.03 PKR per share | `FEE_BROKER_PCT`, `FEE_BROKER_MIN_PER_SHARE_PKR` |
| sales tax on the commission | 15 % of the commission | `FEE_SALES_TAX_ON_COMMISSION_PCT` |
| exchange, clearing and depository | 0.02 % of value | `FEE_EXCHANGE_CLEARING_PCT` |
| capital value tax (buys only) | 0.02 % of value | `FEE_CVT_PCT` |

About 0.21 % to buy and 0.19 % to sell, **0.405 % round trip** for a large order. **Capital-gains tax is not modelled** and every suggestion says so.

## History per pick (`app/portfolio/paths.py`)

- **Distribution**: close-to-close h-day returns of the last 250 trading days up to as_of, windows crossing a break left out: the same numbers as the BASERATE item,
  whose id is cited (tested to the fourth decimal) when the snapshot holds it; otherwise the pick says the numbers are computed from the raw prices and cites none.
- **Path walk** (the one walker also used by the paper portfolio and the outcome tracker): every past day j in the window, enter at the open of j+1, stop
  k x ATR(14) of day j (capped at the day's limit), target = your target + round-trip fees; walk h days; record target first / stop first / neither, the net return
  after fees, the adverse excursion. A path with no ATR or crossing a break is skipped and counted.
- "Unlikely historically": target reached before the stop in fewer than `TARGET_UNLIKELY_SHARE` (30 %) of windows. A high hit rate with a negative average is
  said plainly (a small target against a wide stop: reaching the target often did not make money on average).

## Portfolio simulation (`app/portfolio/simulate.py`)

Block bootstrap of the joint daily close-to-close returns of the positions after the actions, last 250 rows up to as_of, days with a break in any of them dropped,
tickers sorted; `SIM_BLOCK_DAYS` = 5, `SIM_DRAWS` = 10,000, `SIM_SEED` = 20261114 (deterministic). With a block at least as long as the horizon, **a draw is one
historical stretch**: the output gives the distinct windows (about 246) and the non-overlapping ones (about 250 / h), which are the real sample size. Positions are held
to the end of the horizon (stops are **not** applied inside the simulation), today's fees and the new buys' selling fees are taken off, the return is on equity
including idle cash. Reported: mean, median, 10th and 90th percentiles, share of losing windows, 5th-percentile P&L in PKR, share reaching the target, share of
windows with a day losing more than the daily limit, the worst day, and the planned loss if every stop were hit the same day against the daily limit.

## Paper portfolio (`app/portfolio/paper.py`)

Starts at the first accepted suggestion with its capital in cash and the profile's holdings at their average price. Orders fill at the **next trading day's open
that exists in the data** (pending until then), with fees; a buy is cut to the cash available at that open (cancelled if not one lot fits). Pending orders are
filled first (sells before buys), then open positions are walked over later daily bars: stop first on a tie, a gap through a level fills at the open. Idle cash
earns nothing. Positions are marked at the last close in the data with its date. Accepting the same suggestion twice is refused.

## Outcome tracker (`app/eval/outcomes.py`)

`POST /outcomes/resolve {suggestion_id}` (or `{as_of}`: every stored suggestion of that date) works once **as_of + horizon trading days exist in the data** for every ticker of the suggestion; otherwise 422 and nothing
is recorded (no weekday guess). Per pick: realised close-to-close return, inside the historical 10th-90th range, inside the debate's final range, first hit
(target / stop / neither) and the net return if bought, the plain and the final prediction's direction: right / wrong / **no call** (an abstention is not scored).
The portfolio: realised return on equity against the simulated 10th-90th range. Stored on the suggestion and, through `set_outcome`, on every debate run used (at
the run's own horizon). `GET /outcomes/summary` gives counts with the sample size and no accuracy claim.

## Look-ahead

The builder only ever receives an `AsOfView` whose frames are cut at as_of when it is made; indicators, breaks (and their adjustment), correlations and the
simulation are computed on the cut frames. The paper portfolio and the tracker use separate accessors that take an explicit date and only return days that exist.
The builder never reads a run's outcome. Tests rewrite every price after as_of (a crash included), record an outcome on the run, and get a byte-identical
suggestion body; cutting the data at as_of gives the same body too.

## Jobs and API

`POST /suggest {as_of?, horizon_days?, max_debates?, level?, tickers?}` returns a job id at once; one worker thread, one job at a time (the rest queue); jobs live in
memory. `GET /jobs/{id}`: status, stage, progress ("debating OGDC 2 of 3"), the readable error, `resets_at` for a quota, and the suggestion id (also when the model
stopped half-way: the suggestion is still built from the stored runs). Other endpoints: `GET/PUT /profile`, `GET/POST /holdings`, `DELETE /holdings/{id}`,
`GET /questionnaire`, `POST /questionnaire/score`, `GET /suggestions/{id}`, `GET /suggestions?limit=`, `POST /paper/accept`, `GET /paper/portfolio`,
`POST /outcomes/resolve`, `GET /outcomes/summary`. Errors 404 / 422 / 503 as elsewhere (an as_of that is not a trading day in the data is a 422); CORS now allows PUT and DELETE. Without a usable model (provider `fake`, `SUGGEST_STORED_ONLY`, a missing key or model name) only stored runs are used and every stock left without a debate says why.

## Not modelled

Capital-gains tax; intraday trading; the **Shariah filter** (the profile stores `shariah_only`, but no verified list of compliant stocks is in the data sources,
so the filter is off and every suggestion says so); slippage; market impact; cash dividends; short selling; adding to an existing holding.
