"""Scorer (a): direction and magnitude from NUMBERS, not words (Prompt 4b). Assumptions are in docs/decisions.md (D30).

Results (PSX results table, `kind="filing"`). PSX periods are cumulative within the fiscal year (IQ 3 months, HYR 6, IIIQ 9, YR 12;
checked on the cached table 2026-11-12: e.g. HBL 22.87 at HYR, 36.84 at IIIQ). Two comparisons, each only against filings dated
BEFORE this one (no look-ahead), same basis (consolidated with consolidated; unconsolidated and "unspecified" together, an assumption):
  1. year-ago: the same cumulative period one year earlier (preferred: no seasonality). Rare, the table holds about six months.
  2. run-rate: this quarter alone (cumulative minus the previous cumulative of the same fiscal year; IQ is itself) against the average
     quarter of the previous cumulative figure (or the previous full year / 4 for a new fiscal year's IQ).
EPS is used, never profit after tax (its unit differs between rows of the PSX table). A comparison across an inferred corporate
action (split or bonus between the two dates) is not made. No comparison possible: the scorer ABSTAINS (direction None).
"Beat" / "miss" are against the company's own earlier figures: no analyst consensus is available from a free source.

Dividends and bonus issues: the payout percentage is of face value, assumed Rs 10 (PSX shows none), so cash per share = pct / 10.
Yield = that amount / the last close strictly before the announcement day (the price a reader had). Direction from the change
against the previous payout of the same stage (final with final, interim with interim) before this one; magnitude from the yield.
Bonus shares: magnitude from the percentage; no direction (no comparison is meaningful without the share count).
"""

from dataclasses import dataclass, field
from datetime import date

import pandas as pd

from app.schemas import EvidenceItem

FACE_VALUE_RS = 10.0                                   # assumed (D29): PSX's table shows percentages of face value only
MONTHS = {"IQ": 3, "HYR": 6, "IIIQ": 9, "YR": 12}


@dataclass(frozen=True)
class NumberScore:
    direction: float | None
    magnitude: int | None
    outcome: str | None                  # results: beat / miss / inline / None; dividends: raised / same / cut / None
    detail: str
    numbers: dict[str, float] = field(default_factory=dict)
    flags: tuple[str, ...] = ()


def direction_from_change(c: float) -> float:
    """Relative change -> direction. Thresholds are assumptions (D30): +-3 % is 'in line', +-10 % a full step."""
    if c >= 0.10:
        return 1.0
    if c >= 0.03:
        return 0.5
    if c > -0.03:
        return 0.0
    if c > -0.10:
        return -0.5
    return -1.0


def magnitude_from_change(c: float) -> int:
    a = abs(c)
    return 1 if a < 0.10 else 2 if a < 0.30 else 3


def rel_change(new: float, old: float) -> float | None:
    return None if abs(old) < 0.01 else (new - old) / abs(old)


def _basis_group(basis: str | None) -> str:
    return "consolidated" if basis == "consolidated" else "standalone"


@dataclass(frozen=True)
class Filing:
    item_id: str
    day: date
    period_end: date
    period_type: str
    basis: str
    eps: float

    @property
    def fiscal_start(self) -> tuple[int, int]:
        m = self.period_end.year * 12 + self.period_end.month - MONTHS[self.period_type]   # month index before the FY's first month
        return divmod(m, 12)


def filing_of(item: EvidenceItem) -> Filing | None:
    d, v = item.details or {}, item.values or {}
    if item.kind != "filing" or "eps" not in v or d.get("period_type") not in MONTHS or not d.get("period_end"):
        return None
    return Filing(item.id, item.date, date.fromisoformat(str(d["period_end"])), str(d["period_type"]), str(d.get("basis")), float(v["eps"]))


def _break_between(breaks: list[date], a: date, b: date) -> bool:
    lo, hi = min(a, b), max(a, b)
    return any(lo < x <= hi for x in breaks)


