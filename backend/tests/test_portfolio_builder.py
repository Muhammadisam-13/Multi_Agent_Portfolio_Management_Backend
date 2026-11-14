"""Prompt 8: the suggestion builder on a synthetic market with stored debate runs (no model). Screening reasons, the BUY / SELL / TRIM / HOLD rules
(abstain, contested, low confidence), holdings in the caps, stored-run lookup, wording, determinism and the look-ahead mutation test."""

from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from app.agents.schemas import DebateRun, JudgeDecision
from app.llm import FakeLLM
from app.llm.errors import QuotaExhausted
from app.portfolio import debates as debates_mod
from app.portfolio.builder import SuggestInputError, build_suggestion
from app.portfolio.debates import DebateSource, is_contested
from app.portfolio.schemas import NOTICE, SHARIAH_MESSAGE
from app.portfolio.wording import banned_hits, feasibility, strings_of
from tests.portfolio_helpers import (AS_OF, debate_repo, frames, holding, market, pred, profile, psettings, run_with, store_runs)


@pytest.fixture
def env(tmp_path):
    s = psettings(tmp_path)
    repo = debate_repo(s)
    return s, repo


def build(env, prof=None, fr=None, tickers=("OGDC",), accept_older=False, **kw):
    s, repo = env
    src = DebateSource(repo, s, None, stored_only=True, accept_older=accept_older)
    return build_suggestion(prof or profile(), market(s, fr), src, s, as_of=kw.pop("as_of", AS_OF), tickers=list(tickers) if tickers else None, **kw)


def act(sug, t):
    return next(a for a in sug.actions if a.ticker == t)


# --- screening ---------------------------------------------------------------------------

def test_screening_reports_every_exclusion_with_its_reason(env):
    fr = frames()
    i = fr["OGDC"].index[fr["OGDC"]["date"] == AS_OF][0]
    prev = fr["OGDC"].loc[i - 1, "close"]
    fr["OGDC"].loc[i, ["open", "high", "low", "close"]] = [prev, prev * 1.096, prev, prev * 1.095]        # closed near the upper limit
    j = fr["MCB"].index[fr["MCB"]["date"] == AS_OF][0] - 100
    fr["MCB"].loc[j:, ["open", "high", "low", "close"]] /= 2                                                 # a split-like break 100 days back
    fr["PPL"]["volume"] = 1000.0                                                                             # about 200,000 PKR a day
    fr["HUBC"] = fr["HBL"].tail(10).copy()                                                                   # 10 rows: no ATR(14)
    fr["HUBC"] = fr["HUBC"][fr["HUBC"]["date"] <= AS_OF]
    fr["HUBC"].loc[:, "date"] = list(fr["HBL"][fr["HBL"]["date"] <= AS_OF]["date"].tail(len(fr["HUBC"])))
    sug = build(env, profile(sectors_to_avoid=["Cement"]), fr, tickers=("OGDC", "MCB", "PPL", "LUCK", "UBL", "HUBC", "HBL"))
    ex = {e.ticker: e for e in sug.exclusions}
    assert ex["OGDC"].code == "limit" and "upper" in ex["OGDC"].reason
    assert ex["MCB"].code == "break" and "bonus / split" in ex["MCB"].reason
    assert ex["PPL"].code == "illiquid" and "below the moderate minimum" in ex["PPL"].reason
    assert ex["LUCK"].code == "sector" and "Cement" in ex["LUCK"].reason
    assert ex["UBL"].code == "stale" and "no prices" in ex["UBL"].reason
    assert ex["HUBC"].code == "no_atr"
    assert [r.ticker for r in sug.shortlist] == ["HBL"]
    assert all(e.reason for e in sug.exclusions)


def test_an_order_too_large_for_the_median_traded_value_is_excluded(env):
    fr = frames()
    fr["PPL"]["volume"] = 500_000.0                      # median value about 80 M PKR: liquid enough, but 5 % of it < a 7.5 M PKR order
    sug = build(env, profile(capital_pkr=50_000_000), fr, tickers=("PPL", "OGDC"))
    ex = {e.ticker: e for e in sug.exclusions}
    assert ex["PPL"].code == "order_too_large" and "5%" in ex["PPL"].reason
    assert "OGDC" not in ex                              # median about 295 M PKR: 5 % is about 14.7 M PKR


