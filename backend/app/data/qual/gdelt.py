"""GDELT DOC 2.0 API: daily average tone and article counts -> EvidenceItems of kind "tone" (D29).

Terms (gdeltproject.org/about.html, read 2026-11-12): free for any use, redistribution allowed, but any use must cite the GDELT
Project and link its website: every item's text carries that citation. The API only covers the last 3 months, so a longer
window is clipped (and says so). `mode=timelinetone` gives the average tone of matching coverage per step, `mode=timelinevolraw`
the number of matching articles per step; for spans over a week the step is one day (we always ask for more than a week and cut
the days we need). Both are requested per query, 5 s apart through the shared polite client.

As-of rule (D23): a GDELT day is a UTC day, which ends at 05:00 Pakistan time the next morning, and the PSX session of that day is
long over; so the value for UTC day D is only known after the PSX close on D and is dated the NEXT PSX trading day after D. A day
that was not complete when the response was fetched is dropped.

Queries are fixed text, kept in the item details so they can be audited. MACRO queries: "Pakistan economy", "State Bank of
Pakistan", "IMF Pakistan" (all as exact phrases); per ticker: the first alias of the universe file as an exact phrase.
"""

import json
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

from app.core.config import Settings
from app.data.fetch.cache import PageCache, load_cached
from app.data.fetch.client import PoliteClient
from app.data.fetch.errors import BlockedError, CacheMiss, FetchError, StructureChangedError
from app.data.qual.registry import CITATION
from app.data.quant.calendar import TradingCalendar
from app.data.tickers import Universe
from app.schemas import MACRO, EvidenceItem

API = "https://api.gdeltproject.org/api/v2/doc/doc"
SOURCE = "gdelt_tone"
MAX_SPAN_DAYS = 88            # the API covers the last 3 months
MACRO_QUERIES = {"PAKECON": '"Pakistan economy"', "SBP": '"State Bank of Pakistan"', "IMFPAK": '"IMF Pakistan"'}


@dataclass(frozen=True)
class ToneQuery:
    ticker: str          # MACRO or a symbol
    key: str             # id part, e.g. PAKECON or CO
    query: str           # exactly what is sent


@dataclass
class ToneOut:
    items: list[EvidenceItem] = field(default_factory=list)
    status: dict[str, str] = field(default_factory=dict)       # "<ticker>:<key>" -> ok (n days) / reason
    warnings: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    blocked: str | None = None                                  # set when the API refused a request: nothing more was asked


def queries_for(universe: Universe, tickers: list[str]) -> list[ToneQuery]:
    out = [ToneQuery(MACRO, k, q) for k, q in MACRO_QUERIES.items()]
    for t in tickers:
        info = universe.get(t)
        if info is None:
            continue
        name = info.aliases[0] if info.aliases else info.company_name
        out.append(ToneQuery(info.ticker, "CO", '"' + name.replace("&", "and").replace('"', "") + '"'))
    return out


def api_url(query: str, mode: str, start: datetime, end: datetime) -> str:
    params = {"query": query, "mode": mode, "format": "json",
              "startdatetime": start.strftime("%Y%m%d%H%M%S"), "enddatetime": end.strftime("%Y%m%d%H%M%S")}
    return f"{API}?{urlencode(params)}"


