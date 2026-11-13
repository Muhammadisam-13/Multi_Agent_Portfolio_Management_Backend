# Adapted from Multi_Agent_Portfolio_Management_Backend/mizan/retrieval/store.py (commit ac2b73f): the by-id lookup, the ticker count and the
# duplicate-id check of SnapshotStore, as a class of its own with ticker and date indexes and the numeric-field helpers the grounding checks need.
"""One index over evidence items, keyed by stable id, with ticker and date indexes (Prompt 5).

`EvidenceIndex` is used twice: by the store over everything in the frozen snapshot, and by the grounding checks of Prompt 7 over the items one
bundle showed (`EvidenceIndex.from_bundle`). Duplicate ids are an error. Order is always (date, id), so loading is deterministic.
"""

from bisect import bisect_right
from collections import defaultdict
from datetime import date
from typing import Iterable

from app.evidence.claims import item_dates, numeric_fields_of, text_numbers_of
from app.schemas import EvidenceBundle, EvidenceItem

_Date = date        # the method named `date` below would shadow the type inside the class body


class DuplicateEvidenceId(ValueError):
    pass


class UnknownEvidenceId(KeyError):
    pass


class EvidenceIndex:
    def __init__(self, items: Iterable[EvidenceItem]):
        by_id: dict[str, EvidenceItem] = {}
        for item in items:
            if item.id in by_id:
                raise DuplicateEvidenceId(f"duplicate evidence id: {item.id}")
            by_id[item.id] = item
        self._items = tuple(sorted(by_id.values(), key=lambda i: (i.date, i.id)))
        self._by_id = by_id
        self._by_ticker: dict[str, list[EvidenceItem]] = defaultdict(list)
        for item in self._items:
            self._by_ticker[item.ticker].append(item)
        self._dates = [i.date for i in self._items]

    @classmethod
    def from_bundle(cls, bundle: EvidenceBundle) -> "EvidenceIndex":
        return cls(bundle.items)

    # --- lookups used by the grounding checks -----------------------------------------
    def __len__(self) -> int:
        return len(self._items)

    def __iter__(self):
        return iter(self._items)

    def exists(self, item_id: str) -> bool:
        return item_id in self._by_id

    def get(self, item_id: str) -> EvidenceItem | None:
        return self._by_id.get(item_id)

    def _need(self, item_id: str) -> EvidenceItem:
        item = self._by_id.get(item_id)
        if item is None:
            raise UnknownEvidenceId(item_id)
        return item

    def date(self, item_id: str) -> _Date:
        return self._need(item_id).date

    def numeric_fields(self, item_id: str) -> dict[str, float]:
        """The item's own numbers: `value` and every entry of `values`. (Numbers written only in its text: `text_numbers`.)"""
        return numeric_fields_of(self._need(item_id))

    def text_numbers(self, item_id: str) -> list[float]:
        return text_numbers_of(self._need(item_id))

    def dates_of(self, item_id: str) -> dict[str, _Date]:
        return item_dates(self._need(item_id))

    # --- ticker and date indexes ------------------------------------------------------
    def ids(self) -> set[str]:
        return set(self._by_id)

    def tickers(self) -> set[str]:
        return set(self._by_ticker)

    def has_ticker(self, ticker: str) -> bool:
        return ticker in self._by_ticker

    def for_ticker(self, ticker: str, as_of: _Date | None = None) -> list[EvidenceItem]:
        """The ticker's items, oldest first, nothing dated after as_of."""
        rows = self._by_ticker.get(ticker, [])
        if as_of is None:
            return list(rows)
        dates = [i.date for i in rows]
        return rows[:bisect_right(dates, as_of)]

    def latest(self, ticker: str, kind: str, as_of: _Date) -> EvidenceItem | None:
        for item in reversed(self.for_ticker(ticker, as_of)):
            if item.kind == kind:
                return item
        return None

    def date_range(self) -> tuple[_Date, _Date] | None:
        return (self._dates[0], self._dates[-1]) if self._dates else None
