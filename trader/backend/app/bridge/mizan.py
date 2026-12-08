"""Mizan -> FaithfulTrader bridge (FYP integration, docs/decisions.md D40).

Mizan's retrieval layer (`mizan/` at the repo root, Isam) stores evidence as frozen dataclasses with a free-text `type`; FaithfulTrader
(`trader/backend/app`, Shahzeb) uses Pydantic items with a fixed `kind`, a `market` and numeric fields. This module converts one into the
other without changing either side's code, so the debate and the faithfulness layer can run on a Mizan snapshot:

* `to_trader_item` / `to_trader_bundle`: one item / one as-of bundle. Ids, tickers, sources, dates and texts are kept exactly, so an id cited
  in a debate is the same id Mizan's API serves. The Mizan `type` is kept in `details["mizan_type"]`. Numbers that Mizan wrote into a price
  item's text (open, high, low, close, volume) become `value` / `values`, so FaithfulTrader's numeric checks can read them.
* `load_mizan_store`: a FaithfulTrader `EvidenceStore` built from a verified Mizan snapshot, plus the indicator and base-rate items that
  FaithfulTrader computes from the same daily prices (each one uses closes up to its own date only), and an empty signal store (Mizan has
  no signal cards).
* `question_tokenizer`: Mizan's normalised BM25 tokenizer (stems and finance abbreviations, its D15), usable by FaithfulTrader's context
  selector when DEBATE_QUESTION_RANKER=mizan_normalized.

Hard rules (both repos' CLAUDE.md): no look-ahead and ticker isolation are enforced again by FaithfulTrader's `EvidenceBundle`, which refuses
to build otherwise. Nothing here fetches anything or calls a model. A Mizan `type` this module does not know is refused with a readable
error, never guessed.
"""

from __future__ import annotations

import logging
import re
import sys
from datetime import date
from pathlib import Path
from typing import Callable, Iterable

import pandas as pd

from app.core.config import Settings
from app.data.quant.baserate import baserate_items
from app.data.quant.indicators import IndicatorParams, PriceLimitSchedule
from app.data.quant.items import indicator_items
from app.evidence.store import EvidenceStore
from app.schemas import MACRO, EvidenceBundle, EvidenceItem
from app.signals.store import SignalStore

# Mizan `type` -> FaithfulTrader `kind`. Every type Mizan writes today (mizan/fetcher, mizan/data) and the ones its tests and the
# planned SBP loader use. Anything else is refused (BridgeError), so a new Mizan type must be added here on purpose.
TYPE_TO_KIND: dict[str, str] = {
    "price": "price",
    "announcement": "announcement",
    "financial_results": "filing",
    "corporate_notice": "filing",        # a results-page row with no figures (AGM, book closure); first in Mizan demo-v5
    "report_section": "filing",
    "presentation_section": "filing",
    "fundamentals": "fundamental",
    "news": "news",
    "policy_rate": "macro",
    "inflation": "macro",
    "exchange_rate": "macro",
    "macro": "macro",
}

# The price text written by mizan/data/prices.py: "OGDC on 2026-10-10: open 1.00, high 2.00, low 0.50, close 1.50 PKR, ...; volume 1,234 shares."
_OHLC = re.compile(r"open (?P<open>[\d,]+(?:\.\d+)?), high (?P<high>[\d,]+(?:\.\d+)?), low (?P<low>[\d,]+(?:\.\d+)?), "
                   r"close (?P<close>[\d,]+(?:\.\d+)?) PKR")
_VOLUME = re.compile(r"volume (?P<volume>[\d,]+) shares")
_CLOSE_ONLY = re.compile(r"\bclosed? (?:at )?(?P<close>[\d,]+(?:\.\d+)?) PKR")
log = logging.getLogger("uvicorn.error")
MIZAN_SOURCE_NOTE = "converted from a Mizan snapshot item"


class BridgeError(ValueError):
    """A Mizan item or snapshot that cannot be converted; the message says why (it becomes the API's 503 text)."""


def ensure_mizan_importable(mizan_root: Path) -> None:
    """Make the repo root's `mizan` package importable (trader/backend is the working directory when the API or pytest runs)."""
    root = str(Path(mizan_root).resolve())
    if not (Path(root) / "mizan" / "schemas.py").exists():
        raise BridgeError(f"no Mizan package at {root}/mizan; set MIZAN_ROOT to the Mizan backend repo root")
    if root not in sys.path:
        sys.path.append(root)


