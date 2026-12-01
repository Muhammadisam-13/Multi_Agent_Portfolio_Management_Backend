"""Read-only access to a frozen snapshot. Holds no data source: it cannot fetch anything.

The API uses this (never a PriceSource), so a request can never reach the network. Every lookup takes an as_of and
returns only items dated on or before it; price rows are capped the same way.
"""

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pandas as pd

from app.data.quant.baserate import is_baserate
from app.evidence.snapshot import verify_snapshot
from app.schemas import MACRO, EvidenceItem


class SnapshotError(Exception):
    """No usable snapshot: the message says what to do (it becomes the API's 503 text)."""


def resolve_snapshot_folder(name: str, snapshots_dir: Path) -> Path:
    """The folder of the named snapshot, or of the newest one when `name` is empty."""
    snapshots_dir = Path(snapshots_dir)
    if name:
        folder = snapshots_dir / name
        if not (folder / "manifest.json").exists():
            raise SnapshotError(f"snapshot '{name}' is missing in {snapshots_dir}; build it with "
                                f"`python -m app.data.build_snapshot --name {name} ... --live` (prices come from the local cache)")
        return folder
    found = sorted(p.parent for p in snapshots_dir.glob("*/manifest.json")) if snapshots_dir.exists() else []
    if not found:
        raise SnapshotError(f"no snapshot in {snapshots_dir}: the data is not cached yet. Build one with "
                            f"`python -m app.data.build_snapshot --name <name> --tickers-file <file> --start <date> --end <date> --live`")
    newest = max(found, key=lambda p: json.loads((p / "manifest.json").read_text(encoding="utf-8")).get("created_utc", ""))
    return newest


@dataclass
class SnapshotReader:
    folder: Path
    manifest: dict
    items: list[EvidenceItem]

    @classmethod
    def load(cls, folder: Path) -> "SnapshotReader":
        folder = Path(folder)
        try:
            verify_snapshot(folder)
            manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
            lines = (folder / "items.jsonl").read_text(encoding="utf-8").splitlines()
            items = [EvidenceItem.model_validate_json(line) for line in lines if line.strip()]
        except (OSError, ValueError, KeyError) as exc:
            raise SnapshotError(f"snapshot {folder.name} cannot be used: {exc}") from exc
        return cls(folder, manifest, items)

    @property
    def name(self) -> str:
        return self.folder.name

    def latest_date(self) -> date | None:
        return max((i.date for i in self.items), default=None)

    def has_ticker(self, ticker: str) -> bool:
        return any(i.ticker == ticker for i in self.items)

    def prices(self, ticker: str, start: date | None = None, end: date | None = None, as_of: date | None = None) -> pd.DataFrame | None:
        """Raw price rows from the snapshot (oldest first), capped at as_of; None if the snapshot has no file for the ticker."""
        path = self.folder / "raw" / "prices" / f"{ticker}.csv"
        if not path.exists():
            return None
        df = pd.read_csv(path)
        df["date"] = pd.to_datetime(df["date"]).dt.date
        if as_of is not None:
            df = df[df["date"] <= as_of]
        if start is not None:
            df = df[df["date"] >= start]
        if end is not None:
            df = df[df["date"] <= end]
        return df.sort_values("date").reset_index(drop=True)

    def indicator_item(self, ticker: str, as_of: date) -> EvidenceItem | None:
        """The newest indicator item of the ticker dated on or before as_of."""
        c = [i for i in self.items if i.kind == "indicator" and not is_baserate(i) and i.ticker == ticker and i.date <= as_of]
        return max(c, key=lambda i: i.date, default=None)

    def qual_items(self, kinds: tuple[str, ...], as_of: date, ticker: str | None = None, include_market: bool = False,
                   limit: int = 20) -> list[EvidenceItem]:
        """Qualitative items (D29) of the given kinds, newest first, nothing dated after as_of. Own ticker only unless
        include_market; with no ticker, the market-level (MACRO) items."""
        wanted = {ticker, MACRO} if (ticker and include_market) else {ticker if ticker else MACRO}
        rows = [i for i in self.items if i.kind in kinds and i.date <= as_of and i.ticker in wanted]
        rows.sort(key=lambda i: (i.date, i.published_at.isoformat() if i.published_at else "", i.id), reverse=True)
        return [i.visible_on(as_of) for i in rows[:limit]]

    def has_qual(self) -> bool:
        return bool(self.manifest.get("qual", {}).get("included"))

    def macro_latest(self, as_of: date) -> list[EvidenceItem]:
        """For every macro series the newest item dated on or before as_of (id is MACRO-<KEY>-<observation date>)."""
        newest: dict[str, EvidenceItem] = {}
        for i in self.items:
            if i.ticker == MACRO and i.kind == "macro" and i.date <= as_of:
                key = i.id.split("-")[1]
                if key not in newest or i.date > newest[key].date or (i.date == newest[key].date and i.id > newest[key].id):
                    newest[key] = i
        return sorted(newest.values(), key=lambda i: i.id)
