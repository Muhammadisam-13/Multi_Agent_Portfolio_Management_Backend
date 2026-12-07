"""Evidence endpoints (Prompt 5): GET /tickers/{ticker}/bundle and GET /evidence/{id}.

They read the frozen snapshot and the signal store through `EvidenceStore`, which holds no data source and no model, so nothing here can fetch live
or call an LLM, whatever LIVE_FETCH says. Errors: 404 unknown ticker or id, 422 bad date or budget, 503 with a readable message when the snapshot or
the signal store is not usable (or the ticker is not in the snapshot).
"""

import logging
from datetime import date

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request
from pydantic import BaseModel

from app.api.quant import _known
from app.core.config import Settings, get_settings
from app.evidence.attribution import attribution_for
from app.evidence.bundle import build_bundle
from app.data.quant.baserate import is_baserate
from app.evidence.context import GROUP_NAMES, group_label, select_context
from app.evidence.reader import SnapshotError, resolve_snapshot_folder
from app.evidence.store import EvidenceStore, EvidenceStoreError
from app.schemas import EvidenceItem
from app.signals.store import SignalStoreError, resolve_store

router = APIRouter(tags=["evidence"])

AI_WARNING = "This is AI. It can be wrong and you can lose money. Decision support and paper trading, not financial advice."
NOTE = ("Every item is dated on or before as_of and carries its source. Signal cards say how reliable their expected move is: `weak` and `no_history` "
        "cards show WHAT HAPPENED, never a price direction. Dawn items carry their attribution. Averages of earlier events are not forecasts.")


