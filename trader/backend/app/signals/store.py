"""The signal store: data/cache/signals/<name>/ (git-ignored: it holds PSX titles and quotes). Written by app.signals.build, read by
the API. Holds no data source and no model: reading it can neither fetch nor call an LLM.

    manifest.json   counts, settings used, LLM usage, sha256 of every file
    events.jsonl    ScoredEvent per line (as_of independent)
    returns.jsonl   EventReturn per line (abnormal returns with their window end)
    tone.jsonl      GDELT tone items (EvidenceItem)
    calendar.json   PSX trading days used
    card_ids.json   {event key: card id}
"""

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path

from app.data.qual.scoring.models import ScoredEvent
from app.schemas import MACRO, EvidenceItem
from app.signals.cards import DailySummary, SignalCard, TopCard, attention, build_card
from app.signals.event_study import Calibration, EventReturn, calibration

FILES = ("events.jsonl", "returns.jsonl", "tone.jsonl", "calendar.json", "card_ids.json")


class SignalStoreError(Exception):
    """No usable signal store: the message says what to run (it becomes the API's 503 text)."""


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_store(folder: Path, events: list[ScoredEvent], returns: list[EventReturn], tone: list[EvidenceItem], trading_days: list[date],
                card_ids: dict[str, str], meta: dict) -> Path:
    folder = Path(folder)
    if folder.exists():
        raise FileExistsError(f"{folder} already exists (stores are never overwritten; pick a new --name)")
    folder.mkdir(parents=True)
    (folder / "events.jsonl").write_text("".join(e.model_dump_json() + "\n" for e in events), encoding="utf-8")
    (folder / "returns.jsonl").write_text("".join(r.model_dump_json() + "\n" for r in returns), encoding="utf-8")
    (folder / "tone.jsonl").write_text("".join(t.model_dump_json() + "\n" for t in tone), encoding="utf-8")
    (folder / "calendar.json").write_text(json.dumps([d.isoformat() for d in trading_days]), encoding="utf-8")
    (folder / "card_ids.json").write_text(json.dumps({e.key: card_ids[e.key] for e in events}, indent=0, sort_keys=True), encoding="utf-8")
    manifest = {**meta, "files": {f: _sha(folder / f) for f in FILES}}
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2, default=str), encoding="utf-8")
    return folder


def resolve_store(name: str, root: Path) -> Path:
    root = Path(root)
    if name:
        folder = root / name
        if not (folder / "manifest.json").exists():
            raise SignalStoreError(f"signal store '{name}' is missing in {root}; build it with `python -m app.signals.build --name {name} ...`")
        return folder
    found = sorted(p.parent for p in root.glob("*/manifest.json")) if root.exists() else []
    if not found:
        raise SignalStoreError(f"no signal store in {root}: build one with `python -m app.signals.build --name <name> --tickers-file "
                               f"app/data/universe.json --start 2016-01-01 --end <date>` (cache only)")
    return max(found, key=lambda p: json.loads((p / "manifest.json").read_text(encoding="utf-8")).get("created_utc", ""))


