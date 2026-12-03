"""Optional FinBERT scorer: OFF by default (QUAL_FINBERT=false), not installed (torch + transformers is a heavy install).

The interface stays open: anything with `name` and `score(texts) -> list[ScorerScore]` can be added to the scorers in
app/data/qual/scoring/pipeline.py (weight SCORER_WEIGHTS["finbert"]). Turning the switch on without an implementation fails loudly
instead of silently scoring nothing.
"""

from typing import Protocol

from app.core.config import Settings
from app.data.qual.scoring.models import ScorerScore


class TextScorer(Protocol):
    name: str

    def score(self, texts: list[str]) -> list[ScorerScore]:
        ...


def finbert_scorer(settings: Settings) -> TextScorer | None:
    if not settings.qual_finbert:
        return None
    raise RuntimeError("QUAL_FINBERT=true but no FinBERT scorer is installed in this build: install torch and transformers and add a "
                       "TextScorer (app/data/qual/scoring/finbert.py), or set QUAL_FINBERT=false")
