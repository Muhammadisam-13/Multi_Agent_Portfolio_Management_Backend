"""Quantitative data endpoints: /tickers, /tickers/{ticker}/prices, /tickers/{ticker}/indicators, /market/context.

They read the frozen snapshot (app/evidence/reader.py) and hold no data source, so nothing here can fetch live, whatever
LIVE_FETCH says. Errors: 404 unknown ticker, 422 bad dates, 503 with a readable message when the data is not cached.
"""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app.core.config import Settings, get_settings
from app.data.quant.corporate_actions import find_events
from app.data.quant.limits import PriceLimitSchedule, limits_for
from app.data.quant.macro import STALE_AFTER_DAYS, observation_date
from app.data.tickers import load_universe
from app.evidence.reader import SnapshotError, SnapshotReader, resolve_snapshot_folder
from app.schemas import EvidenceItem

router = APIRouter(tags=["quant data"])
INDEX_CODES = {i.code for i in load_universe().indices}

UNADJUSTED_NOTE = ("Prices are as printed by PSX. A move beyond the daily price limit is probably a bonus or split, not a return: if a "
                   "clean ratio explains it, the indicators adjust earlier prices by that inferred factor (see corporate_actions), "
                   "otherwise windows crossing it are left out. Cash dividends are never adjusted.")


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
    verified_on: str | None          # null = symbol, name and sector not checked against PSX (from memory)


class PriceRowOut(BaseModel):
    date: date
    open: float | None
    high: float | None
    low: float | None
    close: float
    volume: int | None
    is_anomaly: bool


class CorporateActionOut(BaseModel):
    date: date
    close_before: float
    close_after: float
    move_pct_as_printed: float
    status: str                        # "adjusted by inferred factor" | "not adjusted"
    inferred_factor: float | None
    note: str


class PricesOut(BaseModel):
    ticker: str
    source: str
    source_url: str | None
    snapshot: str
    note: str
    corporate_actions: list[CorporateActionOut]
    rows: list[PriceRowOut]


class IndicatorOut(BaseModel):
    ticker: str
    as_of: date
    item: EvidenceItem
    snapshot: str


class SeriesAgeOut(BaseModel):
    series: str
    source: str
    observation_date: date             # the day the value is about
    visible_from: date                 # the item's date: the first PSX session that could know it
    age_days: int                      # as_of minus observation_date, in calendar days
    stale: bool                        # older than STALE_AFTER_DAYS
    age_text: str


class ContextOut(BaseModel):
    as_of: date
    snapshot: str
    series: list[SeriesAgeOut]
    items: list[EvidenceItem]
    unavailable: dict[str, str]
    indices: dict[str, str]


@router.get("/tickers", response_model=list[TickerOut])
def tickers() -> list[TickerOut]:
    return [TickerOut(ticker=s.ticker, name=s.company_name, sector=s.sector, verified_on=s.verified_on) for s in load_universe().stocks]


@router.get("/tickers/{ticker}/prices", response_model=PricesOut)
def prices(ticker: str, start: date | None = None, end: date | None = None, reader: SnapshotReader = Depends(get_reader),
           settings: Settings = Depends(get_settings)) -> PricesOut:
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
    full = reader.prices(info.ticker, None, None, as_of=reader.latest_date())      # events need the history before `start` too
    schedule = PriceLimitSchedule(settings.price_limit_schedule)
    events = find_events(full, limits_for(full["date"], settings.price_limit_pct, schedule), settings.jump_tolerance_pct,
                         settings.adjust_residual_pct)
    actions = [CorporateActionOut(
        date=e.date, close_before=e.prev_close, close_after=e.close, move_pct_as_printed=round(e.raw_move_pct, 2),
        status="adjusted by inferred factor" if e.matched else "not adjusted", inferred_factor=e.factor, note=e.label)
        for e in events if (start is None or e.date >= start) and e.date <= end]
    return PricesOut(ticker=info.ticker, source=used, source_url=url, snapshot=reader.name, note=UNADJUSTED_NOTE,
                     corporate_actions=actions, rows=rows)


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
    items = reader.macro_latest(as_of)
    series = []
    for i in items:
        if i.id.split("-")[1] in INDEX_CODES:
            continue                                   # PSX index closes are same-day; the age table is for lagged series
        obs = observation_date(i.id)
        age = (as_of - obs).days
        series.append(SeriesAgeOut(series=i.id.split("-")[1], source=i.source, observation_date=obs, visible_from=i.date, age_days=age,
                                   stale=age > STALE_AFTER_DAYS,
                                   age_text=f"newest value is about {obs.isoformat()}, {age} days before {as_of.isoformat()}"
                                            + (" (STALE)" if age > STALE_AFTER_DAYS else "")))
    return ContextOut(as_of=as_of, snapshot=reader.name, series=series, items=items,
                      unavailable=reader.manifest.get("macro_unavailable", {}), indices=reader.manifest.get("indices", {}))
