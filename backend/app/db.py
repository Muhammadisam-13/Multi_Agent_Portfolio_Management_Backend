"""The SQLite database (SQLModel). One file, `data/faithful_trader.db` (git-ignored), unless DATABASE_URL says otherwise. There was no database before the
debate runs (Prompt 6); `debate_runs` is its first table."""

from sqlalchemy.engine import Engine
from sqlmodel import SQLModel, create_engine

from app.core.config import Settings


def database_url(settings: Settings) -> str:
    return settings.database_url.strip() or f"sqlite:///{(settings.data_dir / 'faithful_trader.db').as_posix()}"


def make_engine(settings: Settings) -> Engine:
    """An engine with every table created (the directory of a SQLite file is created too)."""
    import app.agents.storage  # noqa: F401  - registers the tables on SQLModel.metadata

    url = database_url(settings)
    if url.startswith("sqlite:///") and not url.startswith("sqlite:///:memory:"):
        from pathlib import Path
        Path(url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(url, connect_args={"check_same_thread": False} if url.startswith("sqlite") else {})
    SQLModel.metadata.create_all(engine)
    return engine
