"""SQLModel tables of Prompt 8 (D38): the single local profile and its holdings, suggestions, and the paper portfolio (portfolios, positions, trades).
Created by `app.db.make_engine` like `debate_runs`. Every row is dated."""

import json
from datetime import date, datetime, timezone

from sqlalchemy.engine import Engine
from sqlmodel import Field, Session, SQLModel, col, select

from app.portfolio.schemas import Holding, PortfolioSuggestion, Profile

PROFILE_ID = 1          # one local user for now (no accounts)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ProfileRow(SQLModel, table=True):
    __tablename__ = "profiles"

    id: int = Field(default=PROFILE_ID, primary_key=True)
    record_json: str                       # Profile without holdings
    updated_at: datetime


class HoldingRow(SQLModel, table=True):
    __tablename__ = "holdings"

    id: int | None = Field(default=None, primary_key=True)
    profile_id: int = Field(default=PROFILE_ID, index=True)
    ticker: str = Field(index=True)
    quantity: int
    avg_buy_price: float
    buy_date: date | None = None
    created_at: datetime


class SuggestionRow(SQLModel, table=True):
    __tablename__ = "suggestions"

    suggestion_id: str = Field(primary_key=True)
    created_at: datetime = Field(index=True)
    as_of: date
    horizon_days: int
    snapshot: str
    level: str
    n_buy: int = 0
    record_json: str
    outcome_json: str | None = None
    accepted_at: datetime | None = None


class PaperPortfolioRow(SQLModel, table=True):
    __tablename__ = "paper_portfolios"

    id: int | None = Field(default=None, primary_key=True)
    created_at: datetime
    start_date: date                       # as_of of the first accepted suggestion
    start_cash_pkr: float
    cash_pkr: float
    profile_sale_net_pkr: float | None = None   # net proceeds (after fees) of sales of the profile's real holdings: in cash, but not paper gain (None = 0)


class PaperPositionRow(SQLModel, table=True):
    __tablename__ = "paper_positions"

    id: int | None = Field(default=None, primary_key=True)
    portfolio_id: int = Field(index=True)
    ticker: str = Field(index=True)
    quantity: int
    avg_price: float
    opened_on: date | None = None          # None: came from the profile's holdings (no date given)
    source: str = "trade"                  # trade | profile
    suggestion_id: str | None = None
    stop_price: float | None = None
    target_price: float | None = None
    checked_through: date | None = None    # last day whose high and low were checked against the stop and the target
    status: str = "open"                   # open | closed
    closed_on: date | None = None
    exit_price: float | None = None
    exit_reason: str | None = None


class PaperTradeRow(SQLModel, table=True):
    __tablename__ = "paper_trades"

    id: int | None = Field(default=None, primary_key=True)
    portfolio_id: int = Field(index=True)
    suggestion_id: str | None = Field(default=None, index=True)
    ticker: str
    side: str                              # buy | sell
    quantity: int
    status: str = "pending"                # pending (the next trading day is not in the data yet) | filled | cancelled
    reason: str = ""                       # BUY / SELL / TRIM of the suggestion, or stop / target
    order_date: date                       # the suggestion's as_of (decided after that close)
    created_at: datetime
    fill_date: date | None = None
    fill_price: float | None = None
    fees_pkr: float | None = None
    note: str | None = None
    stop_price: float | None = None
    target_price: float | None = None


