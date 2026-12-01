"""Signal endpoints (Prompt 4b): /tickers/{t}/signals, /tickers/{t}/signal-summary, /signals/calibration.

They read the signal store (data/cache/signals/<name>, built offline by `python -m app.signals.build`). The store holds no data
source and no model, so nothing here can fetch or call an LLM. Cards are assembled for the requested as_of: the expected move
comes from calibration(as_of), which only uses events whose return window ended on or before as_of. Errors: 404 unknown ticker,
422 bad parameters, 503 with a readable message when there is no store or the ticker is not in it.
"""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.api.quant import _known
from app.core.config import Settings, get_settings
from app.schemas import MACRO
from app.signals.cards import DailySummary, SignalCard
from app.signals.event_study import Calibration
from app.signals.store import SignalStore, SignalStoreError, load_store

router = APIRouter(tags=["signals"])

AI_WARNING = ("This is AI. It can be wrong and you can lose money. Decision support and paper trading, not financial advice.")
NOTE = ("Scores are computed from public, dated items. Expected moves are averages of earlier events with their range and case count; "
        "individual events vary and some moved the other way. Not enough history means no expected move is given.")


def get_store(settings: Settings = Depends(get_settings)) -> SignalStore:
    try:
        return load_store(settings.signals_store, settings.data_dir / "cache" / "signals")
    except SignalStoreError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def _ticker(store: SignalStore, ticker: str) -> str:
    info = _known(ticker)
    if info.ticker not in store.tickers():
        raise HTTPException(status_code=503, detail=f"{info.ticker} is in the universe but not in signal store {store.name}; rebuild it with "
                                                    f"`python -m app.signals.build ...` including the ticker")
    return info.ticker


def _as_of(store: SignalStore, as_of: date | None) -> date:
    as_of = as_of or store.latest_date()
    if as_of is None:
        raise HTTPException(status_code=503, detail=f"signal store {store.name} is empty")
    return as_of


class SignalsOut(BaseModel):
    ticker: str
    as_of: date
    store: str
    calibration_as_of: date
    count: int
    warning: str
    note: str
    cards: list[SignalCard]


class SummaryOut(BaseModel):
    store: str
    warning: str
    summary: DailySummary


class CalibrationOut(BaseModel):
    store: str
    warning: str
    note: str
    calibration: Calibration


@router.get("/tickers/{ticker}/signals", response_model=SignalsOut)
def signals(ticker: str, as_of: date | None = None, limit: int = Query(20, ge=1, le=500), include_market: bool = False,
            include_repeats: bool = False, store: SignalStore = Depends(get_store)) -> SignalsOut:
    t = _ticker(store, ticker)
    as_of = _as_of(store, as_of)
    cards = store.cards(t, as_of, limit, include_repeats)
    if include_market:
        cards = sorted(cards + store.cards(MACRO, as_of, limit, include_repeats), key=lambda c: (c.date, c.id), reverse=True)[:limit]
    return SignalsOut(ticker=t, as_of=as_of, store=store.name, calibration_as_of=as_of, count=len(cards), warning=AI_WARNING, note=NOTE, cards=cards)


@router.get("/tickers/{ticker}/signal-summary", response_model=SummaryOut)
def signal_summary(ticker: str, as_of: date | None = None, store: SignalStore = Depends(get_store),
                   settings: Settings = Depends(get_settings)) -> SummaryOut:
    t = _ticker(store, ticker)
    return SummaryOut(store=store.name, warning=AI_WARNING, summary=store.summary(t, _as_of(store, as_of), settings.signals_lookback_days))


@router.get("/signals/calibration", response_model=CalibrationOut)
def signals_calibration(as_of: date | None = None, store: SignalStore = Depends(get_store)) -> CalibrationOut:
    return CalibrationOut(store=store.name, warning=AI_WARNING, note=NOTE, calibration=store.calibration(_as_of(store, as_of)))
