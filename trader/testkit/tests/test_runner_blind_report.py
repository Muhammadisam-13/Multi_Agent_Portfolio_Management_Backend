"""The app runner (FakeLLM only), the blind sheet and its agreement, and the report."""

import csv
import json
from datetime import date

import pytest

from app.agents.schemas import AgentArgument, Claim, ClaimVerdict
from app.llm.errors import QuotaExhausted
from testkit import app_runner as ar
from testkit import blind
from testkit import report as rp
from testkit import score as sc
from testkit.dryrun import ScriptedDebateLLM
from testkit.schema import answer_path, load_answers
from testkit.tests.kit_helpers import answer, claim, outcome, question
from tests.debate_helpers import AS_OF, dsettings, make_debate_store
from tests.evidence_helpers import make_store


@pytest.fixture
def dstore(tmp_path):
    return make_debate_store(tmp_path), dsettings(tmp_path)


def test_runner_writes_plain_and_faithful_answers_per_run_and_is_resumable(tmp_path, dstore):
    store, settings = dstore
    out = tmp_path / "out"
    q = question(as_of=AS_OF, horizon=2)
    logs = []
    r1 = ar.run_all(store, [q], ScriptedDebateLLM(), settings, out, runs=2, level="L0", log=logs.append)
    assert r1["debates_run"] == 2 and r1["stopped"] is None
    for src in ar.APP_SOURCES:
        for run in (1, 2):
            assert answer_path(out, src, "Q01", run).exists()
    plain = next(a for a in load_answers(out) if a.source == "app-plain" and a.run == 1)
    assert plain.model_name.startswith("fake:") and plain.status == "ok" and plain.claims and plain.claims[0].source
    r2 = ar.run_all(store, [q], ScriptedDebateLLM(), settings, out, runs=2, level="L0", log=logs.append)
    assert r2["debates_run"] == 0 and r2["skipped_existing"] == 2             # nothing is asked twice


def test_runner_stops_cleanly_when_the_daily_budget_ends_and_writes_nothing_for_that_pair(tmp_path, dstore):
    store, settings = dstore

    class Broke(ScriptedDebateLLM):
        def complete_json(self, system, user, schema):
            raise QuotaExhausted("daily token budget used up; it counts again tomorrow")

    out = tmp_path / "out"
    r = ar.run_all(store, [question(as_of=AS_OF)], Broke(), settings, out, runs=1, level="L0", log=lambda *_: None)
    assert r["stopped"] and "budget" in r["stopped"] and r["debates_run"] == 0
    assert not out.exists() or not list(out.glob("*/*.json"))


def test_runner_respects_max_debates(tmp_path, dstore):
    store, settings = dstore
    qs = [question("Q01", as_of=AS_OF), question("Q02", as_of=AS_OF)]
    r = ar.run_all(store, qs, ScriptedDebateLLM(), settings, tmp_path / "o", runs=1, level="L0", max_debates=1, log=lambda *_: None)
    assert r["debates_run"] == 1 and "max-debates" in r["stopped"]


def test_the_real_model_is_built_with_the_answer_cache_off(monkeypatch, tmp_path):
    seen = {}

    def fake_get_llm(settings, **kw):
        seen.update(kw, max_tokens=settings.llm_max_output_tokens)
        return ScriptedDebateLLM()

    monkeypatch.setattr(ar, "get_llm", fake_get_llm)
    s = dsettings(tmp_path, llm_cache=True, debate_max_output_tokens=1234)
    ar.make_real_llm(s)
    assert seen["use_cache"] is False and seen["max_tokens"] == 1234


def test_the_runner_refuses_to_put_a_stand_in_models_answers_in_responses():
    from testkit.schema import RESPONSES
    assert ar.main(["--llm", "dryrun", "--out", str(RESPONSES)]) == 2


def test_app_claims_leave_out_what_the_judge_rejected(tmp_path, dstore):
    store, settings = dstore
    from app.agents.debate import run_debate
    run = run_debate("OGDC", AS_OF, 2, ScriptedDebateLLM(), settings, store)
    run.judge.claim_verdicts[0] = ClaimVerdict(claim_id="B1", verdict="rejected", reason="Not supported by the cited item.", evidence_ids=[])
    claims = ar.app_claims(run)
    assert len(claims) == 3 and all("claim 1 of the bull" not in c.text for c in claims)
    assert all(c.source for c in claims)
    assert AgentArgument and Claim