def test_the_shortlist_is_ranked_by_risk_fit_and_held_stocks_are_debated_first(env):
    s, repo = env
    msgs = []
    sug = build(env, profile(holdings=[holding("HBL", 100, 230)]), tickers=None, max_debates=2,
                progress=lambda stage, text, i, n: msgs.append(text))
    ranks = [r.risk_fit for r in sug.shortlist]
    assert ranks == sorted(ranks, reverse=True) and all(0 <= r <= 1 for r in ranks)
    mcb = next(r for r in sug.shortlist if r.ticker == "MCB")
    ogdc = next(r for r in sug.shortlist if r.ticker == "OGDC")
    assert mcb.diversification < ogdc.diversification               # MCB moves with the held HBL
    debated = [m for m in msgs if m.startswith("debating")]
    assert debated[0] == "debating HBL 1 of 2" and len(debated) == 2
    assert sum(r.debated for r in sug.shortlist) == 1
    assert len([e for e in sug.exclusions if e.code == "stale"]) == 20        # the 20 universe stocks the synthetic market lacks


# --- the BUY rule ---------------------------------------------------------------------------

def test_a_confident_up_call_becomes_a_sized_buy(env):
    s, repo = env
    [rid] = store_runs(repo, run_with("OGDC", pred("OGDC", "down", 0.6), pred("OGDC", "up", 0.62)))      # never contested here: plain hold
    repo.save(run_with("OGDC", pred("OGDC", abstained=True), pred("OGDC", "up", 0.7)).model_copy(update={"run_id": "x" * 32}))
    sug = build(env)
    a = act(sug, "OGDC")
    # the newest stored run wins, and it is the abstained-plain one, whose kept answer differs (hold vs up): contested
    assert a.debate.run_id == "x" * 32 and a.debate.contested and a.action == "NO ACTION"
    repo2 = debate_repo(psettings(s.data_dir / "b"))
    [rid] = store_runs(repo2, run_with("OGDC", pred("OGDC", "up", 0.65), pred("OGDC", "up", 0.65)))
    src = DebateSource(repo2, s, None, stored_only=True)
    sug = build_suggestion(profile(), market(s), src, s, as_of=AS_OF, tickers=["OGDC"])
    a = act(sug, "OGDC")
    assert a.action == "BUY" and a.quantity > 0 and a.debate.run_id == rid and a.debate.source == "stored" and a.debate.link == f"/debate/{rid}"
    assert a.stop_price < a.reference_price < a.target_price and a.binding_cap in a.caps_shares
    assert a.fees.side == "buy" and a.fees.total_pkr > 0 and a.order_value_pkr == pytest.approx(a.quantity * a.reference_price)
    assert a.history.baserate_id == f"OGDC-BASERATE-{AS_OF}-H2" and a.history.n_paths > 200
    assert "OGDC-IND-2026-10-30" in a.reasons[0].evidence_ids and "BUY_CONFIDENCE" not in a.reasons[0].text
    assert a.reference_label == f"last close on {AS_OF} (as printed by PSX)"
    assert any("planned exit" in w for w in a.warnings)
    assert sug.portfolio.available and "OGDC" in sug.portfolio.positions and sug.portfolio.n_distinct_windows > 0


@pytest.mark.parametrize("final,plain,why", [
    (pred("OGDC", abstained=True), pred("OGDC", abstained=True), "abstained"),
    (pred("OGDC", "up", 0.55), pred("OGDC", "up", 0.55), "below BUY_CONFIDENCE_MIN"),
    (pred("OGDC", "down", 0.8), pred("OGDC", "down", 0.8), "short selling"),
    (pred("OGDC", "up", 0.7), pred("OGDC", "down", 0.7), "contested"),
])
def test_no_buy_on_abstain_low_confidence_down_or_contested(env, final, plain, why):
    s, repo = env
    store_runs(repo, run_with("OGDC", plain, final))
    a = act(build(env), "OGDC")
    assert a.action == "NO ACTION" and a.quantity == 0 and why in a.reasons[0].text


