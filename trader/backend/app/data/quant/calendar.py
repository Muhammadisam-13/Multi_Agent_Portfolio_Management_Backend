"""PSX trading calendar built from the dates we actually have, and the "as known after the close" rule for global data.

`as_of = D` means: after the PSX close on D (Pakistan time). A PSX price dated D is therefore visible at as_of D. A US
market value for day D is only known after the PSX session of D is over (the US closes about 01:00 Pakistan time on
D+1), so the first PSX session that can use it is the next trading day after D. `next_trading_day_after` finds it.

The calendar is the union of the trading dates in the cached stock histories, so it knows PSX holidays inside the
cached range. Past the last known date (or with no data) it falls back to the next weekday; that can only ever date an
item on a day PSX is closed, and no as_of is ever a closed day, so nothing becomes visible too early.
"""

from bisect import bisect_right
from datetime import date, datetime, timedelta, timezone

PKT = timezone(timedelta(hours=5))   # Pakistan has no daylight saving time


def pkt_today(now: datetime | None = None) -> date:
    return (now or datetime.now(timezone.utc)).astimezone(PKT).date()


class TradingCalendar:
    def __init__(self, days: set[date] | list[date] = ()):
        self.days: list[date] = sorted(set(days))

    @classmethod
    def from_frames(cls, frames) -> "TradingCalendar":
        """Union of the `date` columns of price DataFrames."""
        days: set[date] = set()
        for df in frames:
            days.update(df["date"])
        return cls(days)

    def next_trading_day_after(self, d: date) -> date:
        """The first PSX trading day strictly after `d`."""
        i = bisect_right(self.days, d)
        if i < len(self.days):
            return self.days[i]
        return next_weekday_after(d)

    def advance(self, d: date, n: int) -> date:
        """`n` trading days strictly after d (n=1 is next_trading_day_after); n=0 returns d."""
        for _ in range(n):
            d = self.next_trading_day_after(d)
        return d


def next_weekday_after(d: date) -> date:
    d += timedelta(days=1)
    while d.weekday() >= 5:      # Saturday, Sunday
        d += timedelta(days=1)
    return d
