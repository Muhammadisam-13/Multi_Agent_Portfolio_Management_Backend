"""The snapshot builder: no look-ahead, ticker isolation, cache-only behaviour, manifest, refusals."""

import json
from datetime import date

import pandas as pd
import pytest

from app.data import build_snapshot as bs
from app.data.fetch.errors import BlockedError, ServerError
from app.data.quant.indicators import compute_indicators
from app.evidence.snapshot import verify_snapshot
from app.schemas import MACRO, EvidenceBundle
from tests.quant_helpers import NOW, UNIVERSE, build_test_snapshot, fake_service, make_prices, settings

END = date(2026, 11, 10)


def items_of(folder):
    from app.schemas import EvidenceItem
    return [EvidenceItem.model_validate_json(line) for line in (folder / "items.jsonl").read_text(encoding="utf-8").splitlines()]


def test_snapshot_holds_one_price_and_one_indicator_item_per_ticker_per_day(tmp_path):
    _, folder, res, _ = build_test_snapshot(tmp_path)
    items = items_of(folder)
    days = [d.date() for d in pd.bdate_range("2026-10-01", END)]
    for t in ("OGDC", "HBL"):
        assert sorted(i.date for i in items if i.ticker == t and i.kind == "price") == days
        assert sorted(i.date for i in items if i.ticker == t and i.kind == "indicator" and "-IND-" in i.id) == days
        for h in (1, 2, 5):                                                                      # one base-rate item per day and horizon (D34)
            assert sorted(i.date for i in items if i.id.startswith(f"{t}-BASERATE-") and i.id.endswith(f"-H{h}")) == days
    assert {i.id for i in items if i.ticker == "OGDC" and i.kind == "price"} == {f"OGDC-PRICE-{d}" for d in days}


def test_nothing_dated_after_the_end_enters_the_snapshot(tmp_path):
    # the source holds prices up to 2026-11-10 but the window ends earlier
    _, folder, _, _ = build_test_snapshot(tmp_path, end=date(2026, 11, 3))
    items = items_of(folder)
    assert max(i.date for i in items) <= date(2026, 11, 3)
    raw = pd.read_csv(folder / "raw" / "prices" / "OGDC.csv")
    assert raw["date"].max() <= "2026-11-03"                                    # not even the raw table keeps later rows


def test_every_item_has_a_source_a_url_and_a_date(tmp_path):
    _, folder, _, _ = build_test_snapshot(tmp_path)
    for i in items_of(folder):
        assert i.source and i.date and i.market == "PSX"
        if i.kind in ("price", "indicator", "macro"):
            assert i.source_url, i.id


def test_ticker_isolation_in_bundles_built_from_the_snapshot(tmp_path):
    _, folder, _, _ = build_test_snapshot(tmp_path)
    items = items_of(folder)
    as_of = date(2026, 11, 5)
    own = tuple(i for i in items if i.ticker in ("OGDC", MACRO) and i.date <= as_of)
    bundle = EvidenceBundle(ticker="OGDC", as_of=as_of, items=own)
    assert {i.ticker for i in bundle.items} == {"OGDC", MACRO}
    with pytest.raises(ValueError, match="ticker isolation"):
        EvidenceBundle(ticker="OGDC", as_of=as_of, items=own + tuple(i for i in items if i.ticker == "HBL" and i.date <= as_of)[:1])


def test_macro_items_obey_the_one_day_lag_inside_the_snapshot(tmp_path):
    _, folder, _, _ = build_test_snapshot(tmp_path)
    usd = [i for i in items_of(folder) if i.id.startswith("MACRO-USDPKR")]
    assert usd and all(i.ticker == MACRO and i.date > date.fromisoformat(i.id[-10:]) for i in usd)     # dated after its observation


def test_indicators_use_history_before_the_window_for_warm_up(tmp_path):
    _, folder, res, _ = build_test_snapshot(tmp_path)
    first = next(i for i in items_of(folder) if i.id == "OGDC-IND-2026-10-01")
    assert "sma_50" in first.values and "ret_20d" in first.values               # 20 and 50 rows of earlier history existed
    full = make_prices(180, last=END, start_close=100, step=0.3).assign(date=lambda d: d["date"].dt.date)
    assert first.values["sma_20"] == pytest.approx(compute_indicators(full).loc[date(2026, 10, 1), "sma_20"], abs=1e-5)


def test_manifest_hashes_the_items_file_and_verifies(tmp_path):
    _, folder, res, _ = build_test_snapshot(tmp_path)
    verify_snapshot(folder)
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["item_count"] == len(res.items) and manifest["items_by_kind"]["indicator"] > 0
    assert manifest["price_source_used"] == {"OGDC": "psx_dps", "HBL": "psx_dps"}
    assert manifest["macro_unavailable"]["VIX"] and "USDPKR" in manifest["macro_available"]


def test_a_stale_ticker_is_skipped_with_a_warning_not_an_error(tmp_path):
    stale = make_prices(30, last=date(2025, 1, 3))
    _, folder, res, _ = build_test_snapshot(tmp_path, extra={"OLD": stale})
    assert not any(i.ticker == "OLD" for i in items_of(folder))
    assert any("OLD" in w and "STALE" in w for w in res.warnings) and any("OLD: no price rows" in w for w in res.warnings)