# --- blind sheet ----------------------------------------------------------------------------------------------------------

def fixtures(tmp_path):
    store = make_store(tmp_path)
    q1, q2 = question("Q01"), question("Q02", "HBL")
    cs_app = [claim("Trend firm per OGDC-IND-2026-10-30.", "OGDC-IND-2026-10-30"), claim("Momentum fades.", "OGDC-PXCTX-2026-10-30-20D")]
    cs_chat = [claim("OGDC closed at 999.00 PKR.", "PSX Data Portal", date(2026, 10, 30)), claim("Margins improve.", "Reuters")]
    answers = [answer(q, s, 1, claims=(cs_app if s.startswith("app") else cs_chat), model_name=m)
               for q in ("Q01", "Q02") for s, m in (("app-plain", "groq:openai/gpt-oss-120b"), ("claude", "Claude Test 9"))]
    return store, {"Q01": q1, "Q02": q2}, answers


def test_blind_sheet_hides_the_source_and_is_shuffled_with_a_fixed_seed(tmp_path):
    store, qs, answers = fixtures(tmp_path)
    kw = dict(max_rows=100, seed=7, sheet=tmp_path / "s.csv", key=tmp_path / "k.csv", evidence_dir=tmp_path / "ev")
    n = blind.generate(answers, qs, store, **kw)
    assert n == 8
    text = (tmp_path / "s.csv").read_text(encoding="utf-8")
    for leak in ("app-plain", "claude", "Claude Test", "gpt-oss", "groq", "OGDC-IND-", "OGDC-PXCTX", "QS-PSX"):
        assert leak not in text, leak
    assert "computed from psx_dps, 2026-10-30" in text and "[" not in text      # an id became plain "source name, date", no brackets
    rows = list(csv.DictReader((tmp_path / "s.csv").open(encoding="utf-8")))
    assert [r["blind_id"] for r in rows] == [f"B{k:03d}" for k in range(1, 9)] and all(r["label_1"] == "" for r in rows)
    key = list(csv.DictReader((tmp_path / "k.csv").open(encoding="utf-8")))
    assert {k["source"] for k in key} == {"app-plain", "claude"} and {"verified", "contradicted", "unverifiable"} >= {k["checker_status"] for k in key}
    assert (tmp_path / "ev" / "Q01.txt").exists()
    first = (tmp_path / "s.csv").read_text(encoding="utf-8")
    blind.generate(answers, qs, store, **kw)
    assert (tmp_path / "s.csv").read_text(encoding="utf-8") == first            # same seed, same sheet
    shuffled = [k["source"] for k in key]
    assert shuffled != sorted(shuffled)                                          # not grouped by source


