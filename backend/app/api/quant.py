"""Quantitative data endpoints: /tickers, /tickers/{ticker}/prices, /tickers/{ticker}/indicators, /market/context.

They read the frozen snapshot (app/evidence/reader.py) and hold no data source, so nothing here can fetch live, whatever
LIVE_FETCH says. Errors: 404 unknown ticker, 422 bad dates, 503 with a readable message when the data is not cached.
"""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app.core.config import Settings, get_settings
from app.data.tickers import load_universe
from app.evidence.reader import SnapshotError, SnapshotReader, resolve_snapshot_folder
from app.schemas import EvidenceItem

router = APIRouter(tags=["quant data"])

UNADJUSTED_NOTE = ("Prices are as printed by PSX and are not adjusted for bonus issues or dividends; a move beyond the daily "
                   "price limit is probably such an event, not a return.")


def get_reader(request: Request, settings: Settings = Depends(get_settings)) -> SnapshotReader:
    try:
        folder = resolve_snapshot_folder(settings.snapshot_name, settings.data_dir / "snapshots")
        stamp = (folder / "manifest.json").stat().st_mtime_ns
        cache = request.app.state.snapshot_cache
        hit = cache.get(folder)
        if hit is None or hit[0] != stamp:
            hit = (stamp, SnapshotReader.load(folder))
            cache[folder] = hit
        return hit[1]
    except SnapshotError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def _known(ticker: str):
    info = load_universe().get(ticker)
    if info is None:
        raise HTTPException(status_code=404, detail=f"unknown ticker {ticker.upper()!r}: it is not in the configured universe")
    return info


class TickerOut(BaseModel):
    ticker: str
    name: str
    sector: str


class PriceRowOut(BaseModel):
    date: date
    open: float | None
    high: float | None
    low: float | None
    close: float
    volume: int | None
    is_anomaly: bool


class PricesOut(BaseModel):
    ticker: str
    source: str
    source_url: str | None
    snapshot: str
    note: str
    rows: list[PriceRowOut]


class IndicatorOut(BaseModel):
    ticker: str
    as_of: date
    item: EvidenceItem
    snapshot: str


class ContextOut(BaseModel):
    as_of: date
    snapshot: str
    items: list[EvidenceItem]
    unavailable: dict[str, str]
    indices: dict[str, str]


@router.get("/tickers", response_model=list[TickerOut])
def tickers() -> list[TickerOut]:
    return [TickerOut(ticker=s.ticker, name=s.company_name, sector=s.sector) for s in load_universe().stocks]


@router.get("/tickers/{ticker}/prices", response_model=PricesOut)
def prices(ticker: str, start: date | None = None, end: date | None = None, reader: SnapshotReader = Depends(get_reader)) -> PricesOut:
    info = _known(ticker)
    if start and end and start > end:
        raise HTTPException(status_code=422, detail=f"start {start} is after end {end}")
    end = end or reader.latest_date()
    df = reader.prices(info.ticker, start, end, as_of=reader.latest_date())
    if df is None:
        raise HTTPException(status_code=503, detail=f"no prices for {info.ticker} in snapshot {reader.name} (it was skipped or not cached; "
                                                    f"see the manifest's warnings and rebuild with --live)")
    used = reader.manifest.get("price_source_used", {}).get(info.ticker, "unknown")
    url = next((i.source_url for i in reader.items if i.ticker == info.ticker and i.kind == "price"), None)
    rows = [PriceRowOut(date=r.date, open=None if r.open != r.open else r.open, high=None if r.high != r.high else r.high,
                        low=None if r.low != r.low else r.low, close=r.close,
                        volume=None if r.volume != r.volume else int(r.volume), is_anomaly=bool(r.is_anomaly))
            for r in df.itertuples(index=False)]
    return PricesOut(ticker=info.ticker, source=used, source_url=url, snapshot=reader.name, note=UNADJUSTED_NOTE, rows=rows)


@router.get("/tickers/{ticker}/indicators", response_model=IndicatorOut)
def indicators(ticker: str, as_of: date | None = None, reader: SnapshotReader = Depends(get_reader)) -> IndicatorOut:
    info = _known(ticker)
    as_of = as_of or reader.latest_date()
    item = reader.indicator_item(info.ticker, as_of) if as_of else None
    if item is None:
        raise HTTPException(status_code=404, detail=f"no indicators for {info.ticker} on or before {as_of} in snapshot {reader.name}")
    return IndicatorOut(ticker=info.ticker, as_of=as_of, item=item, snapshot=reader.name)


@router.get("/market/context", response_model=ContextOut)
def market_context(as_of: date | None = None, reader: SnapshotReader = Depends(get_reader)) -> ContextOut:
    as_of = as_of or reader.latest_date()
    if as_of is None:
        raise HTTPException(status_code=503, detail=f"snapshot {reader.name} is empty")
    return ContextOut(as_of=as_of, snapshot=reader.name, items=reader.macro_latest(as_of),
                      unavailable=reader.manifest.get("macro_unavailable", {}), indices=reader.manifest.get("indices", {}))
