"""The SQLite database (SQLModel). One file, `data/faithful_trader.db` (git-ignored), unless DATABASE_URL says otherwise. There was no database before the
debate runs (Prompt 6); `debate_runs` is its first table.

Columns added later to a table (Prompt 7 added the faithfulness columns to `debate_runs`) are created on an existing database with `ALTER TABLE ... ADD COLUMN`
when the engine is made, so a database written by an earlier version keeps working and its rows keep their data. Columns are never dropped or renamed here."""

import logging

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine
from sqlmodel import SQLModel, create_engine

from app.core.config import Settings

logger = logging.getLogger("app.db")


def database_url(settings: Settings) -> str:
    return settings.database_url.strip() or f"sqlite:///{(settings.data_dir / 'faithful_trader.db').as_posix()}"


def add_missing_columns(engine: Engine) -> list[str]:
    """For every known table, add the model's columns that the database lacks (nullable, no default). Returns "table.column" for each one added."""
    added: list[str] = []
    insp = inspect(engine)
    existing_tables = set(insp.get_table_names())
    for table in SQLModel.metadata.sorted_tables:
        if table.name not in existing_tables:
            continue
        have = {c["name"] for c in insp.get_columns(table.name)}
        for col in table.columns:
            if col.name in have:
                continue
            ddl = f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {col.type.compile(engine.dialect)}'
            with engine.begin() as conn:
                conn.execute(text(ddl))
            added.append(f"{table.name}.{col.name}")
            logger.info("database: added column %s.%s", table.name, col.name)
    return added


def make_engine(settings: Settings) -> Engine:
    """An engine with every table created (the directory of a SQLite file is created too) and missing columns added."""
    import app.agents.storage  # noqa: F401  - registers the tables on SQLModel.metadata
    import app.portfolio.tables  # noqa: F401  - Prompt 8: profiles, holdings, suggestions, paper portfolio

    url = database_url(settings)
    if url.startswith("sqlite:///") and not url.startswith("sqlite:///:memory:"):
        from pathlib import Path
        Path(url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(url, connect_args={"check_same_thread": False} if url.startswith("sqlite") else {})
    SQLModel.metadata.create_all(engine)
    add_missing_columns(engine)
    return engine
