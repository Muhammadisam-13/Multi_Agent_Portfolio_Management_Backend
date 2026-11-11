# Adapted from Multi_Agent_Portfolio_Management_Backend/mizan/llm/selftest.py (commit ac2b73f): one fixed, tiny structured
# call; now provider-neutral (any LLM_PROVIDER), Pydantic schema instead of a JSON-schema dict, CLI added.
"""Self-test: `python -m app.llm.selftest` (run from backend/) sends one tiny structured request to the configured
provider and prints provider, model, latency, tokens and the parsed result, or a readable error.

This is the only place a real network call happens on purpose. pytest never runs it (tests call run_self_test with FakeLLM).
Options: --list-models prints the models the provider offers (useful for choosing LLM_MODEL).
"""

import sys
from typing import Literal

from pydantic import BaseModel, Field

from app.core.config import get_settings
from app.llm import LLM, LLMError, LLMMeta, get_llm


class SelfTestReply(BaseModel):
    status: Literal["ok"]
    note: str = Field(min_length=1, max_length=300)


SYSTEM = "You are a health check for a software system. Reply with JSON only, no other text."
USER = ('Reply with exactly this JSON object: {"status": "ok", "note": "<one short sentence>"}, '
        "where the note is one short sentence saying that you are working.")


def run_self_test(llm: LLM) -> tuple[SelfTestReply, LLMMeta]:
    """Raises what the client raises (an LLMError with a readable message)."""
    result = llm.complete_json_with_meta(SYSTEM, USER, SelfTestReply)
    return result.parsed, result.meta


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    settings = get_settings()
    try:
        llm = get_llm(settings, use_cache=False, require_model="--list-models" not in args)          # a self-test must reach the provider, never the cache
        if "--list-models" in args:
            lister = getattr(llm, "_list_models", None)
            if lister is None:
                print(f"provider {llm.provider} has no model list")
                return 1
            names = sorted(lister())
            print(f"provider: {llm.provider}\nmodels ({len(names)}):")
            print("\n".join(f"  {n}" for n in names))
            return 0
        reply, meta = run_self_test(llm)
    except LLMError as exc:
        print(f"FAILED ({type(exc).__name__}): {exc}")
        return 1
    print(f"provider:          {meta.provider}")
    print(f"model:             {meta.model}")
    print(f"latency_ms:        {meta.latency_ms}")
    print(f"prompt_tokens:     {meta.prompt_tokens}")
    print(f"completion_tokens: {meta.completion_tokens}")
    print(f"attempts:          {meta.attempts}")
    print(f"parsed:            {reply.model_dump()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
