# Advisor plan v2: risk and goal per question, and a time budget for the faithfulness layer

Shahzeb, 2026-12-08. Changes to `advisor-plan.md` (v1). Where the two disagree, this file wins. Nothing is built.
Times below are estimates from the pilots (a Codex L2 debate took about 2-3 minutes); P7 measures the real ones.

## 1. The key idea: what depends on the user, and what does not

| Part | Depends on the user's risk / goal? | Model? | Faithfulness? | Cost | Cached? |
|---|---|---|---|---|---|
| Scorecard per stock (risk, liquidity, trend, income, quality, value) | no | no | not needed: numbers made by code, each with an evidence id | seconds for 100 stocks | nightly, shared |
| Debate per stock (bull / bear / judge: direction, confidence) | **no** (only stock, date, horizon, level) | yes | yes, L1 or L2 | minutes per stock | per stock per day, shared by all users |
| Filtering, ranking, sizing, options | **yes** | no | checked by code (rules, limits) | milliseconds | no, per question |
| Explanation of the advice | yes | one call | number checks by code + grounding | seconds | no |

So **changing the risk level or goal for one question never needs a new debate.** It only re-runs the code steps, which take milliseconds.
That is what makes a per-question risk and goal cheap.

## 2. Risk and goal on every question (Q2 and Q3)

- **Default:** the profile's risk level from onboarding (app: Conservative / Balanced / Growth; backend `risk.py`: conservative / moderate /
  aggressive; map Balanced to moderate and Growth to aggressive. One naming must be chosen, team to confirm).
- **Per question:** a small control under the Q2 and Q3 bars: "Risk for this question: Conservative / Balanced / Growth (your default: X)".
  Changing it applies to this question only. A link "Make this my default" saves it to the profile.
- **Goal chips (pick one main goal, optional second):** Growth, Income (dividends), Stability (low swings), Preserve capital. Plus toggles:
  Shariah only, horizon (1 month / 3-6 months / 1 year+), "use new cash" with an amount.
- **What they change (code only):**
  - Risk level sets the limits in `risk.py` (max weight per stock, number of stocks, cash reserve, stop distance, minimum liquidity) and a
    **risk band** for the portfolio: a target range of annual volatility and of historical worst drawdown.
  - The goal sets the scorecard weights (v1 section 2) and adds a filter: Income needs a dividend record; Stability caps volatility at the
    lower part of the band; Preserve capital excludes stocks with a drawdown above the band.
- **Every option shows its risk:** expected volatility range, historical worst drawdown, 80 % range of outcomes, chance of a loss, and a label
  "Fits your risk", "Below your risk" or "Above your risk". An option above the chosen risk is shown greyed with the reason, never as the
  recommendation.
- The request records the risk and goal used, so the trace and the saved debate say which settings produced the advice.

## 3. Faithfulness in tiers (the time fix)

Not every stock needs the full L2 checks. The rule: **the more an option asks the user to act on a stock, the stronger the check that stock gets.**

| Tier | Which stocks | Checks | When it runs |
|---|---|---|---|
| T0 code | all ~100 stocks and every holding | scorecard, screens, risk band, rule flags (over the weight cap, above the risk band, stale price, highly correlated with another holding) | nightly + per question (ms) |
| T1 light debate | every stock in the universe (~100) | debate at L1 (grounding, alignment, decision consistency) | **nightly, local model on the GPU box, shared by all users** |
| T2 full debate | only stocks an option asks the user to **trade** (sell, buy, add, cut by a material amount) | debate at L2 (adds consistency and flip, the expensive re-runs) | at question time, unless already run today |

- **Escalation rule (T1 to T2):** a stock is escalated when the advice would make a trade worth at least a set share of the portfolio
  (starting value 5 %, team to confirm) or a full exit. A holding the advice keeps, with no rule flag, uses last night's T1 debate and says so
  ("Kept: checked by code and last night's light debate").
- **Do-no-harm rule stays:** a sale or a new buy is only recommended if its T2 debate passes (not contested, composite at or above the
  threshold). If T2 is not finished in time, the option is shown as "Waiting for the full check" and is not recommended yet.
- **Nightly T1 budget (estimate, to measure):** if a local L1 debate takes about 2-4 minutes, 100 stocks take about 3-7 hours on one GPU,
  which fits overnight. If it does not fit, run T1 on the union of all users' holdings plus the top 30 by score for each goal, and the rest
  every other night.