def test_contested_is_derived_for_runs_stored_before_7b(env):
    s, repo = env
    up = JudgeDecision(direction="up", expected_move_pct=0.5, range_low_pct=-2, range_high_pct=3, confidence=0.6, abstain=False, bull_score=6, bear_score=4,
                       decisive_evidence_ids=["OGDC-IND-2026-10-30"], rationale="r", what_would_change_my_mind="w")
    run = run_with("OGDC", pred("OGDC", abstained=True), pred("OGDC", abstained=True), retry_in_calls=up)
    assert run.faithfulness.contested is False and is_contested(run)              # plain hold, kept retry up (rebuilt from the stored call)
    store_runs(repo, run)
    a = act(build(env), "OGDC")
    assert a.debate.contested and a.debate.retried_direction == "up" and a.debate.plain_direction == "hold"
    flagged = run_with("OGDC", pred("OGDC", "up"), pred("OGDC", abstained=True), contested=True)
    assert is_contested(flagged)
    assert not is_contested(run_with("OGDC", pred("OGDC", "up"), pred("OGDC", "up", 0.5)))


def test_stored_runs_must_match_horizon_level_and_templates(env):
    s, repo = env
    store_runs(repo, run_with("OGDC", pred("OGDC", "up", 0.8, h=5), pred("OGDC", "up", 0.8, h=5), h=5),
               run_with("OGDC", pred("OGDC", "up", 0.8), pred("OGDC", "up", 0.8), level="L2"),
               run_with("OGDC", pred("OGDC", "up", 0.8, as_of=AS_OF - timedelta(days=1)), pred("OGDC", "up", 0.8, as_of=AS_OF - timedelta(days=1)),
                        as_of=AS_OF - timedelta(days=1)))
    old = run_with("OGDC", pred("OGDC", "up", 0.8), pred("OGDC", "up", 0.8), templates={"bull": "bull-v1", "bear": "bear-v1", "judge": "judge-v1"})
    store_runs(repo, old)
    a = act(build(env), "OGDC")
    assert a.debate.source == "none" and a.action == "NO ACTION" and "model calls are off" in a.reasons[0].text
    sug = build(env, accept_older=True)
    a = act(sug, "OGDC")
    assert a.debate.run_id == old.run_id and a.action == "BUY" and "older prompt templates" in a.debate.template_note
    assert any("older prompt templates" in w for w in sug.warnings)
    l2 = act(build(env, level="L2"), "OGDC")
    assert l2.debate.level == "L2" and l2.action == "BUY"


# --- held stocks -----------------------------------------------------------------------------

def test_sell_on_a_confident_down_call_and_hold_otherwise(env):
    s, repo = env
    store_runs(repo, run_with("OGDC", pred("OGDC", "down", 0.7), pred("OGDC", "down", 0.65)))
    a = act(build(env, profile(holdings=[holding("OGDC", 100, 180)])), "OGDC")
    assert a.action == "SELL" and a.quantity == 100 and a.fees.side == "sell" and "expects a fall" in a.reasons[0].text


@pytest.mark.parametrize("plain,final,text", [
    (pred("OGDC", "down", 0.55), pred("OGDC", "down", 0.55), "below 0.6"),
    (pred("OGDC", abstained=True), pred("OGDC", abstained=True), "abstained"),
    (pred("OGDC", "up", 0.7), pred("OGDC", "down", 0.7), "contested"),
    (pred("OGDC", "up", 0.7), pred("OGDC", "up", 0.7), "adding to a holding is not suggested"),
])
def test_hold_reasons(env, plain, final, text):
    s, repo = env
    store_runs(repo, run_with("OGDC", plain, final))
    a = act(build(env, profile(holdings=[holding("OGDC", 100, 180)])), "OGDC")
    assert a.action == "HOLD" and a.quantity == 0 and text in a.reasons[0].text and a.held_quantity == 100


def test_sell_when_the_stop_is_breached_and_trim_above_the_cap(env):
    a = act(build(env, profile(holdings=[holding("OGDC", 100, 900)])), "OGDC")                 # bought at 900; the price is about 300
    assert a.action == "SELL" and "at or below the stop" in a.reasons[0].text and a.stop_price > a.reference_price
    sug = build(env, profile(holdings=[holding("OGDC", 3000, 180)]))
    a = act(sug, "OGDC")
    assert a.action == "TRIM" and a.quantity > 0 and "above the moderate cap" in a.reasons[0].text
    assert a.weight_after <= 0.15 + 1e-9
    assert a.debate.source == "none"                     # no stored run: still trimmed (the cap does not need a debate)


