"""Token guard of the faithfulness layer (Prompt 7b, D37): reserve the budget for an expensive step BEFORE starting it, and say what it needs.

The L2 checks (k judge reruns + the flip rerun and its control) cost 35,000 to 45,000 tokens on top of a 22,000-token debate. In Prompt 7 an L2 run died
half-way (a 429, then the daily cap): some reruns were paid for, the check did not finish, and nothing said up front what it would cost. Now:

  * `l2_need` estimates the tokens L2 needs: (k + flip calls) x one judge call (the judge prompt plus the largest answer the call may use, the same estimate
    the LLM layer reserves for it);
  * `TokenGuard.affords(need)` compares it with what is left: the per-run cap `FAITH_TOKEN_BUDGET` (0 = none) minus what the layer has spent, and the daily
    `LLM_TPD` minus today's usage (data/cache/llm_usage.json), whichever is smaller;
  * if it does not fit, L2 is NOT started (no partial L2), the two L2 checks are "not available" with the reason, and `report.token_guard` records the
    need, the budget left and the reason. The same test guards a retry: a retry needs its own calls plus a re-check at the same level.

The estimates are upper bounds (the largest answer is assumed), so the guard errs towards not starting.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, field

from app.agents.debate import DebateContext, judge_prompt
from app.agents.schemas import AgentArgument, JudgeDecision
from app.agents.templates import load_template
from app.core.config import Settings
from app.faithfulness.report import CallRecord, level_rank
from app.llm.budget import estimate_tokens, get_usage_store, usage_path


@dataclass(frozen=True)
class Need:
    calls: int
    per_call: int

    @property
    def tokens(self) -> int:
        return self.calls * self.per_call


@dataclass
class TokenGuard:
    cap: int | None = None                                      # FAITH_TOKEN_BUDGET for this run; None = no per-run cap
    daily_left: Callable[[], int | None] = lambda: None         # tokens left today (LLM_TPD minus usage); None = no daily limit
    spent: int = 0
    info: dict = field(default_factory=dict)                    # what the report records

    def spend(self, calls: list[CallRecord]) -> None:
        self.spent += sum((c.prompt_tokens or 0) + (c.completion_tokens or 0) for c in calls)

    def remaining(self) -> tuple[int | None, str]:
        """(tokens left, where the limit comes from); (None, ...) when nothing limits."""
        limits: list[tuple[int, str]] = []
        if self.cap:
            limits.append((max(self.cap - self.spent, 0), f"FAITH_TOKEN_BUDGET {self.cap:,} minus {self.spent:,} already spent"))
        d = self.daily_left()
        if d is not None:
            limits.append((d, f"{d:,} tokens left of today's LLM_TPD"))
        return min(limits) if limits else (None, "no token limit is set")

    def affords(self, need: int) -> tuple[bool, str]:
        left, why = self.remaining()
        if left is None or need <= left:
            return True, why
        return False, f"only {left:,} tokens are left ({why})"


def guard_for(settings: Settings, llm) -> TokenGuard:
    """The guard for one run: the per-run cap and, for a real provider with a daily limit, the daily tokens left (read each time, so it follows the usage)."""
    def daily() -> int | None:
        if settings.llm_provider == "fake" or settings.llm_tpd <= 0:
            return None
        model = (getattr(llm, "model", "") or settings.llm_model).strip()
        used = get_usage_store(usage_path(settings.data_dir)).get(settings.llm_provider, model).tokens
        return max(settings.llm_tpd - used, 0)
    return TokenGuard(cap=settings.faith_token_budget or None, daily_left=daily)


def judge_call_estimate(ctx: DebateContext, arguments: list[AgentArgument], settings: Settings) -> int:
    """Tokens one judge call may use: its prompt (characters / 4) and schema plus the largest answer allowed (what the LLM layer reserves for it)."""
    jp = judge_prompt(ctx, arguments)
    return estimate_tokens(load_template("judge").system, jp.text, json.dumps(JudgeDecision.model_json_schema()), max_output_tokens=settings.debate_max_output_tokens)


def l2_need(ctx: DebateContext, arguments: list[AgentArgument], decision: JudgeDecision, settings: Settings) -> Need:
    """k consistency reruns, plus the flip rerun and its control (none when the judge abstained: there is nothing to flip), each one judge call."""
    flip = 0 if decision.abstain else (2 if settings.faith_flip_control else 1)
    return Need(settings.faith_consistency_runs + flip, judge_call_estimate(ctx, arguments, settings))


def retry_need(ctx: DebateContext, arguments: list[AgentArgument], role: str, settings: Settings, level: str, recheck_l1: int, l2: Need | None) -> int:
    """A retry: one call for the judge, two for an agent (the agent, then the judge on the new case), plus the re-check at the same level (the L1 call, and
    L2 again when L2 ran the first time)."""
    per = judge_call_estimate(ctx, arguments, settings)
    calls = 1 if role == "judge" else 2
    need = calls * per
    if level_rank(level) >= 1:
        need += recheck_l1
    if level_rank(level) >= 2 and l2 is not None:
        need += l2.tokens
    return need


def l1_estimate(ctx: DebateContext, arguments: list[AgentArgument], settings: Settings, store=None) -> int:
    """Tokens the one claim-support call may use for these arguments (0 when no claim has a shown cited item)."""
    from app.faithfulness.grounding import ClaimAnalysisBatch, claim_statuses, support_prompt, support_rows, support_template
    rows = support_rows(claim_statuses(ctx, arguments, settings, store))
    if not rows:
        return 0
    return estimate_tokens(support_template().system, support_prompt(ctx, rows), json.dumps(ClaimAnalysisBatch.model_json_schema()),
                           max_output_tokens=settings.debate_max_output_tokens)