def _num(text: str) -> float:
    return float(text.replace(",", ""))


def price_numbers(text: str) -> dict[str, float]:
    """open / high / low / close / volume read from a Mizan price text; {} when the text has no recognisable close."""
    out: dict[str, float] = {}
    m = _OHLC.search(text)
    if m:
        out = {k: _num(v) for k, v in m.groupdict().items()}
        v = _VOLUME.search(text)
        if v:
            out["volume"] = _num(v.group("volume"))
        return out
    c = _CLOSE_ONLY.search(text)
    return {"close": _num(c.group("close"))} if c else {}


def to_trader_item(item) -> EvidenceItem:
    """One Mizan EvidenceItem (dataclass) as a FaithfulTrader EvidenceItem. Raises BridgeError for an unknown Mizan type."""
    kind = TYPE_TO_KIND.get(item.type)
    if kind is None:
        raise BridgeError(f"Mizan item {item.id} has type {item.type!r}, which the bridge does not map (known: {', '.join(sorted(TYPE_TO_KIND))}); "
                          f"add it to TYPE_TO_KIND in app/bridge/mizan.py")
    value = None
    values = None
    if kind == "price":
        nums = price_numbers(item.text)
        if nums:
            value, values = nums["close"], nums
    return EvidenceItem(id=item.id, ticker=item.ticker, source=item.source, kind=kind, date=item.date, text=item.text,
                        value=value, values=values, details={"mizan_type": item.type, "bridge": MIZAN_SOURCE_NOTE})


def to_trader_bundle(bundle) -> EvidenceBundle:
    """A Mizan as-of bundle as a FaithfulTrader bundle (FaithfulTrader re-checks no look-ahead and ticker isolation)."""
    return EvidenceBundle(ticker=bundle.ticker, as_of=bundle.as_of, items=tuple(to_trader_item(i) for i in bundle.items))


def to_mizan_item(item: EvidenceItem):
    """The reverse, for Mizan's own retrieval code: kind back to the original Mizan type when the item came from Mizan."""
    from mizan.schemas import EvidenceItem as MizanItem
    mizan_type = (item.details or {}).get("mizan_type") or item.kind
    return MizanItem(id=item.id, ticker=item.ticker, source=item.source, type=str(mizan_type), date=item.date, text=item.text)


def price_frame(items: Iterable[EvidenceItem]) -> pd.DataFrame | None:
    """Daily OHLCV rows of one ticker from converted price items, oldest first; None if any row lacks a full OHLCV set."""
    rows = []
    for i in items:
        v = i.values or {}
        if not all(k in v for k in ("open", "high", "low", "close", "volume")):
            return None
        rows.append({"date": i.date, **{k: v[k] for k in ("open", "high", "low", "close", "volume")}})
    if not rows:
        return None
    return pd.DataFrame(rows).sort_values("date").reset_index(drop=True)


def params_from(settings: Settings) -> IndicatorParams:
    # same parameters as app/data/build_snapshot.py, so a Mizan snapshot gets the indicators a FaithfulTrader snapshot would
    return IndicatorParams(limit_pct=settings.price_limit_pct, near_fraction=settings.price_limit_near_fraction,
                           jump_tolerance_pct=settings.jump_tolerance_pct, limit_schedule=PriceLimitSchedule(settings.price_limit_schedule),
                           adjust_residual_pct=settings.adjust_residual_pct)


def derived_items(converted: list[EvidenceItem], settings: Settings) -> tuple[list[EvidenceItem], list[str]]:
    """Indicator and base-rate items per ticker, computed by FaithfulTrader's own code from the Mizan daily prices.

    Each item for day d uses closes up to and including d only (the functions' contract), so nothing later leaks in. A ticker whose price texts
    lack open/high/low/volume gets no derived items, and a note says so."""
    params = params_from(settings)
    out: list[EvidenceItem] = []
    notes: list[str] = []
    by_ticker: dict[str, list[EvidenceItem]] = {}
    for i in converted:
        if i.kind == "price" and i.ticker != MACRO:
            by_ticker.setdefault(i.ticker, []).append(i)
    for ticker in sorted(by_ticker):
        df = price_frame(by_ticker[ticker])
        if df is None:
            notes.append(f"{ticker}: price texts have no full open/high/low/close/volume, so no indicator or base-rate items were computed")
            continue
        source = by_ticker[ticker][-1].source
        out += indicator_items(ticker, df, None, source, None, None, None, params)
        out += baserate_items(ticker, df, source, None, None, None, params)
    return out, notes