def get_evidence_store(request: Request, settings: Settings = Depends(get_settings)) -> EvidenceStore:
    if settings.evidence_source == "mizan":
        return _mizan_store(request.app, settings)
    try:
        snap = resolve_snapshot_folder(settings.snapshot_name, settings.data_dir / "snapshots")
        sig = resolve_store(settings.signals_store, settings.data_dir / "cache" / "signals")
        key = (snap, sig, (snap / "manifest.json").stat().st_mtime_ns, (sig / "manifest.json").stat().st_mtime_ns, settings.bundle_window_days)
        cache = request.app.state.evidence_cache
        if cache.get("key") != key:
            cache.clear()
            cache.update(key=key, store=EvidenceStore.load(settings))
        return cache["store"]
    except (EvidenceStoreError, SnapshotError, SignalStoreError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


class SeriesOut(BaseModel):
    id: str
    series: str
    observation_date: date
    visible_from: date
    age_days: int                      # as_of minus the observation date, in calendar days


class SelectedOut(BaseModel):
    id: str
    group: str
    tokens: int
    relevance: float | None
    attribution: list[str]
    line: str
    item: EvidenceItem


class DroppedOut(BaseModel):
    id: str
    kind: str
    group: str
    tokens: int
    reason: str


class BundleOut(BaseModel):
    ticker: str
    as_of: date
    snapshot: str
    signal_store: str
    fingerprint: str
    data_range: tuple[date, date] | None
    window_days: int
    question: str | None
    budget_tokens: int
    used_tokens: int
    chars_per_token: float
    bundle_items: int
    selected_items: int
    dropped_items: int
    dropped_by_kind: dict[str, int]
    warning: str
    note: str
    notes: list[str]
    series: list[SeriesOut]
    context: str
    selected: list[SelectedOut]
    dropped: list[DroppedOut]


class EvidenceOut(BaseModel):
    id: str
    as_of: date | None
    as_of_note: str
    snapshot: str
    signal_store: str
    attribution: list[str]
    warning: str
    item: EvidenceItem


def _series(items: list[EvidenceItem], as_of: date) -> list[SeriesOut]:
    out = []
    for i in items:
        if i.ticker == "MACRO" and i.kind == "macro":
            obs = date.fromisoformat(i.id.split("-", 2)[2])
            out.append(SeriesOut(id=i.id, series=i.id.split("-")[1], observation_date=obs, visible_from=i.date, age_days=(as_of - obs).days))
    return out


@router.get("/tickers/{ticker}/bundle", response_model=BundleOut)
def bundle(ticker: str, as_of: date | None = None, budget: int | None = Query(None, ge=1, le=100000), question: str | None = Query(None, max_length=500),
           store: EvidenceStore = Depends(get_evidence_store), settings: Settings = Depends(get_settings)) -> BundleOut:
    info = _known(ticker)
    if not store.has_ticker(info.ticker):
        raise HTTPException(status_code=503, detail=f"{info.ticker} is in the universe but not in snapshot {store.snapshot_name}; rebuild it with "
                                                    f"`python -m app.data.build_snapshot ...` including the ticker")
    latest = store.latest_date()
    as_of = as_of or latest
    if as_of is None:
        raise HTTPException(status_code=503, detail=f"snapshot {store.snapshot_name} is empty")
    budget = budget or settings.context_budget_tokens
    b = build_bundle(store, info.ticker, as_of, settings.bundle_window_days, settings.price_context_days)
    sel = select_context(b, budget, question, settings.context_chars_per_token)
    notes = []
    rng = store.index.date_range()
    if rng and as_of < rng[0]:
        notes.append(f"as_of {as_of} is before the first item of snapshot {store.snapshot_name} ({rng[0]}): only signal cards can exist for it")
    if latest and as_of > latest:
        notes.append(f"as_of {as_of} is after the newest item of snapshot {store.snapshot_name} ({latest}): prices and series are not newer than that")
    own_ind = [i for i in b.items if i.kind == "indicator" and not is_baserate(i)]
    if not own_ind:
        notes.append(f"no indicator summary for {info.ticker} on or before {as_of} in snapshot {store.snapshot_name}")
    return BundleOut(
        ticker=info.ticker, as_of=as_of, snapshot=store.snapshot_name, signal_store=store.signals.name, fingerprint=store.fingerprint, data_range=rng,
        window_days=settings.bundle_window_days, question=question, budget_tokens=budget, used_tokens=sel.used_tokens,
        chars_per_token=settings.context_chars_per_token, bundle_items=len(b.items), selected_items=len(sel.selected), dropped_items=len(sel.dropped),
        dropped_by_kind=sel.dropped_by_kind(), warning=AI_WARNING, note=NOTE, notes=notes, series=_series(list(b.items), as_of), context=sel.text,
        selected=[SelectedOut(id=s.item.id, group=group_label(s.item), tokens=s.tokens, relevance=s.relevance, attribution=attribution_for(s.item),
                              line=s.line, item=s.item) for s in sel.selected],
        dropped=[DroppedOut(id=d.id, kind=d.kind, group=GROUP_NAMES[d.group], tokens=d.tokens, reason=d.reason) for d in sel.dropped])


@router.get("/evidence/{evidence_id}", response_model=EvidenceOut)
def evidence(evidence_id: str, as_of: date | None = None, store: EvidenceStore = Depends(get_evidence_store)) -> EvidenceOut:
    item = store.get(evidence_id, as_of)
    if item is None:
        raise HTTPException(status_code=404, detail=f"no evidence item {evidence_id!r}" + (f" visible on {as_of}" if as_of else ""))
    note = ("snapshot item, as it was frozen" if store.index.exists(evidence_id) else
            f"built for as_of {as_of or 'its own date'}: expected moves, decay and sources of a card depend on the date it is read for")
    return EvidenceOut(id=item.id, as_of=as_of, as_of_note=note, snapshot=store.snapshot_name, signal_store=store.signals.name,
                       attribution=attribution_for(item), warning=AI_WARNING, item=item)


def warm_evidence_store(app: FastAPI, settings: Settings) -> None:
    """Load the Mizan store at startup instead of on the first request. A failure is logged and the app starts anyway."""
    if settings.evidence_source != "mizan":
        return
    log = logging.getLogger("uvicorn.error")
    try:
        store = _mizan_store(app, settings)
        log.warning("evidence store warmed: %s", store.snapshot_name)
    except Exception as exc:                        # startup must not fail because the data is not reachable
        log.warning("evidence store not warmed, continuing: %s", getattr(exc, "detail", None) or type(exc).__name__)


def _mizan_store(app: FastAPI, settings: Settings) -> EvidenceStore:
    """EVIDENCE_SOURCE=mizan (D40): the store is built from a verified Mizan snapshot through app/bridge/mizan.py, cached per snapshot file."""
    from app.bridge.mizan import BridgeError, load_mizan_store, mizan_snapshot_folder, uses_database
    try:
        if uses_database(settings):          # a database snapshot is immutable: load it once per process (D23)
            key = ("mizan-db", settings.mizan_snapshot_name, settings.bundle_window_days)
        else:
            folder = mizan_snapshot_folder(settings)
            key = ("mizan", folder, (folder / "manifest.json").stat().st_mtime_ns, settings.bundle_window_days)
        cache = app.state.evidence_cache
        if cache.get("key") != key:
            cache.clear()
            cache.update(key=key, store=load_mizan_store(settings))
        return cache["store"]
    except (BridgeError, OSError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