def parse_timeline(text: str) -> list[tuple[datetime, float]]:
    """[(UTC step start, value)] from a timeline answer. An empty answer (no matching articles) is an empty list."""
    if not text.strip():
        return []
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise StructureChangedError(f"GDELT answer is not JSON: {text[:120]!r}") from exc
    if not isinstance(data, dict) or "timeline" not in data:
        if isinstance(data, dict) and not data:
            return []
        raise StructureChangedError("GDELT answer has no 'timeline'")
    out = []
    for series in data["timeline"] or []:
        for p in series.get("data", []):
            try:
                when = datetime.strptime(p["date"], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
                out.append((when, float(p["value"])))
            except (KeyError, ValueError, TypeError) as exc:
                raise StructureChangedError(f"GDELT timeline point unreadable: {p!r}") from exc
    return sorted(out)


def daily(tone: list[tuple[datetime, float]], counts: list[tuple[datetime, float]]) -> dict[date, tuple[float, int]]:
    """{UTC day: (tone, articles)}. Steps inside a day are combined weighted by their article counts; a day with
    no articles has no tone and is left out."""
    cnt = {w: c for w, c in counts}
    per_day: dict[date, list[tuple[float, float]]] = {}
    for when, t in tone:
        c = cnt.get(when)
        per_day.setdefault(when.date(), []).append((t, c if c is not None else 1.0))
    out = {}
    for d, pts in per_day.items():
        total = sum(c for _, c in pts)
        if total <= 0:
            continue
        out[d] = (sum(t * c for t, c in pts) / total, int(round(sum(c for _, c in pts if c is not None))))
    return out


class GdeltTone:
    name = SOURCE

    def __init__(self, settings: Settings, client: PoliteClient, cache_root: Path, live: bool, universe: Universe,
                 calendar: TradingCalendar | None = None, now: datetime | None = None):
        self.now = now
        self.settings, self.client, self.live, self.universe = settings, client, live, universe
        self.cache = PageCache(Path(cache_root) / "gdelt", suffix=".json")
        self.calendar = calendar or TradingCalendar()

    def collect(self, tickers: list[str], start: date, end: date) -> ToneOut:
        out = ToneOut()
        today = (self.now or datetime.now(timezone.utc)).date()
        # the item for UTC day D is dated after D, so observations are needed from start - 7 days to end
        obs_start, obs_end = start - timedelta(days=7), end
        fetch_start = max(obs_start, today - timedelta(days=MAX_SPAN_DAYS))
        if fetch_start > obs_start and self.live:
            out.warnings.append(f"GDELT covers only the last {MAX_SPAN_DAYS} days: observations before {fetch_start} are not available")
        for q in queries_for(self.universe, tickers):
            tag = f"{q.ticker}:{q.key}"
            try:
                days, fetched = self._series(q, obs_start, obs_end, fetch_start)
            except BlockedError as exc:                         # keep what we have, ask for nothing more
                out.status[tag] = f"refused: {exc}"
                out.blocked = str(exc)
                break
            except CacheMiss as exc:
                out.missing.append(f"gdelt {tag}: {exc}")
                out.status[tag] = "not cached"
                continue
            except FetchError as exc:
                out.status[tag] = f"failed: {type(exc).__name__}: {exc}"
                continue
            made = 0
            for d, (tone, n) in sorted(days.items()):
                if d >= fetched.date() or d < obs_start:       # an unfinished UTC day is dropped
                    continue
                visible = self.calendar.next_trading_day_after(d)
                if not start <= visible <= end:
                    continue
                out.items.append(self._item(q, d, visible, tone, n))
                made += 1
            out.status[tag] = f"ok ({len(days)} days with articles, {made} items)" if days else "ok (no matching articles in the window)"
        return out

    def _get(self, url: str) -> str:
        """One GDELT request, with a wider gap than the other sources: the shared throttle is raised for this call only."""
        throttle = getattr(self.client, "throttle", None)
        if throttle is None:
            return self.client.get_text(url)
        keep = throttle.min_interval_s
        throttle.min_interval_s = max(keep, self.settings.gdelt_min_interval_s)
        try:
            return self.client.get_text(url)
        finally:
            throttle.min_interval_s = keep

    def _series(self, q: ToneQuery, obs_start: date, obs_end: date, fetch_start: date) -> tuple[dict, datetime]:
        s_dt = datetime.combine(fetch_start, datetime.min.time(), tzinfo=timezone.utc)
        e_dt = datetime.combine(obs_end, datetime.max.time().replace(microsecond=0), tzinfo=timezone.utc)
        if e_dt - s_dt < timedelta(days=8):                      # shorter spans come back in 15-minute or hourly steps
            s_dt = e_dt - timedelta(days=8)
        pages = {}
        for mode in ("timelinetone", "timelinevolraw"):
            url = api_url(q.query, mode, s_dt, e_dt)
            ns = f"{q.ticker}_{q.key}_{mode}_{obs_start}_{obs_end}"
            page, _ = load_cached(ns, url, self.settings, self.live, self.cache,
                                  fetch=lambda u=url: self._get(u), validate=parse_timeline, now=self.now)
            pages[mode] = page
        tone = parse_timeline(pages["timelinetone"].text)
        counts = parse_timeline(pages["timelinevolraw"].text)
        return daily(tone, counts), min(p.fetched_utc for p in pages.values())

    def _item(self, q: ToneQuery, obs: date, visible: date, tone: float, n: int) -> EvidenceItem:
        who = "Pakistan-related coverage" if q.ticker == MACRO else f"coverage naming {q.query.strip(chr(34))}"
        text = (f"GDELT average tone of {who} (query {q.query}) on UTC day {obs.isoformat()}: {tone:+.2f} over {n} articles "
                f"(lower is more negative). Known only after that day, so dated {visible.isoformat()}. {CITATION}.")
        return EvidenceItem(id=f"{q.ticker}-TONE-{q.key}-{obs.isoformat()}", ticker=q.ticker, source=SOURCE,
                            source_url="https://www.gdeltproject.org/", kind="tone", date=visible, text=text, value=round(tone, 4),
                            values={"tone": round(tone, 4), "articles": float(n)}, credibility=0.5,
                            details={"query": q.query, "observation_date": obs.isoformat(), "utc_day": True})
