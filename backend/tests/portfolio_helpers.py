"""Helpers for the Prompt 8 tests: a synthetic market (deterministic prices for a few universe tickers, banks moving together), settings with a temp
database, and stored debate runs with a faithfulness report built by hand (no model)."""

import uuid
from datetime import date, datetime, timezone

import numpy as np
import pandas as pd

from app.agents.schemas import AgentArgument, Claim, DebateRun, JudgeDecision, TemplateRecord
from app.agents.storage import DebateRepository
from app.core.config import Settings
from app.db import make_engine
from app.faithfulness.report import CallRecord, FaithfulnessReport, RetryRecord
from app.portfolio.debates import current_templates
from app.portfolio.market import MarketData
from app.portfolio.schemas import Holding, Profile
from app.schemas import Prediction

END = date(2026, 11, 11)
AS_OF = date(2026, 10, 30)
TICKERS = ("OGDC", "PPL", "HBL", "MCB", "LUCK")


def psettings(tmp_path, **kw) -> Settings:
    return Settings(_env_file=None, data_dir=tmp_path, database_url=f"sqlite:///{(tmp_path / 'p.db').as_posix()}", **kw)


def frame(seed: int, n: int = 420, end: date = END, start: float = 100.0, vol: float = 0.012, factor: np.ndarray | None = None,
          volume: float = 1_500_000) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    days = list(pd.bdate_range(end=end, periods=n).date)
    eps = rng.normal(0, vol, n)
    r = eps if factor is None else 0.3 * eps + factor[:n]
    close = start * np.cumprod(1 + r)
    prev = np.concatenate([[start], close[:-1]])
    open_ = prev * (1 + rng.normal(0, vol / 4, n))
    high = np.maximum(open_, close) * (1 + np.abs(rng.normal(0, vol / 2, n)))
    low = np.minimum(open_, close) * (1 - np.abs(rng.normal(0, vol / 2, n)))
    return pd.DataFrame({"date": days, "open": open_.round(2), "high": high.round(2), "low": low.round(2), "close": close.round(2),
                         "volume": np.full(n, volume)})


def frames(end: date = END) -> dict[str, pd.DataFrame]:
    bank = np.random.default_rng(99).normal(0, 0.011, 420)
    return {"OGDC": frame(1, end=end, start=300), "PPL": frame(2, end=end, start=200), "HBL": frame(3, end=end, start=250, factor=bank),
            "MCB": frame(4, end=end, start=300, factor=bank), "LUCK": frame(5, end=end, start=400, vol=0.03)}


def market(settings: Settings, fr: dict | None = None) -> MarketData:
    return MarketData(fr if fr is not None else frames(), "synthetic", settings)


def profile(**kw) -> Profile:
    base = dict(capital_pkr=1_000_000, horizon_days=2, target_return_pct=0.5, max_loss_per_trade_pct=1.0, max_loss_per_day_pct=2.0, risk_level="moderate",
                max_stocks=5, holdings=[])
    base.update(kw)
    return Profile(**base)


def holding(ticker="OGDC", qty=500, price=300.0) -> Holding:
    return Holding(ticker=ticker, quantity=qty, avg_buy_price=price)


def pred(ticker, direction="up", confidence=0.7, abstained=False, as_of=AS_OF, h=2, move=1.0) -> Prediction:
    if abstained:
        return Prediction(ticker=ticker, as_of=as_of, horizon_days=h, direction="flat", expected_move_pct=0.0, range_low_pct=-3, range_high_pct=3,
                          confidence=0.0, abstained=True)
    m = move if direction == "up" else -move if direction == "down" else 0.0
    return Prediction(ticker=ticker, as_of=as_of, horizon_days=h, direction=direction, expected_move_pct=m, range_low_pct=-3, range_high_pct=3,
                      confidence=confidence, cited_ids=[f"{ticker}-IND-{as_of}"])


def _arg(role: str) -> AgentArgument:
    c = Claim(id="B1" if role == "bull" else "R1", text="x", evidence_ids=["X"], kind="quant")
    return AgentArgument(role=role, stance="s", claims=[c], confidence=0.5)


def run_with(ticker: str, plain: Prediction, final: Prediction, *, as_of=AS_OF, h=2, level="L1", templates: dict | None = None,
             contested: bool = False, retry_kept_pred: Prediction | None = None, retry_in_calls: JudgeDecision | None = None,
             created: datetime | None = None, status="ok") -> DebateRun:
    tv = templates or current_templates()
    retry = None
    calls = []
    if retry_kept_pred is not None or retry_in_calls is not None:
        retry = RetryRecord(role="bull", weakest_check="grounding", feedback="f", composite_before=0.6, composite_after=0.7, kept="retry", outcome="improved",
                            steps=["bull_retry", "judge_after_retry"], prediction=retry_kept_pred)
        if retry_in_calls is not None:
            calls.append(CallRecord(step="judge_after_retry", parsed=retry_in_calls.model_dump(mode="json")))
    rep = FaithfulnessReport(level=level, created_at=datetime.now(timezone.utc), checks={}, composite=0.75, composite_available=True, weakest="grounding",
                             retry_used=retry is not None, retry=retry, plain_prediction=plain, final_prediction=final, contested=contested, calls=calls)
    judge = JudgeDecision(direction="flat", expected_move_pct=0, range_low_pct=-1, range_high_pct=1, confidence=0.3, abstain=True, bull_score=5,
                          bear_score=5, rationale="r", what_would_change_my_mind="w")
    return DebateRun(run_id=uuid.uuid4().hex, created_at=created or datetime.now(timezone.utc), ticker=ticker, as_of=as_of, horizon_days=h, status=status,
                     templates={k: TemplateRecord(version=v, sha256="x") for k, v in tv.items()}, bull=_arg("bull"), bear=_arg("bear"), judge=judge,
                     prediction=plain, plain_prediction=plain, final_prediction=final, faithfulness=rep)


def debate_repo(settings: Settings) -> DebateRepository:
    return DebateRepository(make_engine(settings))


def store_runs(repo: DebateRepository, *runs: DebateRun) -> list[str]:
    for r in runs:
        repo.save(r)
    return [r.run_id for r in runs]
