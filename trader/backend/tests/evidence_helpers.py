"""A small, fully readable evidence set for the Prompt 5 tests: synthetic prices, indicators, macro series, the qualitative items of the
signal-card tests and a signal store built from them. OGDC and HBL are universe tickers; the sector index of OGDC is OGTI and of HBL is BKTI."""

from datetime import date, timedelta

from app.evidence.store import EvidenceStore
from app.schemas import MACRO, EvidenceItem
from tests.signals_helpers import tone
from tests.test_signals_cards import DAYS, _items, build_store

LAST = date(2026, 11, 11)                    # newest date of the synthetic snapshot


def quant_items(end: date = LAST) -> list[EvidenceItem]:
    out: list[EvidenceItem] = []
    for i, d in enumerate(DAYS):
        if d > end:
            break
        for t, k in (("OGDC", 1), ("HBL", 2)):
            close = round((100 + i * 0.5) * k, 2)
            out.append(EvidenceItem(id=f"{t}-PRICE-{d}", ticker=t, source="psx_dps", kind="price", date=d, value=close,
                                    text=f"{t} on {d}: close {close:.2f} PKR. Source: psx_dps."))
            rsi = 40.0 + (i % 30)
            out.append(EvidenceItem(id=f"{t}-IND-{d}", ticker=t, source="computed from psx_dps", kind="indicator", date=d, value=close,
                                    values={"close": close, "rsi_14": rsi, "ret_5d": 1.5},
                                    text=f"{t} indicators on {d}: close {close:.2f} PKR; 5-day return +1.50%; RSI(14) {rsi:.1f}."))
        for code, base in (("KSE100", 1000.0), ("OGTI", 300.0), ("BKTI", 450.0)):
            v = round(base + i, 2)
            out.append(EvidenceItem(id=f"MACRO-{code}-{d}", ticker=MACRO, source="psx_dps", kind="macro", date=d, value=v,
                                    text=f"{code} close on {d}: {v:.2f} points. Source: psx_dps."))
        if i % 5 == 0:
            obs = d - timedelta(days=1)
            out.append(EvidenceItem(id=f"MACRO-USDPKR-{obs}", ticker=MACRO, source="frankfurter_sbp", kind="macro", date=d, value=280.0 + i / 100,
                                    values={"age_days_at_item_date": 1.0},
                                    text=f"USD/PKR on {obs}: {280.0 + i / 100:.2f} PKR per USD. Observation date {obs}; visible from {d} (age at that date: 1 calendar days)."))
    if end >= date(2026, 8, 4):
        out.append(EvidenceItem(id="MACRO-BRENT-2026-08-03", ticker=MACRO, source="eia", kind="macro", date=date(2026, 8, 4), value=88.0,
                                values={"age_days_at_item_date": 1.0}, text="Brent on 2026-08-03: 88.0 USD per barrel. Observation date 2026-08-03; visible from 2026-08-04."))
    return out


def snapshot_items(end: date = LAST) -> list[EvidenceItem]:
    qual = [i for i in _items() if i.date <= end]
    t = tone(date(2026, 11, 10), date(2026, 11, 9), -1.25)
    return quant_items(end) + qual + ([t] if t.date <= end else [])


def make_store(tmp_path, end: date = LAST, extra=()) -> EvidenceStore:
    """The store as it would be built with data only up to `end` (snapshot items and signal store both cut there)."""
    _, signals, _ = build_store(tmp_path, extra=extra, end=end)
    return EvidenceStore(snapshot_items(end) + [i for i in extra if i.date <= end], signals, "synthetic", {"items_sha256": f"synthetic-{end}"})
