# Copied from Multi_Agent_Portfolio_Management_Backend/mizan/data/tickers.py (commit ac2b73f), adapted: the file is now
# app/data/universe.json (stocks with names and a sector, plus market-context indices), TickerInfo gets `sector`,
# and a plain tickers file (one symbol per line) is accepted for the snapshot CLI.
"""The configured universe: tickers with company names and sectors, and the market-context indices."""

import json
from dataclasses import dataclass
from pathlib import Path

UNIVERSE_PATH = Path(__file__).resolve().parent / "universe.json"
BENCHMARK_ROLE = "benchmark"


@dataclass(frozen=True)
class TickerInfo:
    ticker: str
    company_name: str          # the first (current) name
    names: tuple[str, ...]     # every name the company has appeared under
    sector: str
    verified_on: str | None = None   # date symbol, name and sector were checked against the PSX company page; None = from memory
    aliases: tuple[str, ...] = ()    # short names news items are matched on (D29); the ticker itself is matched separately


@dataclass(frozen=True)
class IndexInfo:
    code: str
    name: str
    role: str                  # "benchmark" (KSE-100) or "sector"


@dataclass(frozen=True)
class Universe:
    stocks: tuple[TickerInfo, ...]
    indices: tuple[IndexInfo, ...]

    def tickers(self) -> list[str]:
        return [s.ticker for s in self.stocks]

    def get(self, ticker: str) -> TickerInfo | None:
        t = ticker.strip().upper()
        return next((s for s in self.stocks if s.ticker == t), None)

    @property
    def benchmark(self) -> IndexInfo:
        return next(i for i in self.indices if i.role == BENCHMARK_ROLE)


def load_universe(path: str | Path = UNIVERSE_PATH) -> Universe:
    """Read the universe file. Raises ValueError on a malformed file (readable message, no guessing)."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("stocks"), list):
        raise ValueError(f"{path}: expected an object with a 'stocks' list")
    stocks = []
    for row in data["stocks"]:
        ticker = str(row.get("ticker", "")).strip().upper() if isinstance(row, dict) else ""
        names, sector = (row.get("names"), row.get("sector")) if isinstance(row, dict) else (None, None)
        if not ticker:
            raise ValueError(f"{path}: a stock has no ticker")
        if not isinstance(names, list) or not names or not all(isinstance(n, str) and n.strip() for n in names):
            raise ValueError(f"{path}: {ticker} needs a non-empty list of company names")
        if not isinstance(sector, str) or not sector.strip():
            raise ValueError(f"{path}: {ticker} needs a sector")
        stocks.append(TickerInfo(ticker, names[0], tuple(names), sector.strip(), row.get("verified_on"),
                                 tuple(str(a) for a in row.get("aliases", []))))
    if len({s.ticker for s in stocks}) != len(stocks):
        raise ValueError(f"{path}: duplicate tickers")

    indices = []
    for row in data.get("indices", []):
        if not isinstance(row, dict) or not row.get("code") or row.get("role") not in ("benchmark", "sector"):
            raise ValueError(f"{path}: every index needs a code and a role of 'benchmark' or 'sector'")
        indices.append(IndexInfo(str(row["code"]).upper(), str(row.get("name") or row["code"]), row["role"]))
    if sum(i.role == BENCHMARK_ROLE for i in indices) != 1:
        raise ValueError(f"{path}: exactly one index must have the role 'benchmark'")
    return Universe(tuple(stocks), tuple(indices))


def load_tickers(path: str | Path = UNIVERSE_PATH) -> list[TickerInfo]:
    return list(load_universe(path).stocks)


def read_tickers_file(path: str | Path) -> list[str]:
    """Tickers for the snapshot CLI: a universe JSON file, or a text file with one symbol per line ('#' comments)."""
    path = Path(path)
    if path.suffix.lower() == ".json":
        return load_universe(path).tickers()
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip().upper()
        if line:
            out.append(line)
    if len(set(out)) != len(out):
        raise ValueError(f"{path}: duplicate tickers")
    if not out:
        raise ValueError(f"{path}: no tickers found")
    return out
