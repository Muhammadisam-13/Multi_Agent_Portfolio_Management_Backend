"""A small synthetic Mizan snapshot for the bridge tests (D40), written with Mizan's own code (prices_to_items, write_snapshot).

OGDC and HBL get 300 business days of prices in Mizan's exact price text, plus announcements, a results row, report passages and MACRO
policy-rate and inflation items. One OGDC announcement and one MACRO item are dated after LAST_PRICE, so look-ahead can be tested."""

from datetime import date
from pathlib import Path

import pandas as pd

from app.bridge.mizan import ensure_mizan_importable
from app.core.config import Settings

MIZAN_ROOT = Path(__file__).resolve().parents[3]          # trader/backend/tests -> repo root holding mizan/
ensure_mizan_importable(MIZAN_ROOT)

from mizan.data.prices import prices_to_items          # noqa: E402
from mizan.data.snapshot import write_snapshot          # noqa: E402
from mizan.schemas import MACRO, EvidenceItem as MizanItem   # noqa: E402

LAST_PRICE = date(2026, 10, 12)
AS_OF = date(2026, 10, 9)
FUTURE_ANN = "OGDC-ANN-2026-10-14-future"
FUTURE_MACRO = "MACRO-POLICY-2026-10-20"


def price_frame(ticker: str, base: float) -> pd.DataFrame:
    days = list(pd.bdate_range(end=LAST_PRICE, periods=300).date)
    closes = [round(base + (i % 7) - (i % 3) + i * 0.05, 2) for i in range(len(days))]
    return pd.DataFrame({"date": days, "open": [c - 0.5 for c in closes], "high": [c + 1.0 for c in closes],
                         "low": [c - 1.0 for c in closes], "close": closes, "volume": [100000 + i * 10 for i in range(len(days))],
                         "is_anomaly": [False] * len(days)})


def mizan_items() -> list:
    items = prices_to_items("OGDC", price_frame("OGDC", 100.0)) + prices_to_items("HBL", price_frame("HBL", 150.0))
    items += [
        MizanItem("OGDC-ANN-2026-10-01-a1", "OGDC", "psx_announcement", "announcement", date(2026, 10, 1),
                  "OGDC announced a new oil and gas discovery in Sindh; flow test 1,200 barrels per day."),
        MizanItem("OGDC-RES-2026-09-25", "OGDC", "psx_results", "financial_results", date(2026, 9, 25),
                  "OGDC annual results FY2026: profit after tax 210.5 billion PKR, EPS 48.94 PKR, final cash dividend 4.00 PKR per share."),
        MizanItem("OGDC-REPORT-ar2026-p012-0", "OGDC", "psx_report", "report_section", date(2026, 9, 25),
                  "Directors' report: production of crude oil averaged 33,000 barrels per day during the year."),
        MizanItem(FUTURE_ANN, "OGDC", "psx_announcement", "announcement", date(2026, 10, 14),
                  "FUTURE ITEM: OGDC reported a large one-off loss. Must never appear in a bundle as of 2026-10-09."),
        MizanItem("HBL-ANN-2026-10-02-b1", "HBL", "psx_announcement", "announcement", date(2026, 10, 2),
                  "HBL board meeting to consider the quarterly accounts."),
        MizanItem("MACRO-POLICY-2026-09-15", MACRO, "sbp_easydata", "policy_rate", date(2026, 9, 15),
                  "SBP kept the policy rate at 11.00% on 2026-09-15."),
        MizanItem("MACRO-CPI-2026-10-01", MACRO, "sbp_easydata", "inflation", date(2026, 10, 1),
                  "CPI inflation for September 2026 was 4.20% year on year."),
        MizanItem(FUTURE_MACRO, MACRO, "sbp_easydata", "policy_rate", date(2026, 10, 20),
                  "FUTURE ITEM: SBP raised the policy rate on 2026-10-20."),
    ]
    return items


def write_mizan_snapshot(root: Path, name: str = "bridge-test") -> Path:
    return write_snapshot(mizan_items(), Path(root) / name)


def bsettings(tmp_path: Path, snapshots: Path, **kw) -> Settings:
    return Settings(_env_file=None, data_dir=tmp_path, database_url=f"sqlite:///{(tmp_path / 'test.db').as_posix()}",
                    evidence_source="mizan", mizan_root=MIZAN_ROOT, mizan_snapshots_dir=snapshots, **kw)
