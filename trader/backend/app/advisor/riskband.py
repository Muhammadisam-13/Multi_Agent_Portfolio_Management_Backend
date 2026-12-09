"""Risk levels and risk bands for the advisor (advisor build plan B2, docs/advisor/advisor-scorecard.md).

* Names: the app (Flutter onboarding) says Conservative / Balanced / Growth; the backend (`app/portfolio/risk.py`) says conservative / moderate /
  aggressive. `to_risk_level` is the ONE place that maps them (Balanced -> moderate, Growth -> aggressive; advisor-plan-v2 section 2). The
  per-level limits (max weight, number of stocks, cash reserve ...) stay in `risk.py` and are not copied here.
* A risk BAND per level: a target range of annual volatility and of worst drawdown over the last year, for a PORTFOLIO (setting
  ADVISOR_RISK_BANDS, starting values, team to confirm). `band_label` says whether a portfolio fits the band, is below it or above it.
* The goal "stability" caps volatility at the low part of the band (ADVISOR_STABILITY_BAND_POINT), so the band of a stability question is narrower.
  Every public function here takes the risk level and the goal, so a per-question override never needs anything but these arguments.

Pure functions, no data access, no model.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Literal

from app.core.config import Settings
from app.portfolio.risk import LEVELS, RiskLevel, RiskParams, params_for

BandLabel = Literal["fits", "below", "above"]

APP_NAMES: dict[str, RiskLevel] = {"conservative": "conservative", "balanced": "moderate", "growth": "aggressive"}
BAND_KEYS = ("vol_low", "vol_high", "drawdown_low", "drawdown_high")
LABEL_TEXT = {"fits": "Fits your risk", "below": "Below your risk", "above": "Above your risk"}


def to_risk_level(name: str) -> RiskLevel:
    """App name (Conservative / Balanced / Growth) or backend name (conservative / moderate / aggressive) -> backend name. Case and spaces ignored."""
    key = (name or "").strip().lower()
    if key in LEVELS:
        return key                                             # type: ignore[return-value]
    if key in APP_NAMES:
        return APP_NAMES[key]
    raise ValueError(f"unknown risk level {name!r}; use Conservative / Balanced / Growth or {' / '.join(LEVELS)}")


def validate_bands(v: dict[str, dict[str, float]]) -> dict[str, dict[str, float]]:
    """Every backend level has a band with the four keys, all >= 0, low <= high (the settings validator calls this)."""
    out = {}
    if set(v) != set(LEVELS):
        raise ValueError(f"ADVISOR_RISK_BANDS needs exactly the levels {', '.join(LEVELS)}; got {', '.join(sorted(v))}")
    for level, band in v.items():
        if set(band) != set(BAND_KEYS):
            raise ValueError(f"risk band {level} needs the keys {', '.join(BAND_KEYS)}")
        b = {k: float(band[k]) for k in BAND_KEYS}
        if any(x < 0 for x in b.values()) or b["vol_low"] > b["vol_high"] or b["drawdown_low"] > b["drawdown_high"]:
            raise ValueError(f"risk band {level}: values must be >= 0 with low <= high")
        out[level] = b
    return out


@dataclass(frozen=True)
class RiskBand:
    """Target ranges for a portfolio at one level and goal, in annual % (volatility) and % (worst drawdown over the last year)."""

    risk_level: RiskLevel
    goal: str
    vol_low: float
    vol_high: float
    drawdown_low: float
    drawdown_high: float
    note: str

    def as_dict(self) -> dict:
        return asdict(self)


def stability_vol_cap(risk_level: str, settings: Settings) -> float:
    """The volatility cap of the goal "stability": vol_low + ADVISOR_STABILITY_BAND_POINT x (vol_high - vol_low) of the level's band."""
    b = settings.advisor_risk_bands[to_risk_level(risk_level)]
    return b["vol_low"] + settings.advisor_stability_band_point * (b["vol_high"] - b["vol_low"])


def band_for(risk_level: str, goal: str, settings: Settings) -> RiskBand:
    """The band of a question: the level's band; for the goal "stability" the upper volatility edge is lowered to the stability cap."""
    from app.advisor.goals import check_goal

    level, g = to_risk_level(risk_level), check_goal(goal, settings)
    b = settings.advisor_risk_bands[level]
    vol_high, note = b["vol_high"], "starting values from the ADVISOR_RISK_BANDS setting, team to confirm"
    if g == "stability":
        vol_high = min(vol_high, stability_vol_cap(level, settings))
        note += f"; goal stability caps volatility at {vol_high:.2f} % (ADVISOR_STABILITY_BAND_POINT {settings.advisor_stability_band_point:g})"
    return RiskBand(level, g, b["vol_low"], vol_high, b["drawdown_low"], b["drawdown_high"], note)


@dataclass(frozen=True)
class BandResult:
    label: BandLabel
    text: str                     # "Fits your risk" ...
    reason: str
    band: RiskBand

    def as_dict(self) -> dict:
        d = asdict(self)
        d["band"] = self.band.as_dict()
        return d


def band_label(volatility: float, drawdown: float, risk_level: str, goal: str, settings: Settings) -> BandResult:
    """Label a portfolio by its annual volatility (%) and worst drawdown over the last year (%, a positive number).

    above: volatility above the band's upper edge OR drawdown above it (either one is enough: safety first);
    below: volatility below the lower edge AND drawdown below the lower edge;
    fits: everything else."""
    if volatility is None or drawdown is None or volatility != volatility or drawdown != drawdown:
        raise ValueError("band_label needs a volatility and a drawdown (got a missing value)")
    if volatility < 0 or drawdown < 0:
        raise ValueError("volatility and drawdown are positive percentages")
    band = band_for(risk_level, goal, settings)
    over = []
    if volatility > band.vol_high:
        over.append(f"volatility {volatility:.2f} % is above {band.vol_high:.2f} %")
    if drawdown > band.drawdown_high:
        over.append(f"worst drawdown {drawdown:.2f} % is above {band.drawdown_high:.2f} %")
    if over:
        return BandResult("above", LABEL_TEXT["above"], "; ".join(over), band)
    if volatility < band.vol_low and drawdown < band.drawdown_low:
        return BandResult("below", LABEL_TEXT["below"],
                          f"volatility {volatility:.2f} % is below {band.vol_low:.2f} % and worst drawdown {drawdown:.2f} % is below "
                          f"{band.drawdown_low:.2f} %", band)
    return BandResult("fits", LABEL_TEXT["fits"],
                      f"volatility {volatility:.2f} % (band {band.vol_low:.2f} to {band.vol_high:.2f} %) and worst drawdown {drawdown:.2f} % "
                      f"(band up to {band.drawdown_high:.2f} %)", band)


def limits_for_level(risk_level: str, goal: str) -> RiskParams:
    """The per-level limits of app/portfolio/risk.py (max weight, stocks, cash reserve ...). The goal does not change them today; it is taken so
    every advisor function has the same arguments."""
    from app.advisor.goals import GOALS

    if goal not in GOALS:
        raise ValueError(f"unknown goal {goal!r}; use one of {', '.join(GOALS)}")
    return params_for(to_risk_level(risk_level))