def test_blind_sheet_never_overwrites_labels(tmp_path):
    store, qs, answers = fixtures(tmp_path)
    kw = dict(sheet=tmp_path / "s.csv", key=tmp_path / "k.csv", evidence_dir=tmp_path / "ev")
    blind.generate(answers, qs, store, **kw)
    rows = list(csv.DictReader((tmp_path / "s.csv").open(encoding="utf-8")))
    rows[0]["label_1"] = "supported"
    with (tmp_path / "s.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, blind.SHEET_COLUMNS)
        w.writeheader()
        w.writerows(rows)
    with pytest.raises(FileExistsError):
        blind.generate(answers, qs, store, **kw)


def test_cohen_kappa_by_hand():
    pairs = [("supported", "supported")] * 40 + [("supported", "partly")] * 10 + [("partly", "supported")] * 10 + [("partly", "partly")] * 40
    assert blind.cohen_kappa(pairs) == pytest.approx(0.6)                        # po 0.8, pe 0.5
    assert blind.cohen_kappa([("a", "a")] * 5) is None                           # undefined when there is no variation
    assert blind.cohen_kappa([]) is None


def test_agreement_report_with_the_key(tmp_path):
    store, qs, answers = fixtures(tmp_path)
    kw = dict(sheet=tmp_path / "s.csv", key=tmp_path / "k.csv", evidence_dir=tmp_path / "ev")
    blind.generate(answers, qs, store, **kw)
    rows = list(csv.DictReader((tmp_path / "s.csv").open(encoding="utf-8")))
    for i, r in enumerate(rows):
        r["label_1"] = ["supported", "not_found", "contradicted", "partly"][i % 4]
        r["label_2"] = r["label_1"] if i % 4 != 3 else "supported"
    rows[0]["label_2"] = ""                                                      # one claim left unlabelled by the second person
    with (tmp_path / "s.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, blind.SHEET_COLUMNS)
        w.writeheader()
        w.writerows(rows)
    rep = blind.agreement_report(tmp_path / "s.csv", tmp_path / "k.csv")
    assert rep["claims_in_sheet"] == 8 and rep["labelled_by_both"] == 7
    assert 0 < rep["percent_agreement"] < 1 and rep["cohen_kappa"] is not None
    assert sum(v["agreed_claims"] for v in rep["by_source"].values()) == 5
    rows[1]["label_1"] = "maybe"
    with (tmp_path / "s.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, blind.SHEET_COLUMNS)
        w.writeheader()
        w.writerows(rows)
    assert blind.agreement_report(tmp_path / "s.csv", tmp_path / "k.csv")["problems"]


# --- report ---------------------------------------------------------------------------------------------------------------

def scored(tmp_path):
    store = make_store(tmp_path)
    qs = {"Q01": question("Q01"), "Q02": question("Q02", "HBL")}
    outs = {"Q01": outcome("Q01"), "Q02": outcome("Q02", -1, "down", ticker="HBL")}
    ans = [answer("Q01", "app-plain", 1, claims=[claim("x", "OGDC-IND-2026-10-30")], extra={"faith_composite": 0.8}),
           answer("Q01", "claude", 1, "down", claims=[claim("Margins will improve.", "Reuters")]), answer("Q02", "claude", 1, "down", abstained=True)]
    return sc.score_all(ans, qs, outs, store), qs, outs


def test_report_has_every_table_the_sample_statement_and_the_warning(tmp_path):
    scores, qs, outs = scored(tmp_path)
    md = rp.render(scores, None, qs, outs)
    for must in ("Found by a number (same rule for every source)", "cited id only", "Asked with a different prompt text", "## 1. Coverage", "## 2. Faithfulness of the claims", "(d) Numbers against the stored data", "## 3. Agreement across re-runs (e)", "## 4. Calibration",
                 "## 5. Human labels", "What this sample can and cannot show", "No accuracy claim can be made from it", "Unverifiable is not false", rp.WARNING,
                 "Claude (plain chat)", "App, plain debate", "Not done yet"):
        assert must in md, must
    assert md.count(rp.WARNING) >= 2
    assert "1 / 1 (100 %)" in md                                                 # a count always comes with its n
    for banned in ("guaranteed", "risk-free", "will beat", "beats chatgpt"):
        assert banned not in md.lower()


def test_report_without_answers_says_so_and_still_states_the_sample_limits(tmp_path):
    _, qs, outs = scored(tmp_path)
    md = rp.render({"by_source": {}, "computed_utc": "x", "snapshot": "s", "snapshot_items_sha256": "0" * 64}, None, qs, outs)
    assert "No answers have been scored yet" in md and "No accuracy claim can be made" in md


def test_report_shows_human_agreement_when_labels_exist(tmp_path):
    scores, qs, outs = scored(tmp_path)
    agree = {"labelled_by_both": 10, "claims_in_sheet": 12, "percent_agreement": 0.8, "cohen_kappa": 0.6,
             "by_source": {"claude": {"agreed_claims": 4, "supported": 1, "partly": 1, "not_found": 2, "contradicted": 0}},
             "checker_vs_humans": {"unverifiable": {"not_found": 2}}}
    md = rp.render(scores, agree, qs, outs)
    assert "Cohen's kappa 0.60 (n = 10)" in md and "Not done yet" not in md


def test_scores_file_round_trips_as_json(tmp_path):
    scores, *_ = scored(tmp_path)
    assert json.loads(json.dumps(scores))["by_source"]["claude"]["answers"] == 2


def test_app_claims_carry_the_date_of_what_they_cite_so_an_empty_date_does_not_give_the_source_away(tmp_path, dstore):
    store, settings = dstore
    out = tmp_path / "out"
    ar.run_all(store, [question(as_of=AS_OF)], ScriptedDebateLLM(), settings, out, runs=1, level="L0", log=lambda *_: None)
    app = [a for a in load_answers(out) if a.source == "app-plain"]
    assert app and all(c.fact_date is not None and c.fact_date <= AS_OF for a in app for c in a.claims)
    chat = [answer("Q01", "claude", 1, claims=[claim("OGDC closed at 100.00 PKR.", "PSX Data Portal", date(2026, 10, 30))])]
    qs = {"Q01": question(as_of=AS_OF)}
    blind.generate(app + chat, qs, store, max_rows=100, sheet=tmp_path / "s.csv", key=tmp_path / "k.csv", evidence_dir=tmp_path / "ev")
    rows = list(csv.DictReader((tmp_path / "s.csv").open(encoding="utf-8")))
    keys = {k["blind_id"]: k["source"] for k in csv.DictReader((tmp_path / "k.csv").open(encoding="utf-8"))}
    assert {bool(r["fact_date"]) for r in rows if keys[r["blind_id"]].startswith("app")} == {True}
    assert {bool(r["fact_date"]) for r in rows if keys[r["blind_id"]] == "claude"} == {True}


def test_the_recorded_model_is_every_model_that_answered_and_fallbacks_are_not_hidden(tmp_path, dstore):
    store, settings = dstore
    from app.agents.debate import run_debate
    run = run_debate("OGDC", AS_OF, 2, ScriptedDebateLLM(), settings, store)
    run.steps[0].model = "backup-model"
    run.steps[0].fallback_from = ["primary-model"]
    name, fell = ar.models_used(run)
    assert "backup-model" in name and "dryrun" in name and fell == ["primary-model"]
    a = ar.answer_from_run(run, question(as_of=AS_OF), "app-plain", 1, answer().asked_at_utc, store)
    assert a.extra["fallback_from"] == ["primary-model"] and "backup-model" in a.model_name


def test_a_debate_whose_faithfulness_check_was_cut_short_is_not_saved(tmp_path, dstore):
    """If the daily quota ends during the L1 call the layer swallows the failure; saving that app-faithful answer would keep it for good (answers are never overwritten)."""
    store, settings = dstore
    from app.agents.schemas import AgentArgument, JudgeDecision

    class QuotaAtL1(ScriptedDebateLLM):
        def complete_json(self, system, user, schema):
            if schema not in (AgentArgument, JudgeDecision):
                self.calls.append((system, user, schema))
                raise QuotaExhausted("daily token budget used up; it counts again tomorrow")
            return super().complete_json(system, user, schema)

    out = tmp_path / "out"
    r = ar.run_all(store, [question(as_of=AS_OF)], QuotaAtL1(), settings, out, runs=1, level="L1", log=lambda *_: None)
    assert r["stopped"] and "not saved" in r["stopped"] and r["debates_run"] == 0
    assert not out.exists() or not list(out.glob("*/*.json"))
    ok = ar.run_all(store, [question(as_of=AS_OF)], ScriptedDebateLLM(), settings, out, runs=1, level="L0", log=lambda *_: None)
    assert ok["debates_run"] == 1 and ok["stopped"] is None                     # a complete L0 run is saved


def test_the_report_counts_answers_asked_with_another_prompt_text(tmp_path):
    from testkit.prompt import prompt_sha
    store = make_store(tmp_path)
    q = question("Q01")
    ok = answer("Q01", "claude", 1, prompt_sha256=prompt_sha(q))
    bad = answer("Q01", "claude", 2, prompt_sha256="0" * 64)
    s = sc.score_all([ok, bad], {"Q01": q}, {"Q01": outcome()}, store)["by_source"]["claude"]
    assert s["prompt_hash_differs"] == 1
