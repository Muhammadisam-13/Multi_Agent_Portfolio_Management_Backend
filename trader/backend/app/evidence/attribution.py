"""Attribution lines a source's permission asks for ("Source: Dawn", D31 / D32), looked up from the registry in one place."""

from app.data.qual.registry import SOURCES
from app.schemas import EvidenceItem


def attribution_for(item: EvidenceItem) -> list[str]:
    """Every attribution owed for this item: its own source's and those of the reports it merges (SourceRef names)."""
    names = {item.source} | {s.source for s in (item.sources or ())}
    return sorted({SOURCES[n].attribution for n in names if n in SOURCES and SOURCES[n].attribution})