def test_missing_kse100_means_no_relative_strength_but_a_snapshot_is_still_built(tmp_path):
    _, folder, res, _ = build_test_snapshot(tmp_path, extra={"KSE100": ServerError("index endpoint down")})
    assert "KSE-100 history unavailable" in " ".join(res.warnings)
    ind = next(i for i in items_of(folder) if i.id == "OGDC-IND-2026-11-10")
    assert "rel_strength_20d" not in ind.values and "no KSE-100 series" in ind.text


def test_index_warnings_reach_the_manifest(tmp_path):
    kse = make_prices(180, last=END, start_close=40000, step=50)
    kse = pd.concat([kse, kse.iloc[[10]]])                                          # one identical duplicate row in the index answer
    _, folder, res, _ = build_test_snapshot(tmp_path, extra={"KSE100": kse})
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    assert any("KSE100: dropped 1 identical duplicate row(s)" in w for w in manifest["warnings"])
    kse_item = next(i for i in items_of(folder) if i.id.startswith("MACRO-KSE100"))
    assert kse_item.source_url == "https://example.invalid/psx_dps/KSE100"          # the source's own URL, whatever it is


def test_partial_macro_failure_still_builds(tmp_path):
    _, folder, res, _ = build_test_snapshot(tmp_path, macro_error=ServerError("frankfurter down"))
    assert "USDPKR" in res.meta["macro_unavailable"] and "ServerError" in res.meta["macro_unavailable"]["USDPKR"]
    assert any(i.kind == "price" for i in items_of(folder))


# --- CLI ----------------------------------------------------------------------------------------------------------

def write_universe(tmp_path):
    p = tmp_path / "u.json"
    p.write_text(json.dumps(UNIVERSE), encoding="utf-8")
    return p


def test_cache_only_build_lists_every_missing_item_and_writes_nothing(tmp_path, capsys):
    st = settings(tmp_path)
    svc, src = fake_service(tmp_path, {}, live=False)
    code = bs.main(["--name", "x", "--tickers-file", str(write_universe(tmp_path)), "--start", "2026-10-01", "--end", "2026-11-10"],
                   settings=st, service=svc, macro=None)
    err = capsys.readouterr().err
    assert code == 1 and src.calls == []                                         # nothing fetched
    assert all(f"prices {t}:" in err for t in ("OGDC", "HBL", "OLD"))             # every miss is listed, not just the first
    assert not (tmp_path / "snapshots").exists()


def test_cache_only_build_succeeds_from_a_filled_cache(tmp_path):
    build_test_snapshot(tmp_path)                                                # fills data/cache/prices/psx_dps/
    st = settings(tmp_path)
    svc, src = fake_service(tmp_path, {}, live=False)
    (tmp_path / "two.txt").write_text("OGDC\nHBL\n", encoding="utf-8")
    code = bs.main(["--name", "second", "--tickers-file", str(tmp_path / "two.txt"), "--start", "2026-10-01", "--end", "2026-11-10",
                    "--no-macro"], settings=st, service=svc, macro=None)
    assert code == 0 and src.calls == [] and (tmp_path / "snapshots" / "second" / "manifest.json").exists()


def test_a_refusal_stops_the_build_and_writes_nothing(tmp_path, capsys):
    svc, src = fake_service(tmp_path, {"OGDC": BlockedError("HTTP 403 from dps"), "HBL": make_prices(60)})
    code = bs.main(["--name", "x", "--tickers-file", str(write_universe(tmp_path)), "--start", "2026-10-01", "--end", "2026-11-10",
                    "--live", "--no-macro"], settings=settings(tmp_path), service=svc)
    assert code == 2 and "BlockedError" in capsys.readouterr().err
    assert src.calls == ["OGDC"]                                                  # stopped at the first refusal
    assert not (tmp_path / "snapshots").exists()


def test_existing_snapshot_is_never_overwritten(tmp_path, capsys):
    build_test_snapshot(tmp_path)
    code = bs.main(["--name", "test", "--tickers-file", str(tmp_path / "universe.json"), "--start", "2026-10-01", "--end", "2026-11-10"],
                   settings=settings(tmp_path), service=fake_service(tmp_path, {}, live=False)[0], macro=None)
    assert code == 1 and "already exists" in capsys.readouterr().err


def test_flags_are_validated():
    with pytest.raises(SystemExit):
        bs.main(["--name", "x", "--tickers-file", "t.txt", "--start", "2026-11-10", "--end", "2026-10-01"])
    with pytest.raises(SystemExit):
        bs.main(["--name", "x", "--tickers-file", "t.txt", "--start", "2026-10-01", "--end", "2026-11-10", "--refresh-prices"])


def test_the_manifest_lists_corporate_action_events_and_the_limit_schedule(tmp_path):
    from tests.quant_helpers import build_test_snapshot, make_prices

    luck = make_prices(180, last=date(2026, 11, 10), start_close=1750, step=0.0)
    luck.loc[165:, ["open", "high", "low", "close"]] = luck.loc[165:, ["open", "high", "low", "close"]].to_numpy() / 4.88
    _, folder, res, _ = build_test_snapshot(tmp_path, extra={"LUCK": luck})
    assert list(res.meta["corporate_actions"]) == ["LUCK"] and "adjusted by inferred factor 5" in res.meta["corporate_actions"]["LUCK"][0]
    assert res.meta["price_limit_schedule"] == [["2023-11-11", 7.5], ["2024-05-27", 8.0], ["2024-06-10", 8.5], ["2024-06-24", 9.0],
                                                ["2024-07-08", 9.5], ["2024-07-22", 10.0]]