- **Check that tiering is safe (for the report):** on a sample of stocks, run both L1 and L2 and report how often they agree on direction and on
  abstain. If agreement is low, lower the escalation threshold. This is reported as it comes out, with sample size.

## 4. Question 2 (Analysis) with the tiers

1. Stock X: if X is held or the question asks for an action, X gets T2 (reused if already run today). About 0-3 minutes.
2. Candidates: filter all stocks by the question's risk, goal and Shariah setting (T0), take the top 5 by score, re-rank them with their
   nightly T1 debates (drop any that is down, contested or below the threshold). No model call at question time.
3. Options are built by code (v1 table). Only the 1-2 candidates that appear in a **trade** option get T2, in parallel with X when the model
   allows it (Codex: separate processes; local GPU: one at a time).
4. **Show results in stages:** in seconds, the code answer (scorecards, risk band, options marked "full check running"); then each option
   updates when its T2 finishes. The user is never staring at a blank screen.
5. Typical time: seconds for the first answer; 0 to about 6 minutes for all full checks, less when they ran earlier that day.

## 5. Question 3 (Portfolio advisor) with many holdings

The number of holdings does not set the number of full debates. The **number of proposed trades** does, and that is capped.

1. **Diagnose every holding with T0 + T1 (no question-time model call):** weight vs cap, contribution to portfolio risk, risk band, rule
   flags, last night's debate direction. Works the same for 5 or 50 holdings: milliseconds plus a cache read.
2. **Build three candidate portfolios by code** (minimal change, balanced, goal-focused) under the question's risk and goal, with a
   turnover limit (a portfolio cannot change more than a set share at once; starting value 30 %, team to confirm).
3. **Rank the proposed trades by size** (share of the portfolio moved). Escalate the top K to T2. K comes from a time budget:
   - interactive: K = 3, target about 5 minutes;
   - "deep review" (background job with progress): K up to 8, target about 15-20 minutes;
   - debates already run today do not count against K.
4. Trades below the escalation threshold are shown as "small adjustment, checked by code and last night's debate".
   Trades whose T2 did not run (over K) are shown as "suggested, not yet fully checked" and are not part of the recommended portfolio
   until checked. The user can press "Check these too" to run them.
5. A portfolio of 50 stocks therefore costs the same model time as one of 10, as long as only a few trades are material.

## 6. What makes it faster without losing faithfulness

1. Debates are per stock and shared across users; risk and goal changes need no new debate (section 1).
2. Nightly T1 for the universe and nightly T2 for the most-held stocks (local model, free).
3. Escalate to T2 only for material trades, capped by a time budget.
4. Run T2 debates in parallel when the model allows it.
5. Staged display: code answer first, full checks update the options.
6. Cache the faithfulness re-runs inside a debate (same prompt, same evidence: reuse), as the app already does with `llm_cache`.

Not done to save time: checking only a sample of claims, or skipping grounding. Those would weaken the main contribution.

## 7. What gets measured (added to v1 section 7)

- Seconds per question split into T0, T1 read, T2 debate (bull / bear / judge vs each faithfulness check), explanation; share of time spent on
  faithfulness.
- Debates per question, T2 reuse rate, number of trades left "not yet fully checked".
- L1 vs L2 agreement (section 3) and how often T2 changed or blocked a recommendation (what the full check buys).
- How the advice changes with the risk and goal settings for the same portfolio (a sanity check: Conservative must never be riskier than Growth).

## 8. Changes to the phases

- P1 unchanged (portfolio builder on the central database).
- P2 adds the risk band, goal filters and the per-question risk / goal fields in the request.
- P3 (Q2) adds tiers, escalation and staged results.
- P4 (Q3) adds materiality ranking, K budget, "deep review" background job.
- P6 (nightly job) now runs T1 on the universe and T2 on the most-held stocks.
- New Flutter work: risk control and goal chips under both bars, risk label on every option, "full check running" states.

## 9. Open choices for the team

1. Risk names: Conservative / Balanced / Growth (app) or conservative / moderate / aggressive (backend).
2. Escalation threshold (5 % of the portfolio) and turnover limit (30 %).
3. K for interactive (3) and deep review (8).
4. Debate horizon: today 1, 2 or 5 trading days; advice for a 3-12 month goal may need a longer horizon (for example 20 trading days).
   Proposal: add a 20-day horizon for advisor debates and measure it like the others.