class PortfolioRepository:
    def __init__(self, engine: Engine):
        self.engine = engine

    # --- profile and holdings ---
    def get_profile(self) -> Profile:
        with Session(self.engine) as s:
            row = s.get(ProfileRow, PROFILE_ID)
            hold = s.exec(select(HoldingRow).where(HoldingRow.profile_id == PROFILE_ID).order_by(col(HoldingRow.id))).all()
        prof = Profile.model_validate_json(row.record_json) if row else Profile()
        if row:
            prof.updated_at = row.updated_at
        prof.holdings = [Holding(ticker=h.ticker, quantity=h.quantity, avg_buy_price=h.avg_buy_price, buy_date=h.buy_date) for h in hold]
        return prof

    def put_profile(self, profile: Profile) -> Profile:
        now = utcnow()
        body = profile.model_copy(update={"holdings": [], "updated_at": None}).model_dump_json()
        with Session(self.engine) as s:
            s.merge(ProfileRow(id=PROFILE_ID, record_json=body, updated_at=now))
            for h in s.exec(select(HoldingRow).where(HoldingRow.profile_id == PROFILE_ID)).all():
                s.delete(h)
            for h in profile.holdings:
                s.add(HoldingRow(ticker=h.ticker, quantity=h.quantity, avg_buy_price=h.avg_buy_price, buy_date=h.buy_date, created_at=now))
            s.commit()
        return self.get_profile()

    def holdings(self) -> list[tuple[int, Holding]]:
        with Session(self.engine) as s:
            rows = s.exec(select(HoldingRow).where(HoldingRow.profile_id == PROFILE_ID).order_by(col(HoldingRow.id))).all()
        return [(r.id, Holding(ticker=r.ticker, quantity=r.quantity, avg_buy_price=r.avg_buy_price, buy_date=r.buy_date)) for r in rows]

    def add_holding(self, h: Holding) -> int:
        with Session(self.engine) as s:
            if s.get(ProfileRow, PROFILE_ID) is None:
                s.add(ProfileRow(id=PROFILE_ID, record_json=Profile().model_dump_json(), updated_at=utcnow()))
            row = HoldingRow(ticker=h.ticker, quantity=h.quantity, avg_buy_price=h.avg_buy_price, buy_date=h.buy_date, created_at=utcnow())
            s.add(row)
            s.commit()
            s.refresh(row)
            return row.id

    def update_holding(self, holding_id: int, h: Holding) -> bool:
        """Changes the row in place, so its id (and its place in the order) stays. False when there is no such holding."""
        with Session(self.engine) as s:
            row = s.get(HoldingRow, holding_id)
            if row is None:
                return False
            row.ticker, row.quantity, row.avg_buy_price, row.buy_date = h.ticker, h.quantity, h.avg_buy_price, h.buy_date
            s.add(row)
            s.commit()
        return True

    def delete_holding(self, holding_id: int) -> bool:
        with Session(self.engine) as s:
            row = s.get(HoldingRow, holding_id)
            if row is None:
                return False
            s.delete(row)
            s.commit()
        return True

    # --- suggestions ---
    def save_suggestion(self, sug: PortfolioSuggestion) -> None:
        with Session(self.engine) as s:
            old = s.get(SuggestionRow, sug.suggestion_id)
            s.merge(SuggestionRow(suggestion_id=sug.suggestion_id, created_at=sug.created_at, as_of=sug.as_of, horizon_days=sug.horizon_days,
                                  snapshot=sug.snapshot, level=sug.level, n_buy=sum(a.action == "BUY" for a in sug.actions), record_json=sug.model_dump_json(),
                                  outcome_json=json.dumps(sug.outcome) if sug.outcome is not None else (old.outcome_json if old else None),
                                  accepted_at=old.accepted_at if old else None))
            s.commit()

    def get_suggestion(self, suggestion_id: str) -> PortfolioSuggestion | None:
        with Session(self.engine) as s:
            row = s.get(SuggestionRow, suggestion_id)
        return self._sug(row) if row else None

    def list_suggestions(self, limit: int = 20) -> list[PortfolioSuggestion]:
        with Session(self.engine) as s:
            rows = s.exec(select(SuggestionRow).order_by(col(SuggestionRow.created_at).desc(), col(SuggestionRow.suggestion_id)).limit(limit)).all()
        return [self._sug(r) for r in rows]

    def accepted_at(self, suggestion_id: str) -> datetime | None:
        with Session(self.engine) as s:
            row = s.get(SuggestionRow, suggestion_id)
        return row.accepted_at if row else None

    def mark_accepted(self, suggestion_id: str) -> None:
        with Session(self.engine) as s:
            row = s.get(SuggestionRow, suggestion_id)
            row.accepted_at = utcnow()
            s.add(row)
            s.commit()

    def set_outcome(self, suggestion_id: str, outcome: dict) -> bool:
        with Session(self.engine) as s:
            row = s.get(SuggestionRow, suggestion_id)
            if row is None:
                return False
            row.outcome_json = json.dumps(outcome, default=str)
            s.add(row)
            s.commit()
        return True

    @staticmethod
    def _sug(row: SuggestionRow) -> PortfolioSuggestion:
        sug = PortfolioSuggestion.model_validate_json(row.record_json)
        sug.outcome = json.loads(row.outcome_json) if row.outcome_json else None
        return sug
