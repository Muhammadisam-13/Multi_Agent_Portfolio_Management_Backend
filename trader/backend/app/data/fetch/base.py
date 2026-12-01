# Copied from Multi_Agent_Portfolio_Management_Backend/mizan/fetcher/base.py (commit ac2b73f), adapted:
# mizan.schemas.EvidenceItem -> app.schemas.EvidenceItem (Pydantic, with kind and market).
"""What every evidence fetcher returns, so fetchers stay swappable."""

from dataclasses import dataclass, field

from app.schemas import EvidenceItem


@dataclass
class FetchResult:
    items: list[EvidenceItem]
    warnings: list[str] = field(default_factory=list)
