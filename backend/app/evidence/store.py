# Adapted from Multi_Agent_Portfolio_Management_Backend/mizan/retrieval/store.py (commit ac2b73f): a verified snapshot loaded once and queried by
# ticker, date and id. Changes: our SnapshotReader does the verified loading (it replaces SnapshotStore.load), the signal store is added (cards are
# built at read time for an as_of, never stored), derived items (price context, daily summary) can be rebuilt from their ids, and `get(id, as_of)`
# keeps the "a later item counts as not found" rule.
"""The evidence store: the frozen snapshot's items plus the signal store, behind one lookup by id.

Nothing here fetches or calls a model. Loading is deterministic: the same snapshot and signal store give the same index and the same
`fingerprint`. Cards (`QS-...`), the daily summary (`QSUM-...`) and the price context (`...-PXCTX-...`) depend on the as_of they are read for,
so they are not stored in the index: the store knows their ids and builds them on request (`get(id, as_of)`), exactly as `build_bundle` does.
"""

import hashlib
import re
from datetime import date
from pathlib import Path
from typing import Sequence

from app.core.config import Settings
from app.evidence.index import DuplicateEvidenceId, EvidenceIndex
from app.evidence.reader import SnapshotError, SnapshotReader, resolve_snapshot_folder
from app.schemas import MACRO, EvidenceItem
from app.signals.cards import build_card, card_to_item, summary_to_item
from app.signals.store import SignalStore, SignalStoreError, load_store

SUMMARY_ID = re.compile(r"^QSUM-PSX-([A-Z0-9]+)-(\d{4})(\d{2})(\d{2})$")
PRICE_CONTEXT_ID = re.compile(r"^([A-Z0-9]+)-PXCTX-(\d{4}-\d{2}-\d{2})-(\d+)D$")


class EvidenceStoreError(Exception):
    """The snapshot or the signal store cannot be used; the message says what to do (it becomes the API's 503 text)."""


class EvidenceStore:
    def __init__(self, items: Sequence[EvidenceItem], signals: SignalStore, snapshot_name: str = "", manifest: dict | None = None,
                 summary_lookback_days: int = 30):
        self.summary_lookback_days = summary_lookback_days
        self.index = EvidenceIndex(items)
        self.signals = signals
        self.snapshot_name = snapshot_name
        self.manifest = manifest or {}
        self._events_by_card: dict = {}
        for event in signals.events:
            card_id = signals.card_ids.get(event.key)
            if card_id is None:
                continue
            if card_id in self._events_by_card or self.index.exists(card_id):
                raise DuplicateEvidenceId(f"duplicate evidence id: {card_id} (a signal card id is also in use elsewhere)")
            self._events_by_card[card_id] = event
        self._macro: dict[str, list[EvidenceItem]] = {}
        for item in self.index.for_ticker(MACRO):
            if item.kind == "macro":
                self._macro.setdefault(item.id.split("-")[1], []).append(item)

    @classmethod
    def load(cls, settings: Settings) -> "EvidenceStore":
        try:
            folder = resolve_snapshot_folder(settings.snapshot_name, settings.data_dir / "snapshots")
            reader = SnapshotReader.load(folder)
        except SnapshotError as exc:
            raise EvidenceStoreError(str(exc)) from exc
        try:
            signals = load_store(settings.signals_store, settings.data_dir / "cache" / "signals")
        except SignalStoreError as exc:
            raise EvidenceStoreError(str(exc)) from exc
        try:
            return cls(reader.items, signals, reader.name, reader.manifest, settings.bundle_window_days)
        except DuplicateEvidenceId as exc:
            raise EvidenceStoreError(f"snapshot {reader.name} and signal store {signals.name} cannot be used together: {exc}") from exc

    # --- what the store holds -----------------------------------------------------------
    @property
    def fingerprint(self) -> str:
        """Identifies what was loaded: the snapshot's item hash and the signal store's file hashes."""
        h = hashlib.sha256()
        h.update(str(self.manifest.get("items_sha256", len(self.index))).encode())
        for name, digest in sorted(self.signals.manifest.get("files", {}).items()):
            h.update(f"{name}:{digest}".encode())
        return h.hexdigest()[:16]

    def latest_date(self) -> date | None:
        rng = self.index.date_range()
        return rng[1] if rng else None

    def has_ticker(self, ticker: str) -> bool:
        return self.index.has_ticker(ticker)

    def macro_latest(self, as_of: date) -> list[EvidenceItem]:
        """For every macro series the newest item dated on or before as_of, in series-name order."""
        out = []
        for key in sorted(self._macro):
            rows = [i for i in self._macro[key] if i.date <= as_of]
            if rows:
                out.append(max(rows, key=lambda i: (i.date, i.id)))
        return out

    # --- lookup by id -------------------------------------------------------------------
    def exists(self, item_id: str) -> bool:
        return (self.index.exists(item_id) or item_id in self._events_by_card or bool(SUMMARY_ID.match(item_id))
                or bool(PRICE_CONTEXT_ID.match(item_id)))

    def get(self, item_id: str, as_of: date | None = None) -> EvidenceItem | None:
        """The item with this id as it was visible on `as_of`; None when the id is unknown or the item is dated after as_of.

        Cards depend on the date they are read for (expected move, decay, sources): without `as_of` a card is read as of its own date, the first day
        it could be seen. Derived items (summary, price context) carry their date in the id and are rebuilt for it.
        """
        item = self.index.get(item_id)
        if item is not None:
            return item if as_of is None else (item.visible_on(as_of) if item.date <= as_of else None)
        event = self._events_by_card.get(item_id)
        if event is not None:
            at = as_of or event.date
            if event.date > at:
                return None
            return card_to_item(build_card(event, item_id, at, self.signals.calibration(at), self.signals.half_lives))
        m = SUMMARY_ID.match(item_id)
        if m:
            day = date(int(m.group(2)), int(m.group(3)), int(m.group(4)))
            if (as_of is not None and day > as_of) or m.group(1) not in self.signals.tickers():
                return None
            return summary_to_item(self.signals.summary(m.group(1), day, self.summary_lookback_days))
        m = PRICE_CONTEXT_ID.match(item_id)
        if m:
            from app.evidence.bundle import price_context_item        # imported here: bundle.py imports this module

            day = date.fromisoformat(m.group(2))
            if as_of is not None and day > as_of:
                return None
            item = price_context_item(self, m.group(1), day, int(m.group(3)))
            return item if item is not None and item.id == item_id else None
        return None