def test_holdings_count_toward_sector_and_correlation_caps(env):
    s, repo = env
    store_runs(repo, run_with("MCB", pred("MCB", "up", 0.8), pred("MCB", "up", 0.8)))
    alone = act(build(env, tickers=("MCB",)), "MCB")
    with_hbl = act(build(env, profile(holdings=[holding("HBL", 600, 230)]), tickers=("MCB",)), "MCB")
    assert alone.action == with_hbl.action == "BUY" and with_hbl.quantity < alone.quantity
    assert with_hbl.binding_cap in ("correlation", "sector") and with_hbl.caps_shares["correlation"] < alone.caps_shares["weight"]
    assert any("correlated above 0.7 with HBL" in w for w in with_hbl.warnings)


def test_the_daily_planned_loss_counts_the_holdings_stops(env):
    s, repo = env
    store_runs(repo, run_with("PPL", pred("PPL", "up", 0.8), pred("PPL", "up", 0.8)))
    free = act(build(env, tickers=("PPL",)), "PPL")
    sug = build(env, profile(max_loss_per_day_pct=0.6, holdings=[holding("OGDC", 400, 180)]), tickers=("PPL",))
    tight, og = act(sug, "PPL"), act(sug, "OGDC")
    assert tight.quantity < free.quantity and tight.binding_cap == "daily_loss"
    # the holding's stop trails the last close (bought at 180, now about 194): its planned loss is k x ATR per share, not the distance to 180 - k x ATR
    atr = market(env[0]).as_of(AS_OF).state("OGDC", 250).atr_14
    assert og.stop_price == pytest.approx(og.reference_price - 2 * atr, abs=0.011) and og.stop_price > 180 - 2 * atr
    assert og.planned_loss_at_stop_pkr == pytest.approx(400 * (og.reference_price - og.stop_price), abs=0.01)


def test_a_high_hit_rate_with_a_negative_average_is_said_plainly():
    text = feasibility(0.5, 2, [{"ticker": "X", "n_paths": 100, "share_target_first": 0.7, "share_stop_first": 0.05, "window_first": "a",
                                 "window_last": "b", "mean_net": -0.4}], None, 0.3, 0.4)
    assert "did not make money on average" in text
    ok = feasibility(0.5, 2, [{"ticker": "X", "n_paths": 100, "share_target_first": 0.7, "share_stop_first": 0.05, "window_first": "a",
                               "window_last": "b", "mean_net": 0.1}], None, 0.3, 0.4)
    assert "did not make money" not in ok


# --- wording, notice, determinism, look-ahead ---------------------------------------------

def test_notice_not_modelled_shariah_and_no_banned_wording(env):
    s, repo = env
    store_runs(repo, run_with("OGDC", pred("OGDC", "up", 0.8), pred("OGDC", "up", 0.8)))
    sug = build(env, profile(shariah_only=True, holdings=[holding("HBL", 100, 230)]), tickers=None)
    assert sug.notice == NOTICE and "some picks will lose" in sug.averages_note
    assert "capital-gains tax" in sug.not_modelled and SHARIAH_MESSAGE in sug.warnings
    assert any("Capital-gains tax is not modelled" in w for w in sug.warnings)
    texts = list(strings_of(sug.body()))
    assert len(texts) > 100 and banned_hits(sug.body()) == []
    assert banned_hits({"a": ["this is a guaranteed win"]}) and banned_hits("risk-free") and banned_hits("you cannot lose")


def test_feasibility_says_unlikely_historically_for_a_high_target(env):
    sug = build(env, profile(target_return_pct=6.0, holdings=[holding("OGDC", 100, 180)]))
    assert "unlikely historically" in sug.feasibility and "Your target is +6 % after fees over 2 trading days" in sug.feasibility
    assert "not forecasts" in sug.feasibility and "fees" in sug.feasibility
    assert any("unlikely historically" in w for w in act(sug, "OGDC").warnings)
    text = feasibility(0.5, 1, [{"ticker": "X", "n_paths": 0}], None, 0.3, None)
    assert "cannot be checked against history" in text and "trading day." in text