def score_results(item: EvidenceItem, earlier: list[EvidenceItem], breaks: list[date] = ()) -> NumberScore:
    """`earlier`: the ticker's filings dated strictly before `item` (the caller guarantees it; checked again here)."""
    f = filing_of(item)
    if f is None:
        return NumberScore(None, None, None, "no EPS or period in the filing: no numbers to score", flags=("no_eps",))
    group = _basis_group(f.basis)
    prior = [p for p in (filing_of(e) for e in earlier) if p and p.day < f.day and _basis_group(p.basis) == group]
    nums: dict[str, float] = {"eps": f.eps}
    flags: list[str] = []

    def usable(p: Filing) -> bool:
        if _break_between(list(breaks), p.day, f.day):
            flags.append("comparison_skipped_corporate_action")
            return False
        return True

    def year_before(a: date, b: date) -> bool:
        return (a.year + 1, a.month) == (b.year, b.month)          # period ends are month ends: compare year and month

    yoy = next((p for p in sorted(prior, key=lambda p: p.day, reverse=True) if p.period_type == f.period_type
                and year_before(p.period_end, f.period_end) and usable(p)), None)
    if yoy is not None and (c := rel_change(f.eps, yoy.eps)) is not None:
        nums.update(eps_year_ago=yoy.eps, eps_change_vs_year_ago=round(c, 4))
        d = direction_from_change(c)
        return NumberScore(d, magnitude_from_change(c), _outcome(d),
                           f"EPS Rs {f.eps:.2f} vs Rs {yoy.eps:.2f} for the same period a year earlier ({c:+.1%})", nums, tuple(flags))

    m = MONTHS[f.period_type]
    same_fy = [p for p in prior if p.fiscal_start == f.fiscal_start and MONTHS[p.period_type] == m - 3]
    if f.period_type == "IQ":
        prev_fy = [p for p in prior if p.period_type == "YR" and p.period_end.year * 12 + p.period_end.month
                   == f.period_end.year * 12 + f.period_end.month - 3]
        base, q_alone, label = (prev_fy[-1], f.eps, "previous full year / 4") if prev_fy else (None, None, "")
        avg = base.eps / 4 if base else None
    elif same_fy:
        base = sorted(same_fy, key=lambda p: p.day)[-1]
        q_alone, avg, label = f.eps - base.eps, base.eps / ((m - 3) / 3), f"average quarter of the {MONTHS[base.period_type]}-month figure"
    else:
        base = q_alone = avg = None
        label = ""
    if base is not None and usable(base) and (c := rel_change(q_alone, avg)) is not None:
        nums.update(eps_quarter_alone=round(q_alone, 4), eps_prior_quarter_avg=round(avg, 4), eps_change_vs_run_rate=round(c, 4))
        d = direction_from_change(c)
        return NumberScore(d, magnitude_from_change(c), _outcome(d),
                           f"quarter-alone EPS Rs {q_alone:.2f} vs Rs {avg:.2f} ({label}), {c:+.1%}; no year-ago filing in our data",
                           nums, tuple(flags))
    return NumberScore(None, None, None, "no earlier comparable filing in our data (the PSX table holds about six months)", nums,
                       tuple(flags) + ("no_comparison",))


def _outcome(d: float) -> str:
    return "beat" if d > 0 else "miss" if d < 0 else "inline"


def last_close_before(closes: pd.Series | None, day: date) -> tuple[date, float] | None:
    """The last close strictly before `day` (index: dates, ascending)."""
    if closes is None or closes.empty:
        return None
    s = closes[closes.index < day]
    return (s.index[-1], float(s.iloc[-1])) if not s.empty else None


def _stage(item: EvidenceItem) -> str:
    st = str((item.details or {}).get("payout_stage") or "")
    return "final" if st == "final" else "interim" if st.startswith("interim") else "unknown"


def has_payout(item: EvidenceItem) -> bool:
    v = item.values or {}
    return any(k in v for k in ("dividend_cash_pct", "dividend_unspecified_pct", "bonus_pct"))


def score_payout(item: EvidenceItem, earlier: list[EvidenceItem], closes: pd.Series | None, breaks: list[date] = ()) -> NumberScore:
    v = item.values or {}
    cash = v.get("dividend_cash_pct", v.get("dividend_unspecified_pct"))
    bonus = v.get("bonus_pct")
    nums: dict[str, float] = {}
    flags: list[str] = ["face_value_assumed_rs10"]
    if cash is None and bonus is not None:
        nums["bonus_pct"] = bonus
        mag = 1 if bonus <= 10 else 2 if bonus <= 25 else 3
        return NumberScore(None, mag, None, f"bonus issue of {bonus:g} % (magnitude from the size; no direction)", nums, tuple(flags))
    if cash is None:
        return NumberScore(None, None, None, "no payout figure", flags=("no_payout",))
    dps = cash / 100 * FACE_VALUE_RS
    nums.update(dividend_cash_pct=cash, dps_rs_assumed=round(dps, 4))
    eps = v.get("eps")
    if eps and eps > 0:
        nums["payout_ratio_vs_period_eps"] = round(dps / eps, 4)
    px = last_close_before(closes, item.date)
    mag = None
    parts = [f"cash dividend {cash:g} % of an assumed Rs 10 face value (Rs {dps:.2f} a share)"]
    if px:
        y = dps / px[1] * 100
        nums.update(price_before=px[1], dividend_yield_pct=round(y, 4))
        mag = 1 if y < 1 else 2 if y < 3 else 3
        parts.append(f"{y:.2f} % of the close of {px[0].isoformat()} (Rs {px[1]:.2f})")
    else:
        flags.append("no_price_before")
    stage = _stage(item)
    prev = [e for e in earlier if e.date < item.date and has_payout(e) and _stage(e) == stage
            and (e.values or {}).get("dividend_cash_pct", (e.values or {}).get("dividend_unspecified_pct")) is not None]
    direction, outcome = None, None
    if prev:
        p = max(prev, key=lambda e: (e.date, e.id))
        old = (p.values or {}).get("dividend_cash_pct", (p.values or {}).get("dividend_unspecified_pct"))
        if _break_between(list(breaks), p.date, item.date):
            flags.append("comparison_skipped_corporate_action")
        elif old and (c := rel_change(cash, old)) is not None:
            direction = 1.0 if c >= 0.10 else -1.0 if c <= -0.10 else 0.0
            outcome = "raised" if direction > 0 else "cut" if direction < 0 else "same"
            nums.update(previous_cash_pct=old, dividend_change=round(c, 4))
            parts.append(f"{outcome} from {old:g} % ({p.date.isoformat()}, same stage)")
    else:
        parts.append("no earlier payout of the same stage in our data: no direction")
    return NumberScore(direction, mag, outcome, "; ".join(parts), nums, tuple(flags))