def empty_signal_store(name: str = "none (Mizan snapshot)") -> SignalStore:
    """Mizan has no signal cards: a store with no events, so bundles simply carry none (the debate works without them)."""
    return SignalStore(folder=Path(name), manifest={"files": {}, "tickers": []}, events=[], returns=[], tone=[], trading_days=[], card_ids={})


def store_from_mizan_items(mizan_items: Iterable, settings: Settings, name: str = "mizan", manifest: dict | None = None) -> EvidenceStore:
    converted = [to_trader_item(i) for i in mizan_items]
    extra, notes = derived_items(converted, settings)
    manifest = dict(manifest or {})
    manifest["bridge_notes"] = notes
    manifest.setdefault("items_sha256", f"mizan-{name}-{len(converted)}")
    return EvidenceStore(converted + extra, empty_signal_store(), f"mizan:{name}", manifest, settings.bundle_window_days)


def mizan_snapshot_folder(settings: Settings) -> Path:
    snapshots = Path(settings.mizan_snapshots_dir or Path(settings.mizan_root) / "data" / "snapshots")
    if settings.mizan_snapshot_name:
        folder = snapshots / settings.mizan_snapshot_name
        if not (folder / "manifest.json").exists():
            raise BridgeError(f"Mizan snapshot '{settings.mizan_snapshot_name}' is missing in {snapshots}")
        return folder
    found = sorted(p.parent for p in snapshots.glob("*/manifest.json") if (p.parent / "items.jsonl").exists()) if snapshots.exists() else []
    if not found:
        raise BridgeError(f"no usable Mizan snapshot in {snapshots}: a snapshot needs items.jsonl, which is not in git (Mizan D4); "
                          f"set MIZAN_EVIDENCE_SOURCE=database and MIZAN_DATABASE_URL (D23), or build one with `python -m mizan.data.build_snapshot`")
    import json
    return max(found, key=lambda p: json.loads((p / "manifest.json").read_text(encoding="utf-8")).get("created_utc", ""))


def uses_database(settings: Settings) -> bool:
    return settings.mizan_evidence_source.strip().lower() == "database"


def load_mizan_store(settings: Settings) -> EvidenceStore:
    """A FaithfulTrader evidence store from a verified Mizan snapshot (Mizan's manifest hash check runs first)."""
    ensure_mizan_importable(settings.mizan_root)
    from mizan.retrieval.store import SnapshotError, SnapshotStore
    db_error = None
    if uses_database(settings):
        from mizan.data.evidence_db import EvidenceDbError, latest_snapshot_name
        try:
            name = settings.mizan_snapshot_name or latest_snapshot_name(settings.mizan_database_url)
            if not settings.mizan_database_url:
                raise SnapshotError("MIZAN_DATABASE_URL is not set")
            snap = SnapshotStore.from_database(name, settings.mizan_database_url)
        except (SnapshotError, EvidenceDbError) as exc:
            db_error = str(exc)
            log.warning("evidence database not used, falling back to the snapshot files: %s", exc)
        else:
            log.warning("Mizan snapshot '%s' read from the database (%d items)", snap.name, len(snap.items))
            return store_from_mizan_items(snap.items, settings, snap.name, {**snap.manifest, "read_from": "database"})
    try:
        folder = mizan_snapshot_folder(settings)
    except BridgeError as exc:
        raise BridgeError(f"database: {db_error}; files: {exc}" if db_error else str(exc)) from exc
    try:
        snap = SnapshotStore.load(folder)
    except SnapshotError as exc:
        raise BridgeError(f"Mizan snapshot {folder.name} cannot be used: {exc}") from exc
    return store_from_mizan_items(snap.items, settings, snap.name, snap.manifest)


def question_tokenizer(settings: Settings) -> Callable[[str], list[str]] | None:
    """The tokenizer the debate's question ranking uses: None = FaithfulTrader's plain words; Mizan's normalised one when configured."""
    if settings.debate_question_ranker != "mizan_normalized":
        return None
    ensure_mizan_importable(settings.mizan_root)
    from mizan.retrieval.lexical import tokenize_normalized
    return tokenize_normalized


def latest_as_of(store: EvidenceStore) -> date | None:
    return store.latest_date()
