# Copied from Multi_Agent_Portfolio_Management_Backend/mizan/fetcher/cache.py (commit ac2b73f), adapted:
# FetchConfig -> app.core.config.Settings plus an explicit `live` flag, the file suffix is a parameter (".json" for API
# answers), the metadata file is <stamp>.meta.json, imports.
"""Local page cache under data/cache/ (git-ignored).

Each fetched page is kept as <cache_dir>/<namespace>/<UTC timestamp><suffix> next to a small .meta.json file recording
the URL and fetch time. Pages are never overwritten, so older copies stay available for audit. Only pages that passed
validation are stored.
"""

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from app.core.config import Settings
from app.data.fetch.errors import CacheMiss, FetchError

STAMP = "%Y%m%dT%H%M%SZ"


@dataclass(frozen=True)
class CachedPage:
    text: str
    url: str
    fetched_utc: datetime
    path: Path


class PageCache:
    def __init__(self, root: Path, suffix: str = ".html"):
        self.root = Path(root)
        self.suffix = suffix

    def latest(self, namespace: str) -> CachedPage | None:
        folder = self.root / namespace
        pages = sorted(p for p in folder.glob(f"*{self.suffix}") if not p.name.endswith(".meta.json")) if folder.exists() else []
        if not pages:
            return None
        path = pages[-1]
        meta = json.loads(path.with_name(path.stem + ".meta.json").read_text(encoding="utf-8"))
        return CachedPage(
            text=path.read_text(encoding="utf-8"),
            url=meta["url"],
            fetched_utc=datetime.fromisoformat(meta["fetched_utc"]),
            path=path,
        )

    def copies(self, namespace_glob: str) -> list[CachedPage]:
        """Every cached copy in every namespace folder matching the glob (e.g. "announcements/OGDC_*"), oldest fetch first.
        Prompt 4b: history is the union of all copies (backfill windows and daily windows), like the news feed (D29)."""
        out = []
        for folder in sorted(p for p in self.root.glob(namespace_glob) if p.is_dir()):
            for path in sorted(p for p in folder.glob(f"*{self.suffix}") if not p.name.endswith(".meta.json")):
                meta = json.loads(path.with_name(path.stem + ".meta.json").read_text(encoding="utf-8"))
                out.append(CachedPage(path.read_text(encoding="utf-8"), meta["url"], datetime.fromisoformat(meta["fetched_utc"]), path))
        return sorted(out, key=lambda p: (p.fetched_utc, str(p.path)))

    def put(self, namespace: str, text: str, url: str, fetched_utc: datetime) -> CachedPage:
        folder = self.root / namespace
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{fetched_utc.strftime(STAMP)}{self.suffix}"
        path.write_text(text, encoding="utf-8")
        path.with_name(path.stem + ".meta.json").write_text(
            json.dumps({"url": url, "fetched_utc": fetched_utc.isoformat()}), encoding="utf-8")
        return CachedPage(text, url, fetched_utc, path)


def load_cached(namespace: str, source: str, settings: Settings, live: bool, cache: PageCache,
                fetch: Callable[[], str], validate: Callable[[str], object],
                now: datetime | None = None, max_age_hours: float | None = None) -> tuple[CachedPage, str | None]:
    """Return (page, warning). Uses the cache unless live fetching is on and the copy is stale.

    `max_age_hours` overrides FETCH_MAX_AGE_HOURS for this call (Prompt 4b: a closed past window, e.g. last year's announcements,
    passes float("inf") so a cached copy is never fetched again).

    - live off: the newest cached copy, or CacheMiss if there is none.
    - live on, fresh copy cached: the cached copy (no request).
    - live on, no/stale copy: fetch() it, run validate() (raises if the structure changed), then cache it. If the fetch
      fails but an older copy exists, that copy is returned with a warning saying so; with no older copy the error
      propagates.

    A first fetch that is refused (BlockedError) is never swallowed; callers decide what to do with the warning.
    """
    now = now or datetime.now(timezone.utc)
    cached = cache.latest(namespace)

    if not live:
        if cached is None:
            raise CacheMiss(f"nothing cached for '{namespace}' and live fetching is off")
        return cached, None

    max_age = settings.fetch_max_age_hours if max_age_hours is None else max_age_hours
    if cached is not None and (max_age == float("inf") or now - cached.fetched_utc <= timedelta(hours=max_age)):
        return cached, None

    try:
        text = fetch()
        validate(text)
    except FetchError as exc:
        if cached is None:
            raise
        return cached, (f"live fetch of '{namespace}' failed ({type(exc).__name__}: {exc}); "
                        f"using cached copy from {cached.fetched_utc.isoformat()}")
    return cache.put(namespace, text, source, now), None
