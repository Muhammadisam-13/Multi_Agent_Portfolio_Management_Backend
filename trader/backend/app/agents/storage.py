"""Storage of debate runs: the SQLModel table `debate_runs` and a small repository (Prompt 6, D35).

The whole run is one JSON record (`record_json`: prompts, raw and parsed outputs, tokens ...); the columns beside it are what is looked up or listed. Every run is
saved, failed ones with their error. `outcome_json` is empty until the outcome tracker (`app/eval`, later) writes what the market actually did with `set_outcome`;
`get` puts it back into the run.
"""

import json
from datetime import date, datetime

from sqlalchemy.engine import Engine
from sqlmodel import Field, Session, SQLModel, col, select

from app.agents.schemas import DebateRun


class DebateRunRow(SQLModel, table=True):
    __tablename__ = "debate_runs"

    run_id: str = Field(primary_key=True)
    created_at: datetime = Field(index=True)
    ticker: str = Field(index=True)
    as_of: date
    horizon_days: int
    status: str
    error_kind: str | None = None
    provider: str = ""
    model: str = ""
    direction: str | None = None
    abstained: bool | None = None
    confidence: float | None = None
    bundle_hash: str = ""
    outcome_json: str | None = None
    record_json: str
    # Prompt 7 (D36): the faithfulness layer's level and composite, and the final prediction after it; None for a plain run. Added to an existing
    # database by `app.db.make_engine` (ALTER TABLE ADD COLUMN), so older rows keep working.
    faith_level: str | None = None
    faith_composite: float | None = None
    final_direction: str | None = None
    final_abstained: bool | None = None
    final_confidence: float | None = None


class DebateRepository:
    def __init__(self, engine: Engine):
        self.engine = engine

    def save(self, run: DebateRun) -> None:
        p, f, r = run.prediction, run.final_prediction, run.faithfulness
        row = DebateRunRow(run_id=run.run_id, created_at=run.created_at, ticker=run.ticker, as_of=run.as_of, horizon_days=run.horizon_days,
                           status=run.status, error_kind=run.error_kind, provider=run.provider, model=run.model,
                           direction=p.direction if p else None, abstained=p.abstained if p else None, confidence=p.confidence if p else None,
                           bundle_hash=run.bundle_hash, outcome_json=json.dumps(run.outcome) if run.outcome is not None else None,
                           record_json=run.model_dump_json(),
                           faith_level=r.level if r else None, faith_composite=r.composite if r else None,
                           final_direction=f.direction if f else None, final_abstained=f.abstained if f else None, final_confidence=f.confidence if f else None)
        with Session(self.engine) as s:
            s.merge(row)
            s.commit()

    def get(self, run_id: str) -> DebateRun | None:
        with Session(self.engine) as s:
            row = s.get(DebateRunRow, run_id)
        return self._run(row) if row else None

    def list(self, ticker: str | None = None, limit: int = 20) -> list[DebateRun]:
        q = select(DebateRunRow).order_by(col(DebateRunRow.created_at).desc(), col(DebateRunRow.run_id)).limit(limit)
        if ticker:
            q = q.where(DebateRunRow.ticker == ticker.upper())
        with Session(self.engine) as s:
            return [self._run(r) for r in s.exec(q).all()]

    def set_outcome(self, run_id: str, outcome: dict) -> bool:
        with Session(self.engine) as s:
            row = s.get(DebateRunRow, run_id)
            if row is None:
                return False
            row.outcome_json = json.dumps(outcome)
            s.add(row)
            s.commit()
        return True

    @staticmethod
    def _run(row: DebateRunRow) -> DebateRun:
        run = DebateRun.model_validate_json(row.record_json)
        if row.outcome_json is not None:
            run.outcome = json.loads(row.outcome_json)
        return run
