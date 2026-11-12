"""Small hand-made items and price series for the scoring and signal tests (Prompt 4b). Everything here can be read in full."""

from datetime import date, datetime, time

import pandas as pd

from app.data.quant.calendar import TradingCalendar
from app.schemas import MACRO, PKT, EvidenceItem


def at(day: date, hh: int, mm: int = 0) -> datetime:
    return datetime.combine(day, time(hh, mm), tzinfo=PKT)


def filing(ticker: str, day: date, period_end: date, ptype: str, eps: float, basis: str = "unconsolidated",
           cash_pct: float | None = None, stage: str | None = None, hh: int = 15) -> EvidenceItem:
    values = {"eps": eps}
    details = {"title": f"Financial results, {ptype} ({basis})", "title_class": "financial_results", "basis": basis,
               "period_end": period_end.isoformat(), "period_type": ptype, "time": f"{hh}:05:00"}
    if cash_pct is not None:
        values["dividend_cash_pct"] = cash_pct
        details["payout_stage"] = stage or "final"
    return EvidenceItem(id=f"{ticker}-RESULT-{day.isoformat()}-{period_end.strftime('%Y%m%d')}{ptype}-{basis.upper()}-{hh}0500",
                        ticker=ticker, source="psx_results", source_url="https://www.psx.com.pk/psx/announcement/financial-announcements",
                        kind="filing", date=day, text=f"{ticker} results {ptype}: EPS {eps}", value=eps, values=values, credibility=1.0,
                        published_at=at(day, hh, 5), details=details)


def ann(ticker: str, day: date, title: str, doc: str, hh: int = 10, category: str | None = None) -> EvidenceItem:
    return EvidenceItem(id=f"{ticker}-ANN-{doc}", ticker=ticker, source="psx_announcements",
                        source_url=f"https://dps.psx.com.pk/download/document/{doc}.pdf", kind="announcement", date=day,
                        text=f"{ticker} announcement on {day}: {title}.", credibility=0.95, published_at=at(day, hh), category=category,
                        details={"title": title, "title_class": "other", "time": f"{hh}:00 AM", "has_pdf": True,
                                 "fetched_utc": "2026-11-12T07:00:00+00:00"})


def news(ticker: str, day: date, title: str, digest: str, alias: str | None = None, snippet: str = "", hh: int = 9) -> EvidenceItem:
    body = title + (f" - {snippet}" if snippet else "")
    return EvidenceItem(id=f"{ticker}-NEWS-{digest}", ticker=ticker, source="dawn_business", source_url=f"https://www.dawn.com/news/{digest}",
                        kind="news", date=day, text=f"News (Dawn business RSS, {day}): {body}", credibility=0.7, published_at=at(day, hh),
                        matched_alias=alias if ticker != MACRO else None, details={"title": title, "feed": "https://www.dawn.com/feeds/business"})


def tone(day: date, obs: date, value: float, n: int = 40) -> EvidenceItem:
    return EvidenceItem(id=f"MACRO-TONE-PAKECON-{obs.isoformat()}", ticker=MACRO, source="gdelt_tone", source_url="https://www.gdeltproject.org/",
                        kind="tone", date=day, text=f"GDELT tone {value}", value=value, values={"tone": value, "articles": float(n)},
                        credibility=0.5, details={"query": '"Pakistan economy"', "observation_date": obs.isoformat(), "utc_day": True})


def bdays(start: str, end: str) -> list[date]:
    return list(pd.bdate_range(start, end).date)


def flat_series(days: list[date], level: float = 100.0) -> pd.Series:
    return pd.Series([level] * len(days), index=days, dtype=float)


def calendar(start: str = "2026-01-01", end: str = "2026-12-31") -> TradingCalendar:
    return TradingCalendar(bdays(start, end))


def make_settings(data_dir=None, **kw):
    """Settings without backend/.env, with data_dir in a fresh temporary folder (nothing touches the real cache)."""
    import tempfile
    from pathlib import Path

    from app.core.config import Settings
    return Settings(_env_file=None, data_dir=Path(data_dir or tempfile.mkdtemp(prefix="ft-signals-")), **kw)