@dataclass
class SignalStore:
    folder: Path
    manifest: dict
    events: list[ScoredEvent]
    returns: list[EventReturn]
    tone: list[EvidenceItem]
    trading_days: list[date]
    card_ids: dict[str, str]
    _cal: dict = field(default_factory=dict, repr=False)

    @classmethod
    def load(cls, folder: Path) -> "SignalStore":
        folder = Path(folder)
        try:
            manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
            for f, h in manifest["files"].items():
                if _sha(folder / f) != h:
                    raise ValueError(f"{f} does not match its manifest hash (edited or damaged)")
            lines = lambda f: [ln for ln in (folder / f).read_text(encoding="utf-8").splitlines() if ln.strip()]   # noqa: E731
            return cls(folder, manifest, [ScoredEvent.model_validate_json(x) for x in lines("events.jsonl")],
                       [EventReturn.model_validate_json(x) for x in lines("returns.jsonl")],
                       [EvidenceItem.model_validate_json(x) for x in lines("tone.jsonl")],
                       [date.fromisoformat(d) for d in json.loads((folder / "calendar.json").read_text(encoding="utf-8"))],
                       json.loads((folder / "card_ids.json").read_text(encoding="utf-8")))
        except (OSError, ValueError, KeyError) as exc:
            raise SignalStoreError(f"signal store {folder.name} cannot be used: {exc}") from exc

    @property
    def name(self) -> str:
        return self.folder.name

    @property
    def min_cases(self) -> int:
        return int(self.manifest.get("settings", {}).get("signals_min_cases", 20))

    @property
    def half_lives(self) -> dict[str, float]:
        return self.manifest.get("settings", {}).get("qual_half_life_days", {})

    def latest_date(self) -> date | None:
        return max((e.date for e in self.events), default=None)

    def tickers(self) -> set[str]:
        return set(self.manifest.get("tickers", [])) | {e.ticker for e in self.events}

    def calibration(self, as_of: date) -> Calibration:
        if as_of not in self._cal:
            draws = int(self.manifest.get("settings", {}).get("signals_bootstrap_draws", 2000))
            self._cal[as_of] = calibration(self.returns, as_of, self.min_cases, draws)
        return self._cal[as_of]

    def cards(self, ticker: str, as_of: date, limit: int = 50, include_repeats: bool = False, lookback_days: int | None = None) -> list[SignalCard]:
        """Cards of `ticker` (or MACRO) dated on or before as_of, newest first."""
        cal = self.calibration(as_of)
        evs = [e for e in self.events if e.ticker == ticker and e.date <= as_of and (include_repeats or e.novelty > 0)
               and (lookback_days is None or (as_of - e.date).days <= lookback_days)]
        evs.sort(key=lambda e: (e.date, e.published_at.isoformat() if e.published_at else "", e.key), reverse=True)
        return [build_card(e, self.card_ids[e.key], as_of, cal, self.half_lives) for e in evs[:limit]]

    def summary(self, ticker: str, as_of: date, lookback_days: int = 90) -> DailySummary:
        own = self.cards(ticker, as_of, limit=100000, lookback_days=lookback_days)
        market = self.cards(MACRO, as_of, limit=100000, lookback_days=lookback_days)
        score = sum(c.direction * c.magnitude * c.weight for c in own)
        wsum = sum(c.weight for c in own)
        # attention counts each item on its EFFECTIVE day (weekend items on the next trading day; after-close items the next day),
        # so the day's count and its baseline use only trading days and never an item that was not yet tradable
        counts: dict[date, set[str]] = {}
        for e in self.events:
            if e.ticker == ticker and e.date <= as_of and e.effective_day <= as_of:
                counts.setdefault(e.effective_day, set()).add(e.source_item_id)
        daily = {d: len(s) for d, s in counts.items()}
        n_today, z, note = attention(daily, self.trading_days, as_of)
        todays = [c.direction for c in own if c.date == as_of]
        tone = [t for t in self.tone if t.ticker == MACRO and t.id.startswith("MACRO-TONE-PAKECON-") and t.date <= as_of]
        newest = max(tone, key=lambda t: (t.date, t.id), default=None)
        notes = ["MACRO cards are reported apart and are not in qual_score",
                 "qual_score adds direction x magnitude x relevance x credibility x novelty x decay, lowered by scorer disagreement",
                 "items published after the close cutoff on as_of are counted but can only be traded at the next close (effective_day)"]
        if newest is None:
            notes.append("no GDELT tone for Pakistan on or before as_of in this store")
        top = sorted(own, key=lambda c: (-c.weight, c.id))[:5]
        return DailySummary(
            ticker=ticker, as_of=as_of, qual_score=round(score, 4), cards_used=len(own), attention_count=n_today, attention_z=z,
            attention_flag=bool(z is not None and z > 2), attention_note=note,
            disagreement=round(sum(c.disagreement * c.weight for c in own) / wsum, 4) if wsum > 0 else None,
            direction_spread=round((max(todays) - min(todays)) / 2, 4) if len(todays) >= 2 else None,
            gdelt_tone_pakistan=None if newest is None else {"id": newest.id, "date": newest.date.isoformat(), "tone": newest.value,
                                                            "articles": (newest.values or {}).get("articles"),
                                                            "observation_date": (newest.details or {}).get("observation_date"),
                                                            "source": "The GDELT Project (https://www.gdeltproject.org/)"},
            market_cards=len(market), market_score=round(sum(c.direction * c.magnitude * c.weight for c in market), 4),
            top_cards=[TopCard(id=c.id, event_type=c.event_type, date=c.date, weight=c.weight, direction=c.direction, magnitude=c.magnitude,
                               summary=c.summary) for c in top], notes=notes)


@lru_cache(maxsize=4)
def _cached_load(folder: str, stamp: int) -> SignalStore:
    return SignalStore.load(Path(folder))


def load_store(name: str, root: Path) -> SignalStore:
    folder = resolve_store(name, root)
    return _cached_load(str(folder), (folder / "manifest.json").stat().st_mtime_ns)
