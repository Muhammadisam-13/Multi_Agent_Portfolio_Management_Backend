"""Qualitative data endpoints (D29): /tickers/{t}/news, /tickers/{t}/announcements, /market/flows.

They read the frozen snapshot and hold no data source: nothing here can fetch live, whatever LIVE_FETCH says. Items are
raw, dated and sourced; the numbers that agents see come from the scoring step (Prompt 4b). Errors: 404 unknown ticker, 422 bad
parameters, 503 with a readable message when there is no snapshot or it was built without the qualitative sources.
"""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.api.quant import _known, get_reader
from app.evidence.reader import SnapshotReader
from app.schemas import EvidenceItem

router = APIRouter(tags=["qualitative data"])


class QualListOut(BaseModel):
    ticker: str | None
    as_of: date
    snapshot: str
    count: int
    note: str
    items: list[EvidenceItem]


class FlowsOut(BaseModel):
    as_of: date
    snapshot: str
    available: bool
    reason: str | None
    items: list[EvidenceItem]


NOTE = ("Items are dated on the day the source published them (Pakistan time); as_of D means after the PSX close on D, so an item "
        "published later on D is included. These are raw items: scores come from the scoring step.")


def _need_qual(reader: SnapshotReader) -> None:
    if not reader.has_qual():
        raise HTTPException(status_code=503, detail=f"snapshot {reader.name} was built without the qualitative sources; rebuild it with "
                                                    f"`python -m app.data.build_snapshot ... --qual` (cache only unless --live)")


def _need_ticker(reader: SnapshotReader, ticker: str) -> None:
    if not reader.has_ticker(ticker):
        raise HTTPException(status_code=503, detail=f"{ticker} is in the universe but not in snapshot {reader.name} (it was built for other tickers); "
                                                    f"rebuild with `python -m app.data.build_snapshot ... --qual` including it")


def _as_of(as_of: date | None, reader: SnapshotReader) -> date:
    as_of = as_of or reader.latest_date()
    if as_of is None:
        raise HTTPException(status_code=503, detail=f"snapshot {reader.name} is empty")
    return as_of


@router.get("/tickers/{ticker}/news", response_model=QualListOut)
def news(ticker: str, as_of: date | None = None, limit: int = Query(20, ge=1, le=200), include_market: bool = False,
         reader: SnapshotReader = Depends(get_reader)) -> QualListOut:
    info = _known(ticker)
    _need_qual(reader)
    _need_ticker(reader, info.ticker)
    as_of = _as_of(as_of, reader)
    items = reader.qual_items(("news",), as_of, info.ticker, include_market, limit)
    return QualListOut(ticker=info.ticker, as_of=as_of, snapshot=reader.name, count=len(items), note=NOTE, items=items)


@router.get("/tickers/{ticker}/announcements", response_model=QualListOut)
def announcements(ticker: str, as_of: date | None = None, limit: int = Query(20, ge=1, le=200),
                  reader: SnapshotReader = Depends(get_reader)) -> QualListOut:
    info = _known(ticker)
    _need_qual(reader)
    _need_ticker(reader, info.ticker)
    as_of = _as_of(as_of, reader)
    items = reader.qual_items(("announcement", "filing"), as_of, info.ticker, False, limit)
    return QualListOut(ticker=info.ticker, as_of=as_of, snapshot=reader.name, count=len(items), note=NOTE, items=items)


@router.get("/market/flows", response_model=FlowsOut)
def flows(as_of: date | None = None, limit: int = Query(50, ge=1, le=500), reader: SnapshotReader = Depends(get_reader)) -> FlowsOut:
    _need_qual(reader)
    as_of = _as_of(as_of, reader)
    items = reader.qual_items(("flow",), as_of, None, False, limit)
    src = reader.manifest.get("qual", {}).get("sources", {}).get("fipi_lipi", {})
    reason = None if items else (src.get("message") or "no investor-flow data in this snapshot")
    return FlowsOut(as_of=as_of, snapshot=reader.name, available=bool(items), reason=reason, items=items)