def test_same_inputs_same_suggestion(env):
    s, repo = env
    store_runs(repo, run_with("OGDC", pred("OGDC", "up", 0.8), pred("OGDC", "up", 0.8)))
    a = build(env, profile(holdings=[holding("HBL", 100, 230)]), tickers=None)
    b = build(env, profile(holdings=[holding("HBL", 100, 230)]), tickers=None)
    assert a.suggestion_id != b.suggestion_id and a.body() == b.body() and a.body_sha256 == b.body_sha256 and a.inputs_sha256 == b.inputs_sha256


def test_changing_prices_after_as_of_does_not_change_the_suggestion(env):
    s, repo = env
    [rid] = store_runs(repo, run_with("OGDC", pred("OGDC", "up", 0.8), pred("OGDC", "up", 0.8)))
    prof = profile(holdings=[holding("HBL", 100, 230)])
    before = build(env, prof, tickers=None)
    fr = frames()
    rng = np.random.default_rng(5)
    for t, f in fr.items():                                  # every row after as_of rewritten, a split-like crash included
        later = f["date"] > AS_OF
        f.loc[later, ["open", "high", "low", "close"]] *= rng.uniform(0.3, 3.0, size=(later.sum(), 1))
        f.loc[later, "volume"] = 1.0
    repo.set_outcome(rid, {"return_pct": 99.0})               # the builder never reads an outcome
    after = build(env, prof, fr, tickers=None)
    assert before.body() == after.body()
    longer = {t: f[f["date"] <= AS_OF] for t, f in frames().items()}       # and cutting the data at as_of gives the same answer
    assert build(env, prof, longer, tickers=None).body() == before.body()


def test_bad_input_is_refused(env):
    with pytest.raises(SuggestInputError, match="1, 2 or 5"):
        build(env, horizon=3)
    with pytest.raises(SuggestInputError, match="after the newest price"):
        build(env, as_of=AS_OF + timedelta(days=60))


# --- debates through the model (FakeLLM; the pipeline is replaced by a stub) ----------------

def test_a_missing_run_is_debated_and_stored_and_a_quota_stops_the_rest(env, monkeypatch):
    s, repo = env
    calls = []

    def fake_pipeline(ticker, as_of, h, llm, settings, store, level=None):
        calls.append(ticker)
        if len(calls) == 1:
            return run_with(ticker, pred(ticker, "up", 0.8), pred(ticker, "up", 0.8), level=level)
        llm.last_error = QuotaExhausted("the daily quota is used up; it resets at 00:00 UTC", "groq", "m", "2026-11-15T00:00:00+00:00")
        return DebateRun(run_id="f" * 32, created_at=datetime.now(timezone.utc), ticker=ticker, as_of=as_of, horizon_days=h, status="failed",
                         error="judge: the daily quota is used up", error_kind="quota_exhausted")

    monkeypatch.setattr(debates_mod, "run_faithful_debate", fake_pipeline)
    src = DebateSource(repo, s, FakeLLM([]), store_factory=lambda: object())
    sug = build_suggestion(profile(), market(s), src, s, as_of=AS_OF, tickers=["OGDC", "PPL", "HBL"], max_debates=3)
    first = calls[0]
    assert len(calls) == 2 and first == sug.shortlist[0].ticker         # the third stock is not sent to the model after the quota
    assert act(sug, first).action == "BUY" and act(sug, first).debate.source == "new"
    rest = [a for a in sug.actions if a.ticker != first]
    assert all(a.action == "NO ACTION" for a in rest)
    assert any("stopped earlier" in a.reasons[0].text for a in rest) and any("quota_exhausted" in a.reasons[0].text for a in rest)
    assert src.stopped_kind == "quota_exhausted" and src.resets_at == "2026-11-15T00:00:00+00:00"
    assert any("model calls stopped" in w and "2026-11-15" in w for w in sug.warnings)
    assert repo.get("f" * 32) is not None and len(repo.list(first)) == 1
